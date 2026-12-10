"""Voxel draft for one tile: voxelize -> fill undercuts -> grow draft -> surface.

CLI (used by the pipeline, one process per tile):
    python -m splitmold.core.voxel_draft IN.stl OUT.stl --settings S.toml --pad P --z-offset Z
Exit codes: 0 ok, 3 tile produced no surface (empty), 1 error.
"""
from __future__ import annotations

import argparse
import sys
import time

import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure

EXIT_EMPTY = 3


class EmptyTile(Exception):
    pass


def _timer():
    t = [time.perf_counter()]

    def tick(label: str) -> None:
        now = time.perf_counter()
        print(f"  [{now - t[0]:6.2f}s] {label}", flush=True)
        t[0] = now
    return tick


def lattice(lo: np.ndarray, hi: np.ndarray, pitch: float, pad: int, floor_z: float,
            below: int) -> tuple[np.ndarray, tuple[int, int, int]]:
    """Grid covering [lo, hi] on the global lattice.

    Every tile uses the same lattice, so neighbouring tiles line up voxel for voxel and
    all share one floor:
    - XY cell centres sit at whole multiples of `pitch`, plus `pad` cells around.
    - Z layer centres sit at floor_z + (k + 0.5) * pitch, with `below` layers under the
      floor.
    Returns (origin = centre of cell 0,0,0, shape)."""
    i0 = np.floor(lo[:2] / pitch).astype(int) - pad
    i1 = np.ceil(hi[:2] / pitch).astype(int) + pad
    nz_above = int(np.ceil((hi[2] - floor_z) / pitch)) + 2
    origin = np.array([i0[0] * pitch, i0[1] * pitch, floor_z + (0.5 - below) * pitch])
    shape = (int(i1[0] - i0[0] + 1), int(i1[1] - i0[1] + 1), below + max(nz_above, 1))
    return origin, shape


def column_fill(mesh: trimesh.Trimesh, pitch: float, pad: int, floor_z: float,
                below: int) -> tuple[np.ndarray, np.ndarray]:
    """Voxelize with undercuts already filled: a voxel is solid if it lies below the
    part's top surface in its column. Returns (bool grid[x,y,z], origin).

    Every column is solid all the way down from its topmost solid voxel anyway, so only
    the top surface matters. That is found with one ray straight down per column. Unlike
    inside/outside tests, this doesn't need the mesh to be closed: open, overlapping or
    sliver bodies (common in real STLs, and every tile is open where it was clipped)
    can't flip columns on or off."""
    origin, shape = lattice(mesh.bounds[0], mesh.bounds[1], pitch, pad, floor_z, below)
    xs = origin[0] + np.arange(shape[0]) * pitch
    ys = origin[1] + np.arange(shape[1]) * pitch
    gx, gy = np.meshgrid(xs, ys, indexing="ij")
    # a tiny irrational nudge keeps rays off shared triangle edges and vertices
    jx, jy = pitch * 1.234567e-4, pitch * 2.345679e-4
    ray_o = np.column_stack([gx.ravel() + jx, gy.ravel() + jy,
                             np.full(gx.size, mesh.bounds[1][2] + 10 * pitch)])
    ray_d = np.tile([0.0, 0.0, -1.0], (len(ray_o), 1))
    top = np.full(gx.size, -np.inf)
    # only cast the columns inside the mesh's XY bounds
    lo, hi = mesh.bounds[0][:2] - pitch, mesh.bounds[1][:2] + pitch
    cand = np.flatnonzero((ray_o[:, 0] >= lo[0]) & (ray_o[:, 0] <= hi[0]) &
                          (ray_o[:, 1] >= lo[1]) & (ray_o[:, 1] <= hi[1]))
    if len(cand):
        loc, idx, _ = mesh.ray.intersects_location(ray_o[cand], ray_d[cand],
                                                   multiple_hits=False)
        if len(idx):
            np.maximum.at(top, cand[idx], loc[:, 2])
    top = top.reshape(shape[:2])
    zc = origin[2] + np.arange(shape[2]) * pitch
    volume = zc[None, None, :] <= top[:, :, None]
    print(f"  Grid: {volume.shape}  columns hit: {int(np.isfinite(top).sum())}", flush=True)
    return volume, origin


