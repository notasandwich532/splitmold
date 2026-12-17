"""Round holes replaced by divots.

A hole much narrower than it is deep can't be cast: the sand core that would form it is
too thin to survive. Such a hole is filled in instead, and each open end that faces the
pull direction gets a divot: a rounded dip (a spherical cap as wide as the hole, by
default a quarter of its diameter deep) that centres a drill in the casting. With "both
sides", an end in the pattern's underside (a one-piece base, a kept recess's ceiling)
gets one too, opening downward (see divot_side).

* select_hole: the faces of a round hole's wall, grown from one clicked face.
* fit_hole: its axis, radius and length.
* hole_ends: in the pipeline's frame, the plug that fills it and its open ends (mouths).
* divot_solid / apply_divots: the dips, cut into the pattern before its rebuild, whose
  smoothing rounds their rims.

The plug is the convex hull of the wall (a cylinder), made a little wider so it seals
against the wall, and long enough to close a blind hole's bottom. The pipeline's
voxelizer only uses each column's top surface (see voxel_draft.column_fill), so the
plug just has to cap the hole's mouth: its end is the hull's face across the rim, which
follows the surrounding surface where it is flat, whatever the hole's angle to it.

The divot opens toward the pull direction (it has to come out of the sand), not along
the hole: below the mouth it is the spherical cap, above it a cone widening at the draft
angle, so on a sloping surface its uphill side is drafted instead of an undercut.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import trimesh

MAX_TILT_DEG = 60.0         # a mouth facing further than this from the pull: no divot


class HoleError(ValueError):
    """The clicked face isn't on the wall of a round hole (the message says why)."""


@dataclass
class Hole:
    faces: np.ndarray       # the wall's face ids
    origin: np.ndarray      # a point on the axis
    axis: np.ndarray        # unit direction (sign arbitrary)
    radius: float
    t0: float               # the wall's extent along the axis, from origin
    t1: float
    roundness: float        # rms distance of the wall from the fitted circle / radius
    coverage: float         # degrees of the circle the wall covers

    @property
    def diameter(self) -> float:
        return 2.0 * self.radius

    @property
    def length(self) -> float:
        return self.t1 - self.t0

    def at(self, t: float) -> np.ndarray:
        return self.origin + self.axis * t


@dataclass
class Mouth:
    """An open end of a hole, in the frame the hole was fitted in."""
    point: np.ndarray       # centre of the opening (on the axis, at the rim)
    out: np.ndarray         # unit direction out of the part, along the axis
    radius: float

    def tilt(self, up=(0.0, 0.0, 1.0)) -> float:
        """Degrees between the opening's direction and `up` (the pull direction)."""
        return math.degrees(math.acos(float(np.clip(np.dot(self.out, up), -1.0, 1.0))))


