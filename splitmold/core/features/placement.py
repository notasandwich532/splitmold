"""Place features on the parting face and check them."""
from __future__ import annotations

import numpy as np
import trimesh
from scipy import ndimage

from ..grids import Grid2D


def section_footprint(mesh: trimesh.Trimesh, pitch: float | None = None) -> Grid2D | None:
    """Raster of the oriented mesh's cross-section at z = 0 (the parting face)."""
    from skimage.draw import polygon

    sec = mesh.section(plane_origin=[0, 0, 0], plane_normal=[0, 0, 1])
    if sec is None:
        return None
    planar, T = sec.to_2D()
    lo, hi = mesh.bounds[0][:2], mesh.bounds[1][:2]
    if pitch is None:
        pitch = max(float(np.max(hi - lo)) / 400, 0.05)
    g = Grid2D.empty(lo - 2 * pitch, hi + 2 * pitch, pitch)
    filled = np.zeros_like(g.data)
    # Even-odd fill: XOR every closed ring, so holes come out right without shapely.
    for ring in planar.discrete:
        pts = trimesh.transform_points(np.column_stack([ring, np.zeros(len(ring))]), T)[:, :2]
        r = (pts[:, 0] - g.origin[0]) / pitch
        c = (pts[:, 1] - g.origin[1]) / pitch
        rr, cc = polygon(r, c, shape=g.data.shape)
        layer = np.zeros_like(filled)
        layer[rr, cc] = True
        filled ^= layer
    g.data = filled
    return g


def shadow_footprint(mesh: trimesh.Trimesh, pitch: float | None = None,
                     exclude_faces=None) -> Grid2D:
    """Raster of the mesh's shadow on the XY plane: the base of a one-piece pattern
    (undercuts are filled, so every column the part covers is solid down to the floor).
    `exclude_faces` (recess ceilings) are cut back out: their columns are open below."""
    from PIL import Image, ImageDraw

    lo, hi = mesh.bounds[0][:2], mesh.bounds[1][:2]
    if pitch is None:
        pitch = max(float(np.max(hi - lo)) / 400, 0.05)
    g = Grid2D.empty(lo - 2 * pitch, hi + 2 * pitch, pitch)

    def raster(tris: np.ndarray) -> np.ndarray:
        img = Image.new("1", g.data.shape, 0)          # (width, height) = (nx, ny)
        draw = ImageDraw.Draw(img)
        for t in ((tris[:, :, :2] - g.origin) / pitch).tolist():
            draw.polygon([tuple(p) for p in t], fill=1, outline=1)
        return np.array(img, dtype=bool).T             # back to [x, y]

    g.data = raster(mesh.triangles)
    if exclude_faces is not None and len(exclude_faces):
        cut = raster(mesh.triangles[np.asarray(exclude_faces, dtype=np.int64)])
        g.data &= ~ndimage.binary_dilation(cut, iterations=1)
    return g


def screw_footprint(mesh: trimesh.Trimesh, split: bool, recess_faces=None
                    ) -> tuple[Grid2D | None, float]:
    """The face screw holes go in, and its height: the parting face (z = 0) of a split
    pattern, the base (the part's lowest z) of a one-piece one, less any recesses."""
    if split:
        return section_footprint(mesh), 0.0
    return shadow_footprint(mesh, exclude_faces=recess_faces), float(mesh.bounds[0][2])


def clearance_map(footprint: Grid2D) -> np.ndarray:
    """Distance (mm) from each inside cell to the footprint outline."""
    return ndimage.distance_transform_edt(footprint.data) * footprint.pitch


def auto_place(footprint: Grid2D, count: int, min_clearance: float) -> list[tuple[float, float]]:
    """Farthest-point sampling over cells with enough clearance from the outline.

    The first pin goes to the allowed cell farthest from the footprint's centroid, so
    two pins end up near opposite ends of the part (best alignment).
    """
    dist = clearance_map(footprint)
    ok = dist >= min_clearance
    if not ok.any():
        return []
    xs, ys = footprint.cell_centres()
    ii, jj = np.nonzero(ok)
    pts = np.column_stack([xs[ii], ys[jj]])
    inside = np.argwhere(footprint.data)
    centroid = np.array([xs[inside[:, 0]].mean(), ys[inside[:, 1]].mean()])
    chosen = [int(np.argmax(np.linalg.norm(pts - centroid, axis=1)))]
    d = np.linalg.norm(pts - pts[chosen[0]], axis=1)
    while len(chosen) < count:
        nxt = int(np.argmax(d))
        if d[nxt] <= 0:
            break
        chosen.append(nxt)
        d = np.minimum(d, np.linalg.norm(pts - pts[nxt], axis=1))
    return [tuple(map(float, pts[c])) for c in chosen]


