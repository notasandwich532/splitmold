"""Join the drafted tiles into one mesh.

partition (default): keep each tile's own triangles and weld the seams - no booleans.
boolean (fallback): union the tiles with manifold3d (batched, then pairwise).

CLI: python -m splitmold.core.combine --settings S.toml --tiles-dir DIR --out OUT.stl [--debug-dir DIR]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import trimesh


def warn(msg: str) -> None: print(f"  WARNING: {msg}", flush=True)
def err(msg: str) -> None: print(f"  ERROR: {msg}", flush=True)
def ok(msg: str) -> None: print(f"  OK: {msg}", flush=True)


class _Debug:
    def __init__(self, folder: Path | None):
        self.folder = folder
        self.n = 0
        if folder:
            folder.mkdir(parents=True, exist_ok=True)

    def save(self, mesh: trimesh.Trimesh, label: str) -> None:
        if not self.folder:
            return
        path = self.folder / f"{self.n:03d}_{label}.stl"
        try:
            mesh.export(path)
            self.n += 1
        except Exception as e:
            warn(f"debug export failed for {label}: {e}")



def detect_engine() -> str | None:
    a = trimesh.creation.box([1, 1, 1])
    b = trimesh.creation.box([2, 2, 2])
    for engine in ("manifold", "trimesh"):
        try:
            r = trimesh.boolean.union([a, b], engine=engine)
            if r is not None and len(r.faces) > 0:
                return engine
        except Exception:
            pass
    return None


def diagnose(mesh: trimesh.Trimesh, label: str) -> bool:
    wt = mesh.is_watertight
    if wt:
        ok(f"{label}: watertight faces={len(mesh.faces)}")
    else:
        _, cnt = np.unique(mesh.edges_sorted, axis=0, return_counts=True)
        warn(f"{label}: NOT watertight boundary={int((cnt == 1).sum())} "
             f"nonmanifold={int((cnt >= 3).sum())} faces={len(mesh.faces)}")
    return wt


def repair(mesh: trimesh.Trimesh, label: str = "") -> trimesh.Trimesh:
    if mesh.is_watertight:
        return mesh
    try:
        trimesh.repair.fill_holes(mesh)
        mesh.merge_vertices()
        mesh.fix_normals()
    except Exception as e:
        warn(f"repair failed for {label}: {e}")
    return mesh


def union_safe(a: trimesh.Trimesh, b: trimesh.Trimesh, engine: str,
               label: str = "") -> trimesh.Trimesh:
    try:
        result = trimesh.boolean.union([a, b], engine=engine)
        if result is not None and len(result.faces) > 0:
            if not result.is_watertight:
                try:
                    trimesh.repair.fill_holes(result)
                    result.merge_vertices()
                    result.fix_normals()
                except Exception as e:
                    warn(f"{label} post-repair failed: {e}")
            return result
    except Exception as e:
        warn(f"{label}: boolean failed ({e})")

    warn(f"{label}: using concatenate fallback - internal walls will NOT be removed")
    try:
        combined = trimesh.util.concatenate([a, b])
        combined.merge_vertices()
        try:
            combined.fix_normals()
        except Exception as e:
            warn(f"{label}: fix_normals failed on concatenate: {e}")
    except Exception as e:
        err(f"{label}: concatenate failed: {e}")
        combined = a if len(a.faces) >= len(b.faces) else b
    return combined


_STL_REC = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])


def read_triangles(path) -> np.ndarray:
    """(n, 3, 3) float32 triangle corners. Binary STL is read straight with numpy:
    ~100x faster than trimesh.load, which also merges vertices we mostly throw away."""
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as fh:
        head = fh.read(84)
    n = int.from_bytes(head[80:84], "little") if len(head) == 84 else -1
    if path.suffix.lower() == ".stl" and n >= 0 and size == 84 + 50 * n:
        return np.fromfile(path, dtype=_STL_REC, offset=84)["v"]
    import gc
    m = trimesh.load(path, force="mesh")
    tri = m.triangles.astype(np.float32)
    m = None
    gc.collect()        # trimesh meshes hold reference cycles: free the tile now
    return tri


def write_stl(path, vertices: np.ndarray, faces: np.ndarray, chunk: int = 1 << 20) -> None:
    """Binary STL written in chunks (trimesh.export holds several float64 copies of
    every triangle: GBs for a 0.1 mm part)."""
    with open(path, "wb") as fh:
        fh.write(b"splitmold partition combine".ljust(80, b" "))
        fh.write(np.uint32(len(faces)).tobytes())
        for i in range(0, len(faces), chunk):
            tri = vertices[faces[i:i + chunk]]
            n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            ln = np.linalg.norm(n, axis=1, keepdims=True)
            rec = np.zeros(len(tri), dtype=_STL_REC)
            rec["n"] = n / np.where(ln > 0, ln, 1)
            rec["v"] = tri
            rec.tofile(fh)


def _lattice_boxes(cores, pitch) -> np.ndarray:
    """Core boxes (x0, x1, y0, y1) in lattice units, cut a quarter cell off the lattice
    planes so no centroid sits on a cut: neighbouring tiles then agree despite float
    noise."""
    b = np.array(cores, dtype=np.float64).reshape(-1, 4)
    fin = np.isfinite(b)
    b[fin] = np.round(b[fin] / pitch) + 0.25
    return b


def _owners(c: np.ndarray, boxes: np.ndarray) -> np.ndarray:
    """Index of the box owning each point: the box containing it, else the nearest one.

    Tiles only exist where the input mesh is, but the drafted surface grows past it
    (draft, flange, smoothing), sometimes into a grid cell that has no tile. Such
    triangles go to the nearest tile, which drafted them too: the overlap covers that
    growth."""
    best = np.full(len(c), np.inf)
    own = np.zeros(len(c), dtype=np.int64)
    for k, (x0, x1, y0, y1) in enumerate(boxes):
        dx = np.maximum(np.maximum(x0 - c[:, 0], c[:, 0] - x1), 0.0)
        dy = np.maximum(np.maximum(y0 - c[:, 1], c[:, 1] - y1), 0.0)
        d = np.hypot(np.nan_to_num(dx, posinf=0.0), np.nan_to_num(dy, posinf=0.0))
        # inside is half-open ([x0, x1)), like the core test, so that edge lies outside
        inside = (c[:, 0] >= x0) & (c[:, 0] < x1) & (c[:, 1] >= y0) & (c[:, 1] < y1)
        d[inside] = -1.0
        d[~inside & (d == 0)] = 1e-9                 # on the far (open) edge
        better = d < best
        best[better] = d[better]
        own[better] = k
    return own


def _crop_tile(path, core, pitch, all_cores=None, index=None):
    """One tile's own triangles: (vertices, faces, open edges), None if it owns nothing.

    Open edges are where this tile's share was cut off (to be welded to the neighbour)
    and any hole in the tile: holes find no partner, so the caller's check catches them.
    With `all_cores` (every tile's core, this one at `index`), triangles outside every
    core are kept by the nearest tile."""
    tri = read_triangles(path)
    if len(tri) == 0:
        return None
    c = tri[:, :, :2].astype(np.float64).mean(axis=1) / pitch
    x0, x1, y0, y1 = _lattice_boxes([core], pitch)[0]
    keep = (c[:, 0] >= x0) & (c[:, 0] < x1) & (c[:, 1] >= y0) & (c[:, 1] < y1)
    if all_cores is not None:
        out = ~keep
        if out.any():
            boxes = _lattice_boxes(all_cores, pitch)
            keep[out] = _owners(c[out], boxes) == index
    del c
    if not keep.any():
        return None
    flat = np.ascontiguousarray(tri[keep]).reshape(-1, 3)
    del tri, keep
    # merge identical corners (a tile's shared vertices are written bit-identically)
    key = flat.view(np.dtype((np.void, 12))).ravel()
    _, first, f = np.unique(key, return_index=True, return_inverse=True)
    del key
    v = flat[first].astype(np.float64)
    f = f.reshape(-1, 3).astype(np.int64)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    # edges used once: 1-D integer keys sort far faster than rows
    a = np.concatenate([f[:, 0], f[:, 1], f[:, 2]])
    b = np.concatenate([f[:, 1], f[:, 2], f[:, 0]])
    ek = np.minimum(a, b) * len(v) + np.maximum(a, b)
    del a, b
    u, cnt = np.unique(ek, return_counts=True)
    u = u[cnt == 1]
    open_edges = np.stack([u // len(v), u % len(v)], axis=1)
    return v, f.astype(np.int32), open_edges.astype(np.int32)


def _available_ram() -> float | None:
    """Free physical memory in bytes, or None if unknown."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                            ("pt", ctypes.c_ulonglong), ("pa", ctypes.c_ulonglong),
                            ("vt", ctypes.c_ulonglong), ("va", ctypes.c_ulonglong),
                            ("ext", ctypes.c_ulonglong)]
            ms = MS(); ms.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            return float(ms.avail)
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return float(line.split()[1]) * 1024
    except Exception:
        pass
    return None