def basis(n: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(n, a)
    u /= np.linalg.norm(u)
    return u, np.cross(n, u)


# ------------------------------------------------------------------------- fitting
def _axis_of(normals: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """The direction most perpendicular to all the normals (a cylinder's axis)."""
    C = (normals * weights[:, None]).T @ normals
    return np.linalg.eigh(C)[1][:, 0]


def _circle(pts2: np.ndarray) -> tuple[np.ndarray, float]:
    """Least-squares circle through 2D points (algebraic fit): centre, radius."""
    A = np.column_stack([2 * pts2, np.ones(len(pts2))])
    b = (pts2 ** 2).sum(axis=1)
    (cx, cy, k), *_ = np.linalg.lstsq(A, b, rcond=None)
    r2 = k + cx * cx + cy * cy
    return np.array([cx, cy]), float(math.sqrt(max(r2, 0.0)))


def fit_hole(mesh: trimesh.Trimesh, faces) -> Hole:
    """Axis, radius and extent of the hole whose wall is `faces`."""
    faces = np.unique(np.asarray(faces, dtype=np.int64))
    faces = faces[faces < len(mesh.faces)]
    if len(faces) < 6:
        raise HoleError("too few faces for a hole")
    axis = _axis_of(mesh.face_normals[faces], mesh.area_faces[faces])
    u, v = basis(axis)
    verts = mesh.vertices[np.unique(mesh.faces[faces])]
    c2, r = _circle(np.column_stack([verts @ u, verts @ v]))
    origin = c2[0] * u + c2[1] * v
    t = verts @ axis
    rad = np.hypot(verts @ u - c2[0], verts @ v - c2[1])
    roundness = float(np.sqrt(np.mean((rad - r) ** 2)) / max(r, 1e-12))
    cent = mesh.triangles_center[faces]
    ang = np.degrees(np.arctan2(cent @ v - c2[1], cent @ u - c2[0]))
    coverage = 10.0 * len(np.unique(np.floor((ang + 180.0) / 10.0)))
    return Hole(faces, origin, axis, r, float(t.min()), float(t.max()), roundness,
                min(coverage, 360.0))


def _neighbours(mesh: trimesh.Trimesh):
    """CSR face adjacency (indptr, indices), cached on the mesh."""
    cache = getattr(mesh, "_splitmold_adj", None)
    if cache is not None and cache[0] == len(mesh.faces):
        return cache[1], cache[2]
    import scipy.sparse as sp
    adj = mesh.face_adjacency
    n = len(mesh.faces)
    g = sp.coo_matrix((np.ones(2 * len(adj), np.int8),
                       (np.concatenate([adj[:, 0], adj[:, 1]]),
                        np.concatenate([adj[:, 1], adj[:, 0]]))), shape=(n, n)).tocsr()
    mesh._splitmold_adj = (n, g.indptr, g.indices)
    return g.indptr, g.indices


def _grow(indptr, indices, seeds, ok, step_ok=None, limit: int = 200_000) -> np.ndarray:
    """Faces connected to `seeds`, stepping only onto faces where ok(ids) holds and, if
    given, only across edges where step_ok(from_ids, to_ids) holds."""
    seen = np.zeros(len(indptr) - 1, dtype=bool)
    front = np.unique(np.asarray(seeds, dtype=np.int64))
    seen[front] = True
    total = len(front)
    while len(front) and total < limit:
        counts = indptr[front + 1] - indptr[front]
        src = np.repeat(front, counts)
        dst = np.concatenate([indices[indptr[f]:indptr[f + 1]] for f in front])
        keep = ~seen[dst]
        src, dst = src[keep], dst[keep]
        if not len(dst):
            break
        keep = ok(dst)
        if step_ok is not None:
            keep &= step_ok(src, dst)
        front = np.unique(dst[keep])
        seen[front] = True
        total += len(front)
    return np.flatnonzero(seen)


def select_hole(mesh: trimesh.Trimesh, face: int) -> np.ndarray:
    """The wall of the round hole that `face` is on. Raises HoleError if it isn't one."""
    N, C = mesh.face_normals, mesh.triangles_center
    indptr, indices = _neighbours(mesh)
    f0 = int(face)
    p0 = C[f0]
    edge = float(np.median(mesh.edges_unique_length)) if len(mesh.edges_unique) else 1.0

    n0 = N[f0]
    nothing = "no round hole found there - click the inside wall of a hole"

    # 1. a patch around the click, grown until it curves enough to give an axis: over
    # smooth edges only (a hole's rim is usually a sharp one), and only faces turned less
    # than ~72 deg from the clicked one - on a cylinder, a broad arc of its wall.
    smooth = math.cos(math.radians(40.0))
    hole = None
    R = 4.0 * min(edge, float(mesh.extents.max()) / 50.0)
    for _ in range(20):
        patch = _grow(indptr, indices, [f0],
                      lambda ids: (np.linalg.norm(C[ids] - p0, axis=1) <= R)
                      & (N[ids] @ n0 > 0.3),
                      lambda a, b: (N[a] * N[b]).sum(axis=1) > smooth)
        if len(patch) >= 8:
            n = N[patch]
            spread = np.linalg.eigh(n.T @ n)[0]       # ascending
            if spread[1] > 0.05 * spread[2]:          # the normals turn about an axis
                try:
                    h = fit_hole(mesh, patch)
                except HoleError:
                    h = None
                if h is not None and h.radius > 0 and R >= 1.3 * h.radius:
                    hole = h
                    break
        R *= 1.6
    if hole is None:
        raise HoleError(nothing)

    # 2. grow along the cylinder (faces facing its axis, at about its radius), refit
    wall = hole.faces
    for _ in range(4):
        axis, origin, r = hole.axis, hole.origin, hole.radius

        def facing(ids):
            d = C[ids] - origin
            radial = d - np.outer(d @ axis, axis)
            dist = np.linalg.norm(radial, axis=1)
            inward = -(N[ids] * radial).sum(axis=1) / np.maximum(dist, 1e-12)
            return dist, inward

        dist, inward = facing(np.array([f0]))
        if inward[0] < -0.5:
            raise HoleError("that's a round peg or boss, not a hole")
        if inward[0] < 0.5 or abs(dist[0] - r) > 0.3 * r:
            raise HoleError(nothing)

        def on_wall(ids):
            dist, inward = facing(ids)
            return (np.abs(N[ids] @ axis) < 0.4) & (np.abs(dist - r) < 0.3 * r) & (inward > 0.5)
        grown = _grow(indptr, indices, [f0], on_wall)
        hole = fit_hole(mesh, grown)
        if len(grown) == len(wall) and np.array_equal(grown, wall):
            break
        wall = grown

    if hole.coverage < 300:
        raise HoleError(f"that's a round groove or part of a hole ({hole.coverage:.0f} deg "
                        f"around), not a whole hole")
    if hole.roundness > 0.08:
        raise HoleError(f"that hole isn't round enough ({hole.roundness * 100:.0f}% off a "
                        f"circle)")
    return hole.faces


# -------------------------------------------------------------------- plug, mouths
def _line_in_hull(eq: np.ndarray, p: np.ndarray, d: np.ndarray) -> tuple[float, float]:
    """Where the line p + s d is inside the convex hull with face equations eq
    (n . x + c <= 0 inside): (s_min, s_max)."""
    nd = eq[:, :3] @ d
    val = -(eq[:, :3] @ p + eq[:, 3])
    hi = val[nd > 1e-12] / nd[nd > 1e-12]
    lo = val[nd < -1e-12] / nd[nd < -1e-12]
    return (float(lo.max()) if len(lo) else -np.inf), (float(hi.min()) if len(hi) else np.inf)


def hole_ends(mesh: trimesh.Trimesh, faces, seal: float = 0.0
              ) -> tuple[Hole, trimesh.Trimesh, list[Mouth]]:
    """For the hole whose wall is `faces` in `mesh` (any frame): the fitted hole, the
    plug that fills it (`seal` mm wider than the hole all round), and its open ends."""
    from scipy.spatial import ConvexHull

    hole = fit_hole(mesh, faces)
    a, o, r = hole.axis, hole.origin, hole.radius
    verts = mesh.vertices[np.unique(mesh.faces[hole.faces])]
    eq = ConvexHull(verts).equations
    s0, s1 = _line_in_hull(eq, o, a)            # the ends' centres, on the axis

    # nearby faces only: a ray test against the whole mesh would build its index first
    near_r, reach = 2.5 * r, 2.0 * r
    d = mesh.triangles_center - o
    t = d @ a
    rad = np.linalg.norm(d - np.outer(t, a), axis=1)
    sel = np.flatnonzero((rad <= near_r) & (t >= s0 - reach) & (t <= s1 + reach))
    sub = mesh.submesh([sel], append=True) if len(sel) else None

    u, v = basis(a)
    ring = np.array([math.cos(k * math.pi / 12) * u + math.sin(k * math.pi / 12) * v
                     for k in range(24)])
    tv = (verts - o) @ a
    radial = verts - o - np.outer(tv, a)
    radial /= np.maximum(np.linalg.norm(radial, axis=1, keepdims=True), 1e-12)
    pts = [verts + radial * seal]
    mouths = []
    for s_end, sign in ((s1, 1.0), (s0, -1.0)):
        start = o + a * (s_end - sign * 0.05 * r)
        hit = None
        if sub is not None and len(sub.faces):
            locs, _, _ = sub.ray.intersects_location([start], [a * sign])
            if len(locs):
                dist = np.linalg.norm(locs - start, axis=1)
                dist = dist[dist > 1e-9]
                if len(dist) and dist.min() <= r:
                    hit = float(dist.min())
        if hit is None:                         # open: the plug stops at the rim
            mouths.append(Mouth(o + a * s_end, a * sign, r))
        else:                                   # blind: reach past the bottom
            deep = s_end + sign * (hit + 0.25 * r)
            pts.append(o + a * deep + ring * (r + seal))
    plug = trimesh.convex.convex_hull(np.vstack(pts))
    return hole, plug, mouths


# -------------------------------------------------------------------------- divots
def divot_profile(radius: float, depth: float, draft_deg: float,
                  segments: int = 48) -> np.ndarray:
    """The divot's outline as (distance from its axis, height above the mouth) points,
    bottom centre first, for revolving.

    Below the mouth: a spherical cap `depth` deep, 2 x `radius` wide. Above: a cone
    starting no wider than the hole and widening at the draft angle, so on a sloping
    surface the divot still pulls out of the sand, without cutting into anything around
    the hole (a countersink, a wall). The rim is left sharp: the divots go in before the
    rebuild, whose smoothing rounds it off. The corner between cap and cone sits a little
    below the mouth, never exactly in a flat surface through it: a seam lying in the
    surface leaves slivers that break the mesh."""
    r = float(radius)
    h = float(min(max(depth, 1e-3), r))
    R = (r * r + h * h) / (2 * h)                       # the cap's sphere
    zc = R - h                                          # its centre, above the mouth
    tan = math.tan(math.radians(max(draft_deg, 0.0)))
    height = 4.0 * r + 2.0
    e = min(0.03 * r, 0.5 * h)
    z_arc = np.linspace(-h, -e, max(segments // 3, 8))
    x_arc = np.sqrt(np.maximum(R * R - (z_arc - zc) ** 2, 0.0))
    x_arc[0] = 0.0
    top = (float(x_arc[-1]) + (height + e) * tan, height)
    return np.array(list(zip(x_arc, z_arc)) + [top, (0.0, height)])


def divot_solid(point, radius: float, depth: float, draft_deg: float, segments: int = 48,
                down: bool = False):
    """The dip cut into a pattern (pull direction +Z) at `point`, as a manifold3d solid
    (see divot_profile). `down`: one in the pattern's underside (its flat base, or a
    kept recess's ceiling), opening downward, into the other mold half's sand."""
    import manifold3d as m3d
    profile = divot_profile(radius, depth, draft_deg, segments)
    solid = m3d.Manifold.revolve(m3d.CrossSection([np.array(profile, dtype=float)]),
                                 segments)
    if down:
        solid = solid.mirror((0.0, 0.0, 1.0))
    p = np.asarray(point, dtype=float)
    return solid.translate((float(p[0]), float(p[1]), float(p[2])))


def divot_side(q: Mouth, split: bool, floor_z: float, both_sides: bool = False,
               cut_floor: bool = True, into_recess: bool = False, tol: float = 0.1
               ) -> tuple[str, str | None, str]:
    """Whether an open end gets a divot: (half, kind, why not).

    half is "top" / "bottom" for a split pattern, "" for a one-piece one. kind is "up"
    for an end facing the pull direction, "under" for one facing away from it that is
    in the pattern's underside, where the other mold half's sand meets it (only with
    `both_sides`): the flat base of a one-piece pattern, or the ceiling of a kept
    recess (`into_recess`). None for no divot, with the reason."""
    half = ("top" if q.point[2] >= 0 else "bottom") if split else ""
    up = (0.0, 0.0, -1.0) if half == "bottom" else (0.0, 0.0, 1.0)
    tilt = q.tilt(up)
    if tilt <= MAX_TILT_DEG:
        return half, "up", ""
    if 180.0 - tilt > MAX_TILT_DEG:
        return half, None, f"faces {tilt:.0f} deg from the pull direction - filled, no divot"
    if split:
        return half, None, (f"faces back into the {half} half (an undercut there) - "
                            f"filled, no divot")
    if abs(q.point[2] - floor_z) <= tol:
        if not cut_floor:
            return half, None, ("is in the base, which is buried in the plinth (Cut at "
                                "floor is off) - filled, no divot")
        where = "base"
    elif into_recess:
        where = "recess ceiling"
    else:
        return half, None, ("faces down into space the pattern fills in (not the base or a "
                            "kept recess) - filled, no divot")
    if not both_sides:
        return half, None, (f"is in the {where}, facing away from the pull direction - "
                            f"filled, no divot (Both sides puts one there)")
    return half, "under", ""


def apply_divots(mesh: trimesh.Trimesh, mouths: list[Mouth], depth_frac: float,
                 draft_deg: float, label: str = "", log=print) -> trimesh.Trimesh | None:
    """Cut a divot at each mouth (already in the pattern's frame, pull +Z); one facing
    down opens downward. None if the mesh isn't a valid solid to cut."""
    from .split import _from_manifold, _to_manifold
    if not mouths:
        return mesh
    if not mesh.is_watertight:
        trimesh.repair.fill_holes(mesh)
        mesh.fix_normals()
    man = _to_manifold(mesh)
    if man.status().name != "NoError":
        log(f"  {label or 'the pattern'} is not a valid solid ({man.status().name}) - "
            f"can't cut divots into it")
        return None
    for m in mouths:
        man = man - divot_solid(m.point, m.radius, depth_frac * 2 * m.radius, draft_deg,
                                down=bool(m.out[2] < 0))
    out = _from_manifold(man)
    log(f"  {label + ': ' if label else ''}{len(mouths)} divot(s) cut")
    return out


def facing_up(mouths: list[Mouth], up=(0.0, 0.0, 1.0)) -> list[Mouth]:
    """The mouths a divot can go in: facing within MAX_TILT_DEG of `up`."""
    return [m for m in mouths if m.tilt(up) <= MAX_TILT_DEG]