def voxelize(mesh: trimesh.Trimesh, pitch: float, pad: int, z_offset: float,
             extra_floor_layers: int) -> tuple[np.ndarray, np.ndarray]:
    """True inside/outside voxelization (used for recesses, which need to know where the
    solid actually is, not just its top). Returns (bool grid[x,y,z], origin)."""
    vox = mesh.voxelized(pitch=pitch, method="ray")
    volume = vox.matrix.astype(bool)
    origin = np.array(vox.transform[:3, 3], dtype=float)
    print(f"  Grid: {volume.shape}", flush=True)

    extra = int(abs(z_offset) / pitch) + extra_floor_layers
    if extra > 0:
        volume = np.pad(volume, ((0, 0), (0, 0), (extra, 0)), mode="constant")
        origin[2] -= extra * pitch

    volume = np.pad(volume, pad, mode="constant")
    origin -= pad * pitch

    border = pad - 1
    if border > 0:
        volume[:border, :, :] = False
        volume[-border:, :, :] = False
        volume[:, :border, :] = False
        volume[:, -border:, :] = False
    return volume, origin


def fill_undercuts(volume: np.ndarray) -> np.ndarray:
    """Every voxel below a solid voxel becomes solid (pull direction +Z)."""
    return np.maximum.accumulate(volume[:, :, ::-1], axis=2)[:, :, ::-1]


def draft_down(vol: np.ndarray, draft_angle_deg: float) -> np.ndarray:
    """Grow every layer outward going down, by tan(angle) voxels per layer, as a true
    circle (Euclidean), accumulating downward:

        solid(z) = union over z' >= z of  dilate(vol(z'), (z' - z) * tan(angle))

    With d_z = distance from each cell to the solid of layer z, and
    G(z) = min over z' >= z of ( d_z' - (z' - z) * tan ), a cell is solid when
    G(z) <= 0. That gives the recurrence G(z) = min(d_z, G(z+1) - tan): one distance
    transform per layer, and exact (up to cell-centre sampling) for any angle.

    (Growing by the 8 neighbours instead grows a square each step, which turns round
    outlines into axis-aligned squares on tall parts.)"""
    out = vol.copy()
    t = float(np.tan(np.deg2rad(draft_angle_deg)))
    layers = np.flatnonzero(vol.any(axis=(0, 1)))
    if not len(layers) or t <= 0:
        return out
    G = None
    for z in range(int(layers[-1]), -1, -1):
        layer = vol[:, :, z]
        if not layer.any():
            d = np.full(layer.shape, np.inf, dtype=np.float32)
        elif layer.all():
            d = np.zeros(layer.shape, dtype=np.float32)
        else:
            d = ndimage.distance_transform_edt(~layer).astype(np.float32)
        G = d if G is None else np.minimum(d, G - t)
        out[:, :, z] = G <= 1e-6
    return out


def apply_draft(filled: np.ndarray, draft_angle_deg: float) -> np.ndarray:
    """Draft the (undercut-filled) solid: each layer grows outward going down."""
    return draft_down(filled, draft_angle_deg)


