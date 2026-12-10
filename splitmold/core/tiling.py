"""Cut a mesh into overlapping XY tiles."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh


@dataclass
class Tile:
    id: int
    path: Path
    z_offset: float          # original z_min - tile z_min (tile is lifted by this)
    core: tuple[float, float, float, float] = (-math.inf, math.inf, -math.inf, math.inf)
    # the tile's own XY square (x0, x1, y0, y1) without the overlap; infinite on the
    # outside edges. The tiles' cores cover the plane exactly once (see combine.partition).


def auto_overlap_pad(height: float, draft_angle_deg: float, voxel_size: float,
                     safety: float, smooth_sigma_xy: float = 0.0) -> tuple[float, int]:
    """Overlap (mm) must cover the max XY draft growth plus the smoothing reach, so the
    surface near a tile's core edge is the same as its neighbour's; pad (voxels) is the
    same + margin."""
    growth = height * math.tan(math.radians(draft_angle_deg))
    smooth = (4.0 * smooth_sigma_xy + 3.0) * voxel_size
    overlap = math.ceil(growth * safety + smooth)
    pad = math.ceil(overlap / voxel_size) + 4
    return float(overlap), int(pad)


def clip_to_box(mesh: trimesh.Trimesh, xmin: float, xmax: float,
                ymin: float, ymax: float) -> trimesh.Trimesh | None:
    center = mesh.bounds.mean(axis=0)
    m = mesh
    planes = [
        ([1, 0, 0], [xmin, center[1], center[2]]),
        ([-1, 0, 0], [xmax, center[1], center[2]]),
        ([0, 1, 0], [center[0], ymin, center[2]]),
        ([0, -1, 0], [center[0], ymax, center[2]]),
    ]
    for normal, origin in planes:
        m = trimesh.intersections.slice_mesh_plane(m, plane_normal=normal, plane_origin=origin)
        if m is None or len(m.faces) == 0:
            return None
    m = m.copy()
    m.remove_unreferenced_vertices()
    m.merge_vertices()
    m.fix_normals()
    return m


def grid_lines(lo: float, hi: float, tile_size: float) -> np.ndarray:
    """Tile starts covering [lo, hi]: whole multiples of the tile size, so the grid is
    the same whatever the part's bounds. Both split halves then share it: the bottom
    half is turned over (y -> -y), which maps multiples of the tile size onto multiples,
    so a tile cell is the same area of the parting plane in either half. (Detail
    previews select cells of this grid.)"""
    k0 = int(np.floor(lo / tile_size + 1e-9))
    k1 = int(np.ceil(hi / tile_size - 1e-9))
    return np.arange(k0, max(k1, k0 + 1)) * float(tile_size)


def cell_index(v: float, tile_size: float) -> int:
    """Grid cell of a tile start (cell k covers [k, k+1) x tile_size)."""
    return int(round(v / tile_size))


def cells_for_box(x0: float, x1: float, y0: float, y1: float,
                  tile_size: float) -> tuple[int, int, int, int]:
    """Inclusive cell ranges (kx0, kx1, ky0, ky1) of the tile grid covering a box."""
    xa, xb = sorted((x0, x1))
    ya, yb = sorted((y0, y1))
    k = lambda v, f: int(f(v / tile_size + (1e-9 if f is np.floor else -1e-9)))
    return (k(xa, np.floor), max(k(xb, np.ceil) - 1, k(xa, np.floor)),
            k(ya, np.floor), max(k(yb, np.ceil) - 1, k(ya, np.floor)))


def make_tiles(mesh: trimesh.Trimesh, tile_size: float, overlap: float,
               out_dir: Path, progress=None,
               cells: tuple[int, int, int, int] | None = None) -> list[Tile]:
    """`cells` = (kx0, kx1, ky0, ky1), inclusive cell ranges: only those tiles are made
    (a detail preview). They are exactly the tiles a full run makes there."""
    out_dir.mkdir(parents=True, exist_ok=True)
    lo, hi = mesh.bounds
    xs, ys = grid_lines(lo[0], hi[0], tile_size), grid_lines(lo[1], hi[1], tile_size)
    total = len(xs) * len(ys)
    tiles: list[Tile] = []
    done = 0
    for i, x0 in enumerate(xs):
        for j, y0 in enumerate(ys):
            done += 1
            if progress:
                progress(done, total)
            if cells is not None and not (
                    cells[0] <= cell_index(x0, tile_size) <= cells[1]
                    and cells[2] <= cell_index(y0, tile_size) <= cells[3]):
                continue
            x1 = min(x0 + tile_size, hi[0])
            y1 = min(y0 + tile_size, hi[1])
            t = clip_to_box(mesh, x0 - overlap, x1 + overlap, y0 - overlap, y1 + overlap)
            if t is None:
                continue
            core = (-math.inf if i == 0 else float(x0),
                    math.inf if i == len(xs) - 1 else float(x0 + tile_size),
                    -math.inf if j == 0 else float(y0),
                    math.inf if j == len(ys) - 1 else float(y0 + tile_size))
            tid = len(tiles)
            path = out_dir / f"tile_{tid}.stl"
            t.export(path)
            tiles.append(Tile(tid, path, float(lo[2] - t.bounds[0][2]), core))

    (out_dir / "offsets.json").write_text(
        json.dumps({str(t.id): t.z_offset for t in tiles}, indent=2))
    write_cores(out_dir / "cores.json", tiles)
    return tiles


def write_cores(path: Path, tiles: list[Tile]) -> None:
    fin = lambda v: v if math.isfinite(v) else None          # JSON has no infinity
    path.write_text(json.dumps({t.path.stem: [fin(v) for v in t.core] for t in tiles}))


def read_cores(path: Path) -> dict[str, tuple[float, float, float, float]]:
    raw = json.loads(Path(path).read_text())
    inf = (-math.inf, math.inf, -math.inf, math.inf)
    return {k: tuple(inf[i] if v is None else float(v) for i, v in enumerate(c))
            for k, c in raw.items()}
