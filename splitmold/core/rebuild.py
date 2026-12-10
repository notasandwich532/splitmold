"""Poisson surface reconstruction (open3d) + feature-adaptive smoothing.

CLI: python -m splitmold.core.rebuild IN.stl OUT.stl --settings S.toml
Runs as a child process so it can use a different interpreter (paths.rebuild_python).
"""
from __future__ import annotations

import argparse
import sys
import warnings

import numpy as np
import trimesh


OCTREE_MARGIN = 1.1     # open3d's default: the octree spans 1.1 x the points' extent


def auto_resolution(extent: float, area: float, voxel: float, cell_voxels: float,
                    points_per_cell: float, max_points: int) -> tuple[int, int, float, float]:
    """Poisson settings that keep a fixed detail size whatever the part's size.

    The finest octree cell is extent * scale / 2^depth. A fixed depth therefore loses
    detail on big parts (depth 10 on a 260 mm part: 0.28 mm cells, coarser than 0.1 mm
    voxels) and wastes time on small ones. Here the target cell is `cell_voxels` voxels:
    depth is the smallest giving cells at least that fine, and the octree's scale is
    widened so the cell is exactly the target (the same detail for a whole part and for a
    few tiles of it). Points: `points_per_cell` per finest cell of surface.
    Returns (points, depth, scale, cell_mm)."""
    cell = max(cell_voxels * voxel, 1e-6)
    depth = max(1, int(np.ceil(np.log2(OCTREE_MARGIN * extent / cell))))
    scale = cell * 2 ** depth / max(extent, 1e-9)          # >= OCTREE_MARGIN
    points = int(min(max(area / cell ** 2 * points_per_cell, 10_000), max_points))
    return points, depth, float(scale), float(cell)


def poisson(in_path: str, point_count: int, depth: int, density_trim: float,
            sampler: str = "uniform", auto: dict | None = None) -> trimesh.Trimesh:
    """`auto`: voxel, cell_voxels, points_per_cell, max_points -> point_count and depth
    are worked out from the mesh (see auto_resolution) instead."""
    warnings.filterwarnings("ignore")
    import open3d as o3d

    mesh = o3d.io.read_triangle_mesh(in_path)
    if not mesh.has_triangles():
        raise ValueError(f"no triangles in {in_path}")
    print(f"[rebuild] input triangles={len(mesh.triangles):,}", flush=True)
    scale = OCTREE_MARGIN
    if auto:
        extent = float(max(mesh.get_axis_aligned_bounding_box().get_extent()))
        point_count, depth, scale, cell = auto_resolution(
            extent, float(mesh.get_surface_area()), auto["voxel"], auto["cell_voxels"],
            auto["points_per_cell"], auto["max_points"])
        capped = " (capped by Max sample points)" if point_count >= auto["max_points"] else ""
        print(f"[rebuild] matching {auto['voxel']:g} mm voxels: {cell:.3g} mm cells over "
              f"{extent:.1f} mm -> depth {depth}, {point_count:,} points{capped}", flush=True)
    mesh.compute_vertex_normals()
    # Uniform (area-weighted random) points give the same surface as Poisson-disk ones
    # once points are dense compared with the octree cells (measured: 0.002 mm mean
    # difference at 1M points), and take ~0.3 s instead of ~110 s.
    if sampler == "poisson_disk":
        print(f"[rebuild] sampling {point_count:,} points (Poisson disk)", flush=True)
        pcd = mesh.sample_points_poisson_disk(point_count)
    else:
        print(f"[rebuild] sampling {point_count:,} points (uniform)", flush=True)
        pcd = mesh.sample_points_uniformly(point_count)
    # Points inherit the mesh's (outward, consistently oriented) vertex normals.
    # Re-estimating them loses the orientation, and Poisson then invents phantom
    # shells inside concave regions such as kept recesses.
    if not pcd.has_normals():
        pcd.estimate_normals()
        pcd.orient_normals_consistent_tangent_plane(30)
    del mesh
    print(f"[rebuild] Poisson reconstruction depth={depth}", flush=True)
    rec, densities = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(
        pcd, depth=depth, scale=scale)
    del pcd
    densities = np.asarray(densities)
    if density_trim > 0:
        rec.remove_vertices_by_mask(densities < np.quantile(densities, density_trim))
    print(f"[rebuild] reconstructed triangles={len(rec.triangles):,}", flush=True)
    return trimesh.Trimesh(vertices=np.asarray(rec.vertices),
                           faces=np.asarray(rec.triangles), process=False)


