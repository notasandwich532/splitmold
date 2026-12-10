"""Split patterns: cut at the parting plane (z = 0 after orientation), draft each half
away from it, and match the two parting outlines.

Frames: the *top* half keeps the oriented frame. The *bottom* half is turned over by a
180 deg rotation about X (x, y, z) -> (x, -y, -z), so its parting face is its base at
z = 0 and it is pulled along +Z like any single pattern. A point (x, y) on the parting
face of the top half is (x, -y) on the bottom half.
"""
from __future__ import annotations

import numpy as np
import trimesh
from scipy import ndimage

from .grids import Grid2D
from .orient import flip_x


def _to_manifold(m: trimesh.Trimesh):
    import manifold3d as m3d
    mesh = m3d.Mesh(vert_properties=np.ascontiguousarray(m.vertices, dtype=np.float32),
                    tri_verts=np.ascontiguousarray(m.faces, dtype=np.uint32))
    return m3d.Manifold(mesh)


def _from_manifold(man) -> trimesh.Trimesh:
    mm = man.to_mesh()
    return trimesh.Trimesh(vertices=np.asarray(mm.vert_properties)[:, :3],
                           faces=np.asarray(mm.tri_verts), process=True)


def split_at_z0(mesh: trimesh.Trimesh, log=print) -> tuple[trimesh.Trimesh, trimesh.Trimesh]:
    """Cut an oriented mesh at z = 0. Returns (top, bottom_turned_over), both capped."""
    top = bottom = None
    try:
        man = _to_manifold(mesh)
        if man.status().name != "NoError":
            raise ValueError(str(man.status()))
        above, below = man.split_by_plane((0.0, 0.0, 1.0), 0.0)
        top, bottom = _from_manifold(above), _from_manifold(below)
    except Exception as e:
        log(f"  manifold split unavailable ({e}); using capped plane slices")
        top = mesh.slice_plane([0, 0, 0], [0, 0, 1], cap=True)
        bottom = mesh.slice_plane([0, 0, 0], [0, 0, -1], cap=True)
    if top is None or len(top.faces) == 0 or bottom is None or len(bottom.faces) == 0:
        raise ValueError("the parting plane does not cut through the mesh")
    bottom = bottom.copy()
    bottom.apply_transform(flip_x())
    return top, bottom


