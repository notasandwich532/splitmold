"""Keep-recess support: underside recesses that stay open and become green-sand cores.

* The user selects the recess ceiling faces (downward-facing, open to the floor).
* Those faces are rasterised into a global XY mask on the voxel grid.
* In each tile, masked columns keep their empty run below the first solid voxel
  (the recess void V). V gets *reverse* draft: it widens going down at
  recess.draft_angle_deg, so the sand plug releases when the pattern is pulled up.
* Final solid = normally drafted solid minus the drafted void.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


# ----------------------------------------------------------------------------------
# Global XY mask
# ----------------------------------------------------------------------------------
@dataclass
class RecessMask:
    mask: np.ndarray          # bool [nx, ny]; cell (i, j) centre = origin + (i, j) * pitch
    origin: np.ndarray        # (2,) XY of cell (0, 0) centre
    pitch: float

    def save(self, path: str | Path) -> None:
        np.savez_compressed(path, mask=self.mask, origin=self.origin, pitch=self.pitch)

    @classmethod
    def load(cls, path: str | Path) -> "RecessMask":
        d = np.load(path)
        return cls(d["mask"].astype(bool), d["origin"], float(d["pitch"]))

    def sample(self, origin_xy: np.ndarray, shape_xy: tuple[int, int], pitch: float) -> np.ndarray:
        """Nearest-cell resample onto another grid (a tile's XY layout)."""
        xs = origin_xy[0] + np.arange(shape_xy[0]) * pitch
        ys = origin_xy[1] + np.arange(shape_xy[1]) * pitch
        ix = np.rint((xs - self.origin[0]) / self.pitch).astype(np.int64)
        iy = np.rint((ys - self.origin[1]) / self.pitch).astype(np.int64)
        okx = (ix >= 0) & (ix < self.mask.shape[0])
        oky = (iy >= 0) & (iy < self.mask.shape[1])
        out = np.zeros(shape_xy, dtype=bool)
        sub = self.mask[np.ix_(ix[okx], iy[oky])]
        out[np.ix_(np.flatnonzero(okx), np.flatnonzero(oky))] = sub
        return out


def rasterize_faces_xy(mesh: trimesh.Trimesh, face_ids: np.ndarray, pitch: float,
                       grow: int = 1) -> RecessMask:
    """Rasterise the XY projection of `face_ids` (cell-centre sampling, then grow)."""
    from skimage.draw import polygon

    tris = mesh.triangles[np.asarray(face_ids, dtype=np.int64)][:, :, :2]
    lo = tris.reshape(-1, 2).min(axis=0) - (grow + 2) * pitch
    hi = tris.reshape(-1, 2).max(axis=0) + (grow + 2) * pitch
    shape = tuple(np.ceil((hi - lo) / pitch).astype(int) + 1)
    mask = np.zeros(shape, dtype=bool)
    g = (tris - lo) / pitch
    for t in g:
        rr, cc = polygon(t[:, 0], t[:, 1], shape=shape)
        mask[rr, cc] = True
        # thin triangles may cover no cell centre: mark their vertices' cells
        vi = np.rint(t).astype(int)
        mask[vi[:, 0], vi[:, 1]] = True
    if grow > 0:
        mask = ndimage.binary_dilation(mask, iterations=grow)
    return RecessMask(mask, lo, pitch)


# ----------------------------------------------------------------------------------
# Voxel operations (used inside the tile worker)
# ----------------------------------------------------------------------------------
def recess_void(volume: np.ndarray, mask2d: np.ndarray) -> np.ndarray:
    """Empty voxels below the lowest solid voxel, in masked columns that contain solid."""
    above_first = np.maximum.accumulate(volume, axis=2)      # True at/above lowest solid
    cols = mask2d & volume.any(axis=2)
    return ~above_first & cols[:, :, None]


def reverse_draft(void: np.ndarray, draft_angle_deg: float) -> np.ndarray:
    """Grow the void outward going *down* (round, see voxel_draft.draft_down), so it
    is non-increasing going up."""
    from .voxel_draft import draft_down

    return draft_down(void, draft_angle_deg)


def min_wall_thickness(solid: np.ndarray, void: np.ndarray, pitch: float,
                       border: int = 0, untrusted: np.ndarray | None = None,
                       skip: np.ndarray | None = None, z_from: int = 0) -> float:
    """Smallest XY distance (mm) from the drafted void to the outside of `solid`.

    `solid` is the drafted solid *before* the void is removed. Returns inf if no void.
    0 means the void breaks through the outer wall. `border` voxels at the XY edge of
    the grid, and `untrusted` XY cells (artificial cuts), count as solid, not outside.
    The void's edges in `skip` XY cells (open to the side on purpose) aren't measured,
    nor layers below `z_from` (under the floor, cut off anyway).
    """
    best = np.inf
    zs = np.flatnonzero(void.any(axis=(0, 1)))
    zs = zs[zs >= z_from]
    for z in zs:
        layer_solid = solid[:, :, z].copy()
        v = void[:, :, z]
        if not layer_solid.any():
            continue
        if border > 0:
            layer_solid[:border, :] = layer_solid[-border:, :] = True
            layer_solid[:, :border] = layer_solid[:, -border:] = True
        if untrusted is not None:
            layer_solid |= untrusted
        d = ndimage.distance_transform_edt(layer_solid | v)
        edge = v & ~ndimage.binary_erosion(v)
        if skip is not None:
            edge &= ~skip
        if edge.any():
            best = min(best, float(d[edge].min()) - 1.0)
    return max(best, 0.0) * pitch if np.isfinite(best) else np.inf


# ----------------------------------------------------------------------------------
# Global void grid (computed once, subtracted by every tile)
# ----------------------------------------------------------------------------------
@dataclass
class VoidGrid:
    grid: np.ndarray          # bool [nx, ny, nz]
    origin: np.ndarray        # (3,) centre of cell (0, 0, 0), mesh coordinates
    pitch: float

    def save(self, path: str | Path) -> None:
        np.savez_compressed(path, grid=self.grid, origin=self.origin, pitch=self.pitch)

    @classmethod
    def load(cls, path: str | Path) -> "VoidGrid":
        d = np.load(path)
        return cls(d["grid"].astype(bool), d["origin"], float(d["pitch"]))

    def on_lattice(self, floor_z: float) -> "VoidGrid":
        """The same void resampled onto the tiles' lattice: XY cell centres at whole
        multiples of the pitch, layer centres at floor_z + (k + 0.5) * pitch. Every tile
        then looks up whole cells; off the lattice, a lookup can sit on a rounding tie
        that neighbouring tiles break differently, and their seams would not match."""
        p = self.pitch
        lo = np.array([np.floor(self.origin[0] / p) * p, np.floor(self.origin[1] / p) * p,
                       floor_z + (np.floor((self.origin[2] - floor_z) / p - 0.5) + 0.5) * p])
        shape = tuple(int(n) + 1 for n in self.grid.shape)
        return VoidGrid(self.sample(lo, shape, p), lo, p)

    def sample(self, origin: np.ndarray, shape: tuple[int, int, int], pitch: float,
               z_shift: float = 0.0) -> np.ndarray:
        """Nearest-cell resample onto a tile grid. `z_shift` is subtracted from the tile's
        z (tiles are lifted by their z_offset). Below the grid bottom the bottom layer
        continues downward, so the void stays open through any plinth."""
        idx = []
        for ax in range(3):
            c = origin[ax] + np.arange(shape[ax]) * pitch - (z_shift if ax == 2 else 0.0)
            idx.append(np.rint((c - self.origin[ax]) / self.pitch).astype(np.int64))
        ix, iy, iz = idx
        okx = (ix >= 0) & (ix < self.grid.shape[0])
        oky = (iy >= 0) & (iy < self.grid.shape[1])
        okz = iz < self.grid.shape[2]
        iz = np.clip(iz, 0, None)
        out = np.zeros(shape, dtype=bool)
        sub = self.grid[np.ix_(ix[okx], iy[oky], iz[okz])]
        out[np.ix_(np.flatnonzero(okx), np.flatnonzero(oky), np.flatnonzero(okz))] = sub
        return out


def add_plugs(volume: np.ndarray, origin: np.ndarray, pitch: float, z_off: float,
              plugs) -> None:
    """Make the voxels inside each hole plug (a convex solid, mesh coordinates) solid."""
    for plug in plugs or []:
        lo = np.floor((plug.bounds[0] + [0, 0, z_off] - origin) / pitch).astype(int)
        hi = np.ceil((plug.bounds[1] + [0, 0, z_off] - origin) / pitch).astype(int) + 1
        lo = np.clip(lo, 0, volume.shape)
        hi = np.clip(hi, 0, volume.shape)
        if np.any(hi <= lo):
            continue
        from scipy.spatial import ConvexHull
        eq = ConvexHull(plug.vertices).equations      # n . x + c <= 0 inside
        axes = [origin[k] + np.arange(lo[k], hi[k]) * pitch for k in range(3)]
        g = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
        g[:, 2] -= z_off
        inside = np.empty(len(g), dtype=bool)
        step = max(1, 4_000_000 // max(len(eq), 1))
        for a in range(0, len(g), step):
            inside[a:a + step] = (g[a:a + step] @ eq[:, :3].T + eq[:, 3] <= 1e-9).all(axis=1)
        sub = volume[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
        sub |= inside.reshape(sub.shape)


def hole_discs(mask: RecessMask, mouths, floor_z: float) -> list[np.ndarray | None]:
    """For each mouth: the disc of mask cells under it if it opens down into a recess
    (most of the ring around it is recess), else None."""
    out: list[np.ndarray | None] = [None] * len(mouths or [])
    if not mask.mask.any():
        return out
    ii, jj = np.meshgrid(np.arange(mask.mask.shape[0]), np.arange(mask.mask.shape[1]),
                         indexing="ij")
    cx = mask.origin[0] + ii * mask.pitch
    cy = mask.origin[1] + jj * mask.pitch
    for k, q in enumerate(mouths or []):
        if q.out[2] > -0.5 or q.point[2] <= floor_z + mask.pitch:
            continue                                # not facing down, or on the floor
        d = np.hypot(cx - q.point[0], cy - q.point[1])
        ring = (d > q.radius + 1.5 * mask.pitch) & (d < q.radius + 4.0 * mask.pitch)
        if ring.any() and mask.mask[ring].mean() >= 0.5:
            out[k] = d <= q.radius + 1.5 * mask.pitch
    return out


def add_hole_discs(mask: RecessMask, mouths, floor_z: float) -> int:
    """Extend the recess mask over filled holes that open down into a recess (a hole
    through an overhang): the space below their plugs stays open like the rest of the
    recess, instead of being filled down to the floor. Returns how many were added."""
    discs = [d for d in hole_discs(mask, mouths, floor_z) if d is not None]
    for d in discs:
        mask.mask |= d
    return len(discs)


def mouths_into_recess(mesh: trimesh.Trimesh, face_ids, mouths, pitch: float) -> list[bool]:
    """Which hole mouths open down into the recesses with ceiling faces `face_ids`
    (as compute_void decides it, at the same voxel pitch)."""
    if face_ids is None or len(face_ids) == 0 or not mouths:
        return [False] * len(mouths or [])
    mask = rasterize_faces_xy(mesh, np.asarray(face_ids, dtype=np.int64), pitch)
    return [d is not None for d in hole_discs(mask, mouths, float(mesh.bounds[0][2]))]


def stepped_parting(volume: np.ndarray, void: np.ndarray, reach: int,
                    k_floor: int = 0) -> np.ndarray:
    """The rest of the space below an irregular parting line.

    Under a kept recess the parting line steps up to the recess's ceiling. Where the
    recess is open to the side (an overhang), the parting surface carries on at that
    height over the empty space around it: everything below it there is sand of the
    other half. Without this, the outer walls above the overhang are drafted all the way
    down to the floor and leave a lip hanging around the overhang.

    Returns the voxels of empty columns within `reach` cells of the recess that lie
    below the nearest recess column's ceiling (only columns with no part below that).
    `k_floor` is the floor's layer: a column is part of the recess only where it's open
    above the floor (below it the void runs on under everything)."""
    cols = void[:, :, k_floor:].any(axis=2)
    ext = np.zeros_like(void)
    if not cols.any() or reach <= 0:
        return ext
    nz = volume.shape[2]
    solid_any = volume.any(axis=2)
    first = np.where(solid_any, np.argmax(volume, axis=2), nz)    # lowest solid layer
    ceil = np.where(cols, first, 0)                                # recess ceilings
    dist, (ni, nj) = ndimage.distance_transform_edt(~cols, return_indices=True)
    P = ceil[ni, nj]
    cand = (~cols) & (dist <= reach) & (first >= P) & (P > k_floor)
    if not cand.any():
        return ext
    # only open space the recess actually opens onto: never across the part's walls
    # (an enclosed pocket's outside isn't part of it)
    lab, _ = ndimage.label(cand | cols)
    linked = np.unique(lab[cols])
    cand &= np.isin(lab, linked[linked > 0])
    if not cand.any():
        return ext
    k = np.arange(nz)[None, None, :]
    ext = cand[:, :, None] & (k < P[:, :, None])
    return ext


def compute_void(mesh: trimesh.Trimesh, face_ids: np.ndarray, pitch: float,
                 main_angle_deg: float, recess_angle_deg: float, min_wall: float = 1.0,
                 log=print, plugs=None, mouths=None) -> tuple[VoidGrid | None, float]:
    """Voxelise just the region around the selected recesses and build the
    reverse-drafted void. `plugs` (hole fills, mesh coordinates) count as solid, and a
    filled hole opening down into a recess (`mouths`) is kept open below like the
    recess. Returns (void grid in mesh coordinates, min wall in mm)."""
    from .tiling import clip_to_box
    from .voxel_draft import apply_draft, fill_undercuts, voxelize

    floor_z = float(mesh.bounds[0][2])
    mask = rasterize_faces_xy(mesh, face_ids, pitch)
    if not mask.mask.any():
        return None, np.inf
    n_holes = add_hole_discs(mask, mouths, floor_z)
    if n_holes:
        log(f"  {n_holes} filled hole(s) open into a recess: kept open below the fill")
    height = float(mesh.extents[2])
    growth = height * np.tan(np.radians(recess_angle_deg))
    outer = height * np.tan(np.radians(main_angle_deg))
    reach = int(np.ceil(outer / pitch)) + 3          # how far a draft skirt can stick out
    cells = np.argwhere(mask.mask)
    lo = mask.origin + cells.min(axis=0) * pitch - growth - (reach + 2) * pitch
    hi = mask.origin + cells.max(axis=0) * pitch + growth + (reach + 2) * pitch
    # Real geometry around the region: the outer `outer` mm of it are drafted without
    # their neighbours (unreliable), the rest is used to measure wall thickness.
    margin = outer + max(2 * min_wall, 2.0) + 4 * pitch
    box_lo, box_hi = lo - margin, hi + margin
    region = clip_to_box(mesh, box_lo[0], box_hi[0], box_lo[1], box_hi[1])
    if region is None:
        return None, np.inf
    # Lift so the region's floor matches the full mesh floor (as tiles do).
    z_off = float(mesh.bounds[0][2] - region.bounds[0][2])
    region.vertices[:, 2] += z_off
    pad = reach + 3                                  # room for the stepped parting line
    volume, origin = voxelize(region, pitch, pad=pad, z_offset=z_off, extra_floor_layers=2)
    add_plugs(volume, origin, pitch, z_off, plugs)
    mask2d = mask.sample(origin[:2], volume.shape[:2], pitch)
    void = recess_void(volume, mask2d)
    if not void.any():
        log("WARNING: selected recess faces have no open space below them - nothing to keep")
        return None, np.inf
    k_floor = int(np.ceil((floor_z - origin[2]) / pitch - 1e-6))   # first layer above it
    ext = stepped_parting(volume, void, reach, k_floor)
    void = reverse_draft(void | ext, recess_angle_deg)

    # Wall check against the normally drafted solid, away from the region's cut edges.
    solid = apply_draft(fill_undercuts(volume), main_angle_deg)
    # Cells within `outer` of a side where the box cut through the part are unreliable
    # (their drafting misses the geometry beyond the cut).
    band = outer + 2 * pitch
    xs = origin[0] + np.arange(volume.shape[0]) * pitch
    ys = origin[1] + np.arange(volume.shape[1]) * pitch
    mlo, mhi = mesh.bounds[0][:2], mesh.bounds[1][:2]
    bad_x = np.zeros(len(xs), dtype=bool)
    bad_y = np.zeros(len(ys), dtype=bool)
    if box_lo[0] > mlo[0]:
        bad_x |= xs < box_lo[0] + band
    if box_hi[0] < mhi[0]:
        bad_x |= xs > box_hi[0] - band
    if box_lo[1] > mlo[1]:
        bad_y |= ys < box_lo[1] + band
    if box_hi[1] < mhi[1]:
        bad_y |= ys > box_hi[1] - band
    untrusted = bad_x[:, None] | bad_y[None, :]
    # where the parting line steps up over open space the recess is open to the side
    # on purpose: its edges there aren't walls
    # (widened by however far the reverse draft grows it)
    skip = None
    if ext.any():
        grow = int(np.ceil(growth / pitch)) + 2
        skip = ndimage.binary_dilation(ext.any(axis=2), iterations=grow)
    wall = min_wall_thickness(solid, void, pitch, untrusted=untrusted, skip=skip,
                              z_from=k_floor)

    origin = origin.copy()
    origin[2] -= z_off
    return VoidGrid(void, origin, pitch), wall


# ----------------------------------------------------------------------------------
# Selection helpers (used by the UI)
# ----------------------------------------------------------------------------------
def downward_components(mesh: trimesh.Trimesh, rotation: np.ndarray,
                        flood_angle_deg: float, z_floor: float | None = None,
                        floor_tol: float = 1e-3) -> np.ndarray:
    """Label connected regions of downward-facing faces (in the oriented frame).

    Returns int labels per face; -1 = not downward (or lying on the floor).
    """
    n = mesh.face_normals @ np.asarray(rotation)[:3, :3].T
    down = n[:, 2] < -np.cos(np.radians(flood_angle_deg))
    if z_floor is not None:
        zc = (mesh.triangles_center @ np.asarray(rotation)[:3, :3].T)[:, 2]
        if rotation.shape == (4, 4):
            zc = zc + rotation[2, 3]
        down &= zc > z_floor + floor_tol
    labels = np.full(len(mesh.faces), -1, dtype=np.int64)
    idx = np.flatnonzero(down)
    if len(idx) == 0:
        return labels
    adj = mesh.face_adjacency
    keep = down[adj[:, 0]] & down[adj[:, 1]]
    a, b = adj[keep, 0], adj[keep, 1]
    remap = np.full(len(mesh.faces), -1)
    remap[idx] = np.arange(len(idx))
    g = coo_matrix((np.ones(len(a)), (remap[a], remap[b])), shape=(len(idx), len(idx)))
    _, lab = connected_components(g, directed=False)
    labels[idx] = lab
    return labels


def detect_recesses(mesh: trimesh.Trimesh, transform: np.ndarray, flood_angle_deg: float,
                    min_faces: int = 1) -> list[np.ndarray]:
    """Candidate recesses: downward regions above the floor whose ceiling sees the
    floor straight down, and that are enclosed by the part on all sides."""
    m = mesh.copy()
    m.apply_transform(transform)
    z_floor = float(m.bounds[0][2])
    labels = downward_components(m, np.eye(4), flood_angle_deg, z_floor,
                                 floor_tol=max(1e-3, 1e-4 * float(m.scale)))
    out = []
    eps = 1e-3 * float(m.scale)
    for lab in np.unique(labels[labels >= 0]):
        faces = np.flatnonzero(labels == lab)
        if len(faces) < min_faces:
            continue
        # sample a few face centres (largest faces first)
        order = faces[np.argsort(-m.area_faces[faces])][:8]
        starts = m.triangles_center[order] - np.array([0, 0, eps])
        # open to the floor: nothing between the ceiling and z_floor
        down = np.tile([0.0, 0.0, -1.0], (len(starts), 1))
        hit_down = m.ray.intersects_any(starts, down)
        if hit_down.mean() > 0.25:
            continue
        # enclosed: horizontal rays just below the ceiling hit the part in all directions
        enclosed = True
        for ang in np.linspace(0, 2 * np.pi, 8, endpoint=False):
            d = np.tile([np.cos(ang), np.sin(ang), 0.0], (len(starts), 1))
            if m.ray.intersects_any(starts, d).mean() < 0.75:
                enclosed = False
                break
        if enclosed:
            out.append(faces)
    return out