def smooth(tm: trimesh.Trimesh, fa_angle: float, fa_iters: int, boundary_iters: int,
           pin_bottom: float) -> trimesh.Trimesh:
    z_min = tm.vertices[:, 2].min()
    pinned = tm.vertices[:, 2] < z_min + pin_bottom

    if fa_iters > 0:
        print(f"[rebuild] feature-adaptive Laplacian x{fa_iters}", flush=True)
        sharp_cos = np.cos(np.radians(fa_angle))
        adj_faces = tm.face_adjacency
        adj_edges = tm.face_adjacency_edges
        a, b = adj_edges[:, 0], adj_edges[:, 1]
        nv = len(tm.vertices)
        ab = np.concatenate([a, b])
        ba = np.concatenate([b, a])
        faces = tm.faces
        for _ in range(fa_iters):
            verts = np.asarray(tm.vertices)
            fn = _face_normals(verts, faces)
            dot = (fn[adj_faces[:, 0]] * fn[adj_faces[:, 1]]).sum(axis=1).clip(-1.0, 1.0)
            w = ((dot - sharp_cos) / (1.0 - sharp_cos + 1e-8)).clip(0.0, 1.0)
            ww = np.concatenate([w, w])
            # bincount instead of np.add.at: same sums, many times faster
            w_sum = 1.0 + np.bincount(ab, ww, minlength=nv)
            new_v = np.empty_like(verts)
            for k in range(3):
                new_v[:, k] = (verts[:, k] + np.bincount(ab, ww * verts[ba, k], minlength=nv)) / w_sum
            new_v[pinned] = verts[pinned]
            tm.vertices = new_v

    if boundary_iters > 0:
        print(f"[rebuild] boundary-aware polish x{boundary_iters}", flush=True)
        boundary = np.zeros(len(tm.vertices), dtype=bool)
        open_edges = trimesh.grouping.group_rows(tm.edges_sorted, require_count=1)
        boundary[tm.edges_sorted[open_edges].ravel()] = True
        boundary |= pinned
        e = tm.edges_unique
        ab = np.concatenate([e[:, 0], e[:, 1]])
        ba = np.concatenate([e[:, 1], e[:, 0]])
        nv = len(tm.vertices)
        n_cnt = np.bincount(ab, minlength=nv).astype(float)
        okm = n_cnt > 0
        for _ in range(boundary_iters):
            verts = np.asarray(tm.vertices)
            new_v = verts.copy()
            for k in range(3):
                avg = np.bincount(ab, verts[ba, k], minlength=nv)
                new_v[okm, k] += 0.5 * (avg[okm] / n_cnt[okm] - verts[okm, k])
            new_v[boundary] = verts[boundary]
            tm.vertices = new_v
    return tm


def _face_normals(v: np.ndarray, f: np.ndarray) -> np.ndarray:
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return n / np.where(ln > 0, ln, 1.0)


def rebuild(in_path: str, out_path: str, cfg: dict,
            voxel_size: float | None = None) -> trimesh.Trimesh:
    auto = None
    if cfg.get("auto_resolution") and voxel_size:
        auto = {"voxel": float(voxel_size), "cell_voxels": float(cfg["cell_voxels"]),
                "points_per_cell": float(cfg["points_per_cell"]),
                "max_points": int(cfg["max_points"])}
    tm = poisson(in_path, int(cfg["point_count"]), int(cfg["poisson_depth"]),
                 float(cfg["density_trim"]), str(cfg.get("sampler", "uniform")), auto)
    tm = smooth(tm, float(cfg["fa_laplacian_angle"]), int(cfg["fa_laplacian_iters"]),
                int(cfg["boundary_lap_iters"]), float(cfg["pin_bottom_z_thresh"]))
    tm.export(out_path)
    print(f"[rebuild] saved {out_path} triangles={len(tm.faces):,}", flush=True)
    return tm


def main(argv: list[str] | None = None) -> int:
    from ..config import Settings

    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--settings", required=True)
    a = ap.parse_args(argv)
    s = Settings.load(a.settings, user=False)
    rebuild(a.input, a.output, s.section("reconstruct"), s["voxel.voxel_size"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