def rim_ridge(f_top: Grid2D, f_bottom: Grid2D, draft_angle_deg: float,
              max_height: float = 1.0, max_width: float = 3.0) -> tuple[Grid2D, Grid2D, dict]:
    """Height maps that close the narrow ledges between the two halves' parting outlines.

    `f_bottom` is in the bottom half's own frame; both footprints must lie on the global
    voxel lattice (origins at whole multiples of the pitch), as the tiles' do. Where one
    half's footprint falls short of the other's in a strip at most `max_width` wide (the
    halves are drafted from different heights, so their bases differ by a sliver), that
    half gets a low drafted flange:
        height = min(distance to the outline / tan(draft), max_height)
    The outer edge rises at the draft angle and the top is flat at `max_height`; its
    cross-sections only shrink going up, so the draft holds. The flange also covers the
    half's own footprint next to it (adding nothing there), so no narrow groove is left
    between it and the half's own sloping wall. Cells without flange are -1.

    Wider differences (one half has a leg or an overhang's shadow the other lacks) are
    left as a ledge: the other mold half's sand simply sits on that flat part of the
    parting face, which molds fine, while a flange there would be a wide flat plate
    added to the casting.

    The strip width at a cell is (distance to its own half's footprint) + (distance to
    the outline of the union): small only inside a sliver.
    """
    pitch = f_top.pitch
    fb = f_bottom.mirror_y()
    lo = np.minimum(f_top.origin, fb.origin) - 2 * pitch
    hi = np.maximum(f_top.origin + (np.array(f_top.data.shape) - 1) * pitch,
                    fb.origin + (np.array(fb.data.shape) - 1) * pitch) + 2 * pitch
    lo = np.round(lo / pitch) * pitch       # stay on the tiles' lattice
    F = Grid2D.empty(lo, hi, pitch)
    top_g = Grid2D.empty(lo, hi, pitch)
    bot_g = Grid2D.empty(lo, hi, pitch)
    top_g.paste_or(f_top)
    bot_g.paste_or(fb)
    F.data = top_g.data | bot_g.data
    tan = np.tan(np.radians(draft_angle_deg))
    d_out = ndimage.distance_transform_edt(F.data) * pitch

    cap = max(float(max_height), pitch)
    height = np.minimum(d_out / max(tan, 1e-6), cap).astype(np.float32)
    # the flange's own reach inward from the outline (where it would meet the half's wall)
    reach = cap * max(tan, 1e-6) + 2 * pitch

    def ridge(own: np.ndarray) -> tuple[np.ndarray, float]:
        h = np.full(F.data.shape, -1.0, dtype=np.float32)
        missing = F.data & ~own
        if not missing.any():
            return h, 0.0
        d_own = ndimage.distance_transform_edt(~own) * pitch
        width = d_own + d_out                       # gap width through each missing cell
        strip = missing & (width <= max_width + pitch)
        # Where a wide ledge tapers into the outline, its narrow tip passes the width
        # test too, and a flange there is a spike sticking out into the ledge. The ledge
        # is left open anyway, so drop the flange within reach of it (measured inside
        # the gap, so slivers elsewhere along the outline keep theirs).
        wide = missing & ~strip
        if wide.any():
            steps = int(np.ceil(2.0 * max_width / pitch))
            near_wide = ndimage.binary_dilation(wide, iterations=steps, mask=missing)
            strip &= ~near_wide
        if not strip.any():
            return h, 0.0
        # the height also fades out as the gap widens (full height up to half the max
        # width, nothing at the max width), so no sliver ends in a cliff
        fade = np.clip((max_width + pitch - width) / max(0.5 * max_width, pitch), 0.0, 1.0)
        hs = np.where(missing, height * fade, height).astype(np.float32)
        # the flange: the sliver plus the band of the half's own footprint beside it
        near = ndimage.distance_transform_edt(~strip) * pitch <= reach + max_width
        area = near & (own | strip) & (hs >= 0.5 * pitch)
        h[area] = hs[area]
        return h, float((strip & area).sum()) * pitch ** 2

    ht, a_top = ridge(top_g.data)
    hb, a_bot = ridge(bot_g.data)
    h_top = Grid2D(ht, F.origin, pitch)
    h_bot_top_frame = Grid2D(hb, F.origin, pitch)
    stats = {
        "outline_area": float(F.data.sum()) * pitch ** 2,
        "top_added_area": a_top,
        "bottom_added_area": a_bot,
        "top_ledge_area": float((F.data & ~top_g.data).sum()) * pitch ** 2 - a_top,
        "bottom_ledge_area": float((F.data & ~bot_g.data).sum()) * pitch ** 2 - a_bot,
        "F": F,
    }
    return h_top, h_bot_top_frame.mirror_y(), stats


def trim_below_z0(m: trimesh.Trimesh, log=print, z: float = 0.0) -> trimesh.Trimesh:
    """Remove anything below `z` (default 0) so the base/parting face is exactly flat."""
    try:
        man = _to_manifold(m)
        if man.status().name != "NoError":
            raise ValueError(str(man.status()))
        out = _from_manifold(man.trim_by_plane((0.0, 0.0, 1.0), float(z)))
        if len(out.faces):
            return out
    except Exception as e:
        log(f"  WARNING: could not trim the base flat ({e})")
    if not m.is_watertight:
        # manifold can't take an open mesh; a capped plane slice still flattens it
        try:
            return m.slice_plane([0, 0, float(z)], [0, 0, 1], cap=True)
        except Exception as e:
            log(f"  WARNING: capped slice failed too ({e})")
    return m