HALVES = ("top", "bottom")


def column_heights(mesh: trimesh.Trimesh, xy, half: str = "top", z0: float = 0.0
                   ) -> np.ndarray:
    """How far the part reaches from the plane z = z0 in each column (x, y): up to its
    top surface ("top"), or down to its bottom surface ("bottom"). Undercuts are filled
    in a pattern, so that is the material a hole there has. 0 where the column misses."""
    xy = np.asarray(xy, dtype=float).reshape(-1, 2)
    if half == "top":
        z_start, d = float(mesh.bounds[1][2]) + 1.0, -1.0
    else:
        z_start, d = float(mesh.bounds[0][2]) - 1.0, 1.0
    o = np.column_stack([xy, np.full(len(xy), z_start)])
    dirs = np.tile([0.0, 0.0, d], (len(xy), 1))
    h = np.zeros(len(xy))
    if not len(xy):
        return h
    loc, idx, _ = mesh.ray.intersects_location(o, dirs, multiple_hits=False)
    if len(idx):
        h[idx] = np.maximum((loc[:, 2] - z0) * -d, 0.0)
    return h


def half_thickness(mesh: trimesh.Trimesh, points, radius: float,
                   draft_angle_deg: float = 0.0, pitch: float = 0.25,
                   z0: float = 0.0, halves=HALVES) -> list[dict[str, float]]:
    """For each pin (x, y) on the parting plane z = z0 of the oriented mesh, the
    thinnest the top and bottom pattern halves get over a disc of `radius` around it.
    For a one-piece pattern, z0 is its base and only "top" applies.

    This estimates the pattern without running the pipeline. A column is solid from the
    plane up to the part's surface (undercuts are filled), so the surface height h(q)
    comes from one ray per column. Draft then spreads every column outward as it goes
    down, by 1/tan(angle) mm of drop per mm sideways, so the pattern's surface is
        H(p) = max over q of ( h(q) - |p - q| / tan(angle) ).
    With angle 0 it is just the input's own thickness. Voxel and smoothing error is a
    fraction of a voxel either way."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    if not len(pts):
        return []
    tan = np.tan(np.radians(draft_angle_deg))
    span = max(float(mesh.bounds[1][2]) - z0, z0 - float(mesh.bounds[0][2]), 0.0) + 1.0
    reach = span * tan                              # how far sideways draft can add material
    n = int(np.ceil((radius + reach) / pitch)) + 1  # same lattice for any angle
    g = np.arange(-n, n + 1) * pitch
    gx, gy = np.meshgrid(g, g, indexing="ij")
    offs = np.column_stack([gx.ravel(), gy.ravel()])
    in_disc = np.hypot(offs[:, 0], offs[:, 1]) <= radius
    dist = np.linalg.norm(offs[in_disc][:, None, :] - offs[None, :, :], axis=2)
    drop = dist / tan if tan > 1e-9 else np.where(dist > 0, np.inf, 0.0)
    out = {half: [] for half in halves}
    for p in pts:
        for half in halves:
            h = column_heights(mesh, p + offs, half, z0)   # a miss means no material at all
            H = (h[None, :] - drop).max(axis=1)    # drafted surface over the disc
            out[half].append(float(max(H.min(), 0.0)))
    return [{half: out[half][k] for half in halves} for k in range(len(pts))]


def break_through(mesh: trimesh.Trimesh, points, feature, draft_angle_deg: float = 0.0,
                  min_skin: float = 0.5, z0: float = 0.0, halves=HALVES
                  ) -> list[tuple[int, str, float]]:
    """Pins whose feature would break through (or leave less than `min_skin` mm of
    material over it). Returns (pin index, half, thickness) for each problem."""
    bad = []
    r = float(getattr(feature, "radius", feature.footprint_radius))   # the bore, not the chamfer
    for k, th in enumerate(half_thickness(mesh, points, r, draft_angle_deg, z0=z0,
                                          halves=halves)):
        for half in halves:
            if th[half] < feature.depth + min_skin:
                bad.append((k, half, th[half]))
    return bad


def auto_place_screws(mesh: trimesh.Trimesh, footprint: Grid2D, count: int,
                      min_clearance: float, radius: float, depth: float,
                      halves=("top",), z0: float = 0.0, keep_out=(), target=None,
                      min_skin: float = 0.5) -> tuple[list[tuple[float, float]], float]:
    """Places for screw holes to lift the pattern out by: clear of the outline by
    `min_clearance`, of each (x, y, r) in `keep_out` (locating pins) by r, and where
    every half in `halves` is thick enough for the hole. One screw goes as near
    `target` (the centre of mass) as it can, so the pattern lifts level; more are
    spread as far apart as possible.

    Returns (points, thickest): the most material any allowed spot has over a hole
    (the thinner half's). If that is less than depth + min_skin, nowhere is thick
    enough, and the points go in the thickest spots instead."""
    dist = clearance_map(footprint)
    xs, ys = footprint.cell_centres()
    ok = dist >= min_clearance
    for kx, ky, kr in keep_out:
        ok &= np.hypot(xs[:, None] - kx, ys[None, :] - ky) >= kr
    if not ok.any():
        return [], 0.0
    # material over each column, on a coarser lattice (one ray per column), then the
    # thinnest over the hole's disc
    step = max(1, int(np.ceil(max(ok.shape) / 150)))
    sub = footprint.data[::step, ::step]
    sx, sy = xs[::step], ys[::step]
    ii, jj = np.nonzero(sub)
    thick = np.full(sub.shape, np.inf)
    for half in halves:
        h = np.zeros(sub.shape)
        h[ii, jj] = column_heights(mesh, np.column_stack([sx[ii], sy[jj]]), half, z0)
        thick = np.minimum(thick, h)
    rc = int(np.ceil(radius / (footprint.pitch * step)))
    yy, xx = np.mgrid[-rc:rc + 1, -rc:rc + 1]
    thick = ndimage.minimum_filter(thick, footprint=(xx * xx + yy * yy) <= rc * rc,
                                   mode="constant", cval=0.0)
    cand = ok[::step, ::step]
    if not cand.any():          # the coarse lattice missed every allowed cell
        ii, jj = np.nonzero(ok)
        k = int(np.argmin(np.hypot(xs[ii] - xs[ii].mean(), ys[jj] - ys[jj].mean())))
        return [(float(xs[ii[k]]), float(ys[jj[k]]))], 0.0
    thickest = float(thick[cand].max())
    need = depth + min_skin
    # nowhere thick enough: the thickest spots (within half a mm of the best)
    cand &= thick >= (need if thickest >= need else thickest - 0.5)
    ii, jj = np.nonzero(cand)
    pts = np.column_stack([sx[ii], sy[jj]])
    if target is None:
        inside = np.argwhere(footprint.data)
        target = (xs[inside[:, 0]].mean(), ys[inside[:, 1]].mean())
    to_target = np.linalg.norm(pts - np.asarray(target, dtype=float)[:2], axis=1)
    if count <= 1:
        return [tuple(map(float, pts[int(np.argmin(to_target))]))], thickest
    chosen = [int(np.argmax(to_target))]
    d = np.linalg.norm(pts - pts[chosen[0]], axis=1)
    while len(chosen) < count:
        nxt = int(np.argmax(d))
        if d[nxt] <= 0:
            break
        chosen.append(nxt)
        d = np.minimum(d, np.linalg.norm(pts - pts[nxt], axis=1))
    return [tuple(map(float, pts[c])) for c in chosen], thickest


def clearance_at(footprint: Grid2D, x: float, y: float) -> float:
    dist = clearance_map(footprint)
    i = int(round((x - footprint.origin[0]) / footprint.pitch))
    j = int(round((y - footprint.origin[1]) / footprint.pitch))
    if 0 <= i < dist.shape[0] and 0 <= j < dist.shape[1]:
        return float(dist[i, j])
    return 0.0