def surface(draft: np.ndarray, origin: np.ndarray, pitch: float,
            sigma_xy: float, sigma_z: float, z_offset: float) -> trimesh.Trimesh:
    """Smooth the occupancy grid and extract a surface with marching cubes."""
    smoothed = ndimage.gaussian_filter(draft.astype(np.float32),
                                       sigma=[sigma_xy, sigma_xy, sigma_z]) > 0.5
    smoothed = np.pad(smoothed, 1)
    try:
        verts, faces, _, _ = measure.marching_cubes(
            smoothed.astype(np.float32), level=0.5, allow_degenerate=False)
    except (RuntimeError, ValueError) as e:
        raise EmptyTile(str(e)) from e

    verts -= 1
    verts = verts * pitch + origin
    if z_offset != 0.0:
        verts[:, 2] -= z_offset

    out = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    # Cut below the mesh's own minimum so the floor face is kept.
    try:
        z_cut = out.bounds[0][2] - pitch * 0.5
        out = out.slice_plane(plane_origin=[0, 0, z_cut], plane_normal=[0, 0, 1])
    except Exception:
        pass
    out.remove_unreferenced_vertices()
    out.merge_vertices()
    out.update_faces(out.nondegenerate_faces())
    out.fix_normals()
    return out


def subtract_void(draft: np.ndarray, origin: np.ndarray, pitch: float, z_offset: float,
                  void_path: str) -> np.ndarray:
    """Subtract the globally computed recess void (see core.recess.compute_void)."""
    from .recess import VoidGrid

    void = VoidGrid.load(void_path).sample(origin, draft.shape, pitch, z_shift=z_offset)
    if void.any():
        print(f"  recess void: {int(void.sum())} voxels removed", flush=True)
    return draft & ~void


def world_z(origin: np.ndarray, nz: int, pitch: float, z_offset: float) -> np.ndarray:
    """World (mesh) z of each layer centre of a lifted tile grid."""
    return origin[2] + np.arange(nz) * pitch - z_offset


def floor_layer(origin: np.ndarray, nz: int, pitch: float, z_offset: float,
                floor_z: float) -> int:
    """Index of the first layer whose centre is at/above the floor."""
    return int(np.searchsorted(world_z(origin, nz, pitch, z_offset), floor_z - 1e-9))


def stage_a(in_path: str, vox_cfg: dict, pad: int, floor_z: float | None = None,
            recess_void: str | None = None, tick=None) -> tuple[np.ndarray, np.ndarray]:
    """Voxelize (undercuts filled), draft, remove recess voids. Returns (solid, origin).

    The grid is in world coordinates on the global lattice, with its floor at `floor_z`
    (the whole part's base, not this tile's)."""
    tick = tick or _timer()
    pitch = float(vox_cfg["voxel_size"])
    mesh = trimesh.load(in_path, force="mesh")
    if floor_z is None:
        floor_z = float(mesh.bounds[0][2])
    print(f"-- {in_path}  pad={pad}  floor_z={floor_z:.4f}", flush=True)
    below = max(int(vox_cfg["extra_floor_layers"]), 2)
    volume, origin = column_fill(mesh, pitch, pad, floor_z, below)
    tick("voxelized")
    draft = apply_draft(volume, float(vox_cfg["draft_angle_deg"]))
    if recess_void:
        draft = subtract_void(draft, origin, pitch, 0.0, recess_void)
    tick("drafted")
    return draft, origin


def add_rim_ridge(draft: np.ndarray, origin: np.ndarray, pitch: float, z_offset: float,
                  floor_z: float, ridge_path: str) -> np.ndarray:
    """Add the parting-outline matching ridge: solid where 0 <= z - floor <= H(x, y)."""
    from .grids import Grid2D

    H = Grid2D.load(ridge_path).sample(origin[:2], draft.shape[:2], pitch, fill=-1.0)
    if not (H >= 0).any():
        return draft
    zrel = world_z(origin, draft.shape[2], pitch, z_offset) - floor_z
    add = (H[:, :, None] >= zrel[None, None, :]) & (zrel >= 0)[None, None, :]
    print(f"  rim ridge: {int((add & ~draft).sum())} voxels added", flush=True)
    return draft | add


