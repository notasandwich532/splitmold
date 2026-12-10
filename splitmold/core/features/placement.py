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


def half_thickness(mesh: trimesh.Trimesh, points, radius: float,
                   draft_angle_deg: float = 0.0, pitch: float = 0.25
                   ) -> list[dict[str, float]]:
    """For each pin (x, y) on the parting plane of the oriented mesh, the thinnest the
    top and bottom pattern halves get over a disc of `radius` around it.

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
    zmax = float(mesh.bounds[1][2]) + 1.0
    zmin = float(mesh.bounds[0][2]) - 1.0
    tan = np.tan(np.radians(draft_angle_deg))
    reach = max(zmax, -zmin, 0.0) * tan            # how far sideways draft can add material
    n = int(np.ceil((radius + reach) / pitch)) + 1  # same lattice for any angle
    g = np.arange(-n, n + 1) * pitch
    gx, gy = np.meshgrid(g, g, indexing="ij")
    offs = np.column_stack([gx.ravel(), gy.ravel()])
    in_disc = np.hypot(offs[:, 0], offs[:, 1]) <= radius
    dist = np.linalg.norm(offs[in_disc][:, None, :] - offs[None, :, :], axis=2)
    drop = dist / tan if tan > 1e-9 else np.where(dist > 0, np.inf, 0.0)
    out = {"top": [], "bottom": []}
    for p in pts:
        samples = p + offs
        for half, z0, d in (("top", zmax, -1.0), ("bottom", zmin, 1.0)):
            o = np.column_stack([samples, np.full(len(samples), z0)])
            dirs = np.tile([0.0, 0.0, d], (len(samples), 1))
            loc, idx, _ = mesh.ray.intersects_location(o, dirs, multiple_hits=False)
            h = np.zeros(len(samples))             # a miss means no material at all
            if len(idx):
                h[idx] = np.maximum(loc[:, 2] * -d, 0.0)   # height above / depth below 0
            H = (h[None, :] - drop).max(axis=1)    # drafted surface over the disc
            out[half].append(float(max(H.min(), 0.0)))
    return [{"top": out["top"][k], "bottom": out["bottom"][k]} for k in range(len(pts))]


def break_through(mesh: trimesh.Trimesh, points, feature, draft_angle_deg: float = 0.0,
                  min_skin: float = 0.5) -> list[tuple[int, str, float]]:
    """Pins whose feature would break through (or leave less than `min_skin` mm of
    material over it). Returns (pin index, half, thickness) for each problem."""
    bad = []
    r = float(getattr(feature, "radius", feature.footprint_radius))   # the bore, not the chamfer
    for k, th in enumerate(half_thickness(mesh, points, r, draft_angle_deg)):
        for half in ("top", "bottom"):
            if th[half] < feature.depth + min_skin:
                bad.append((k, half, th[half]))
    return bad


def clearance_at(footprint: Grid2D, x: float, y: float) -> float:
    dist = clearance_map(footprint)
    i = int(round((x - footprint.origin[0]) / footprint.pitch))
    j = int(round((y - footprint.origin[1]) / footprint.pitch))
    if 0 <= i < dist.shape[0] and 0 <= j < dist.shape[1]:
        return float(dist[i, j])
    return 0.0