def partition_workers(tile_paths: list[Path], max_workers: int) -> int:
    """Parallel tile readers that fit in free RAM: a tile needs ~10x its STL size while
    being cropped, and the result (~1/4 of all tiles) must fit too."""
    sizes = [Path(p).stat().st_size for p in tile_paths] or [1]
    avail = _available_ram()
    if avail is None:
        return max(1, min(max_workers, 4))
    # result: ~1/4 of the triangles at ~30 B each in memory (STL: 50 B) plus the weld
    budget = avail * 0.7 - sum(sizes) * 0.5
    return int(max(1, min(max_workers, len(tile_paths), budget // (4 * max(sizes)))))


def partition(tile_paths: list[Path], cores: dict, pitch: float,
              progress=None, workers: int = 1) -> trimesh.Trimesh | None:
    """Combine without booleans: keep each tile's triangles inside its own core square
    and weld the seams.

    All tiles are drafted and surfaced on one global voxel lattice, and the overlap covers
    the draft growth and the smoothing reach, so two tiles produce the same triangles
    where they overlap. Each triangle is owned by the tile whose core contains its
    centroid, so every one is kept exactly once. The seam vertices then only differ by
    float rounding and are welded. Memory stays near the size of the result: tiles are
    read (`workers` at a time) and only their own share of triangles is kept.

    Returns None (caller falls back to booleans) if the seams do not close up."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    for p in tile_paths:
        if Path(p).stem not in cores:
            warn(f"{Path(p).name}: no core box recorded")
            return None
    # only tiles that produced a surface can own triangles (empty tiles have no file)
    present = [cores[Path(p).stem] for p in tile_paths]
    args = [(p, cores[Path(p).stem], pitch, present, i) for i, p in enumerate(tile_paths)]
    if workers > 1 and len(args) > 1:
        from concurrent.futures import ProcessPoolExecutor
        pool = ProcessPoolExecutor(workers)
        results = pool.map(_crop_tile, *zip(*args))
    else:
        pool = None
        results = (_crop_tile(*a) for a in args)

    verts, faces, seam_edges = [], [], []
    nv = 0
    try:
        for k, r in enumerate(results):
            if progress:
                progress(k, len(tile_paths))
            if r is None:
                continue
            if isinstance(r, str):
                warn(r)
                return None
            v, f, s = r
            verts.append(v)
            faces.append(f.astype(np.int64) + nv)
            seam_edges.append(s.astype(np.int64) + nv)
            nv += len(v)
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    if not faces:
        return None
    V = np.concatenate(verts)
    F = np.concatenate(faces)
    del verts, faces
    S = np.concatenate(seam_edges) if seam_edges else np.zeros((0, 2), np.int64)

    remap = np.arange(len(V))
    if len(S):
        sv = np.unique(S)
        pairs = cKDTree(V[sv]).query_pairs(pitch * 1e-3, output_type="ndarray")
        if len(pairs):
            g = coo_matrix((np.ones(len(pairs), np.int8), (pairs[:, 0], pairs[:, 1])),
                           shape=(len(sv), len(sv)))
            _, lab = connected_components(g, directed=False)
            _, first = np.unique(lab, return_index=True)
            remap[sv] = sv[first[lab]]
        # every seam edge must meet exactly one partner from the neighbouring tile
        Sw = np.sort(remap[S], axis=1)
        Sw = Sw[Sw[:, 0] != Sw[:, 1]]
        _, cnt = np.unique(Sw, axis=0, return_counts=True)
        if (cnt != 2).any():
            warn(f"partition: {int((cnt == 1).sum())} open and {int((cnt > 2).sum())} "
                 f"over-shared seam edges")
            return None
    F = remap[F]
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]
    out = trimesh.Trimesh(V, F, process=False)
    out.remove_unreferenced_vertices()
    return out


def try_partition(tile_paths: list[Path], out_path: Path, cfg: dict, cores: dict,
                  pitch: float, max_workers: int = 1) -> trimesh.Trimesh | None:
    import time
    t = time.perf_counter()
    n = len(tile_paths)
    workers = partition_workers(tile_paths, max_workers)
    print(f"Partition combine: {n} tiles, {workers} reader(s)", flush=True)
    combined = partition(tile_paths, cores, pitch,
                         lambda i, _: print(f"PROGRESS combine {i} {n}", flush=True), workers)
    if combined is None:
        warn("partition combine did not close up - falling back to boolean union")
        return None
    ok(f"partition: {len(combined.faces):,} faces, watertight, {time.perf_counter() - t:.1f}s")
    write_stl(out_path, combined.vertices, combined.faces)
    print(f"PROGRESS combine {n} {n}", flush=True)
    return combined


def combine(tile_paths: list[Path], out_path: Path, cfg: dict,
            debug_dir: Path | None = None, cores: dict | None = None,
            pitch: float | None = None) -> trimesh.Trimesh:
    if cfg.get("method", "partition") == "partition" and cores and pitch:
        m = try_partition(tile_paths, out_path, cfg, cores, pitch)
        if m is not None:
            return m
    return boolean_combine(tile_paths, out_path, cfg, debug_dir)


def boolean_combine(tile_paths: list[Path], out_path: Path, cfg: dict,
                    debug_dir: Path | None = None) -> trimesh.Trimesh:
    engine = detect_engine()
    if engine is None:
        raise RuntimeError("no boolean engine available - pip install manifold3d")
    print(f"Boolean engine: {engine}; {len(tile_paths)} tiles", flush=True)
    dbg = _Debug(debug_dir)
    batch_size = int(cfg["batch_size"])

    intermediates: list[trimesh.Trimesh] = []
    n_batches = (len(tile_paths) + batch_size - 1) // batch_size
    for bi in range(n_batches):
        batch = tile_paths[bi * batch_size:(bi + 1) * batch_size]
        print(f"PROGRESS combine {bi} {n_batches}", flush=True)
        merged = None
        for path in batch:
            try:
                mesh = trimesh.load(path, force="mesh")
            except Exception as e:
                warn(f"failed to load {path}: {e}")
                continue
            if mesh is None or len(mesh.faces) == 0:
                warn(f"empty tile: {path}")
                continue
            diagnose(mesh, Path(path).name)
            mesh = repair(mesh, Path(path).name)
            merged = mesh if merged is None else union_safe(merged, mesh, engine, f"b{bi + 1}")
        if merged is not None:
            dbg.save(merged, f"batch{bi + 1:02d}_result")
            intermediates.append(merged)

    if not intermediates:
        raise RuntimeError("no tiles could be loaded")

    rnd = 0
    while len(intermediates) > 1:
        rnd += 1
        nxt = []
        for i in range(0, len(intermediates) - 1, 2):
            m = union_safe(intermediates[i], intermediates[i + 1], engine, f"r{rnd}p{i // 2}")
            dbg.save(m, f"round{rnd}_pair{i // 2}")
            nxt.append(m)
        if len(intermediates) % 2:
            nxt.append(intermediates[-1])
        intermediates = nxt

    combined = intermediates[0]
    combined.remove_unreferenced_vertices()
    combined.merge_vertices()
    try:
        combined.fix_normals()
    except Exception as e:
        warn(f"final fix_normals failed: {e}")
    if not combined.is_watertight:
        try:
            trimesh.repair.fill_holes(combined)
            combined.fix_normals()
        except Exception as e:
            warn(f"final repair failed: {e}")
    diagnose(combined, "combined")
    dbg.save(combined, "FINAL")
    combined.export(out_path)
    print(f"PROGRESS combine {n_batches} {n_batches}", flush=True)
    return combined


def main(argv: list[str] | None = None) -> int:
    from ..config import Settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--settings", required=True)
    ap.add_argument("--tiles-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--debug-dir", default=None)
    ap.add_argument("--cores", default=None, help="tiles' core boxes (tiling cores.json)")
    ap.add_argument("--fallback-dir", default=None,
                    help="tiles for the boolean fallback (e.g. reduced), if not --tiles-dir")
    a = ap.parse_args(argv)
    s = Settings.load(a.settings, user=False)
    tiles = sorted(Path(a.tiles_dir).glob("*.stl"))
    if not tiles:
        err("no processed tiles found")
        return 1
    cfg = s.section("combine")
    debug = Path(a.debug_dir) if a.debug_dir else None
    if a.cores and cfg.get("method", "partition") == "partition":
        from .tiling import read_cores
        try:
            if try_partition(tiles, Path(a.out), cfg, read_cores(a.cores),
                             float(s["voxel.voxel_size"]),
                             int(s["tiling.max_workers"]) or 1) is not None:
                return 0
        except Exception as e:
            warn(f"partition combine failed ({type(e).__name__}: {e}) - using booleans")
        if a.fallback_dir:
            tiles = sorted(Path(a.fallback_dir).glob("*.stl")) or tiles
    boolean_combine(tiles, Path(a.out), cfg, debug)
    return 0


if __name__ == "__main__":
    sys.exit(main())