def stage_b(draft: np.ndarray, origin: np.ndarray, out_path: str, vox_cfg: dict,
            z_offset: float = 0.0, floor_z: float | None = None, cut_floor: bool = False,
            ridge: str | None = None, tick=None) -> trimesh.Trimesh:
    """Optional rim ridge and floor cut, then smooth + surface + export."""
    tick = tick or _timer()
    pitch = float(vox_cfg["voxel_size"])
    if ridge and floor_z is not None:
        draft = add_rim_ridge(draft, origin, pitch, z_offset, floor_z, ridge)
    if cut_floor and floor_z is not None:
        k = floor_layer(origin, draft.shape[2], pitch, z_offset, floor_z)
        draft[:, :, :k] = False
    out = surface(draft, origin, pitch, float(vox_cfg["smooth_sigma_xy"]),
                  float(vox_cfg["smooth_sigma_z"]), z_offset)
    tick("surfaced")
    print(f"  faces={len(out.faces)} watertight={out.is_watertight}", flush=True)
    out.export(out_path)
    return out


def save_stage_a(path: str, draft: np.ndarray, origin: np.ndarray, footprint_path: str | None,
                 pitch: float, z_offset: float, floor_z: float) -> None:
    """Save occupancy for stage B, and the drafted footprint at the floor (parting face)."""
    np.savez_compressed(path, bits=np.packbits(draft, axis=None), shape=draft.shape,
                        origin=origin)
    if footprint_path:
        from .grids import Grid2D
        k = floor_layer(origin, draft.shape[2], pitch, z_offset, floor_z)
        k = min(k, draft.shape[2] - 1)
        Grid2D(draft[:, :, k].copy(), origin[:2].copy(), pitch).save(footprint_path)


def load_stage_a(path: str) -> tuple[np.ndarray, np.ndarray]:
    d = np.load(path)
    shape = tuple(int(s) for s in d["shape"])
    bits = np.unpackbits(d["bits"], count=int(np.prod(shape))).astype(bool)
    return bits.reshape(shape), d["origin"]


def process_tile(in_path: str, out_path: str, vox_cfg: dict, pad: int,
                 recess_void: str | None = None, floor_z: float | None = None,
                 cut_floor: bool = False) -> trimesh.Trimesh:
    """Both stages in one go (single patterns)."""
    tick = _timer()
    draft, origin = stage_a(in_path, vox_cfg, pad, floor_z, recess_void, tick)
    return stage_b(draft, origin, out_path, vox_cfg, 0.0, floor_z, cut_floor, tick=tick)


def main(argv: list[str] | None = None) -> int:
    from ..config import Settings

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--settings", required=True)
    ap.add_argument("--pad", type=int, required=True)
    ap.add_argument("--z-offset", type=float, default=0.0,
                    help="ignored (tiles now share one world-space grid); kept for old scripts")
    ap.add_argument("--recess-void", default=None)
    ap.add_argument("--floor-z", type=float, default=None, help="mesh floor / parting plane z")
    ap.add_argument("--cut-floor", action="store_true", help="remove everything below floor-z")
    ap.add_argument("--stage", choices=("all", "A", "B"), default="all")
    ap.add_argument("--occ", default=None, help="stage A output / stage B input (.npz)")
    ap.add_argument("--footprint", default=None, help="stage A: footprint at floor-z (.npz)")
    ap.add_argument("--ridge", default=None, help="stage B: rim ridge height map (.npz)")
    a = ap.parse_args(argv)

    s = Settings.load(a.settings, user=False)
    vox = s.section("voxel")
    try:
        if a.stage == "all":
            process_tile(a.input, a.output, vox, a.pad, a.recess_void, a.floor_z, a.cut_floor)
        elif a.stage == "A":
            draft, origin = stage_a(a.input, vox, a.pad, a.floor_z, a.recess_void)
            save_stage_a(a.occ, draft, origin, a.footprint, float(vox["voxel_size"]),
                         0.0, a.floor_z if a.floor_z is not None else 0.0)
        else:
            draft, origin = load_stage_a(a.occ)
            stage_b(draft, origin, a.output, vox, 0.0, a.floor_z, a.cut_floor, a.ridge)
    except EmptyTile as e:
        print(f"  empty tile: {e}", flush=True)
        return EXIT_EMPTY
    return 0


if __name__ == "__main__":
    sys.exit(main())
