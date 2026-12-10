import math

import numpy as np
import pytest
import trimesh

from splitmold.core import orient, split
from splitmold.core.features import make_feature, apply_features
from splitmold.core.features.placement import auto_place, clearance_at, section_footprint
from splitmold.core.grids import Grid2D


# ---------------------------------------------------------------- orientation
@pytest.mark.parametrize("n", [[0, 0, 1], [0, 0, -1], [1, 0, 0], [0.3, -0.5, 0.8]])
def test_plane_transform(n):
    p = np.array([1.0, 2.0, 3.0])
    T = orient.plane_transform(p, n)
    assert np.allclose(T[:3, :3] @ T[:3, :3].T, np.eye(3))          # rigid
    assert np.isclose(np.linalg.det(T[:3, :3]), 1.0)                 # no mirroring
    n = np.asarray(n, float) / np.linalg.norm(n)
    assert np.allclose(T[:3, :3] @ n, [0, 0, 1])
    assert np.allclose((T @ np.append(p, 1))[:3], 0)
    assert np.allclose(np.linalg.inv(T) @ T, np.eye(4))


def test_flip_is_rotation():
    F = orient.flip_x()
    assert np.isclose(np.linalg.det(F[:3, :3]), 1.0)
    assert np.allclose(F @ [1, 2, 3, 1], [1, -2, -3, 1])


# ---------------------------------------------------------------- split
def test_split_halves():
    m = trimesh.creation.icosphere(subdivisions=3, radius=10)
    top, bottom = split.split_at_z0(m)
    for h in (top, bottom):
        assert h.is_watertight
        assert h.bounds[0][2] == pytest.approx(0, abs=1e-6)
        assert h.bounds[1][2] == pytest.approx(10, abs=0.2)
    assert top.volume + bottom.volume == pytest.approx(m.volume, rel=1e-6)


def test_split_plane_misses_mesh():
    m = trimesh.creation.box([2, 2, 2])
    m.apply_translation([0, 0, 5])
    with pytest.raises(ValueError):
        split.split_at_z0(m)


def _disc(r, pitch=0.1, half=12.0):
    g = Grid2D.empty([-half, -half], [half, half], pitch)
    xs, ys = g.cell_centres()
    g.data = (xs[:, None] ** 2 + ys[None, :] ** 2) <= r * r
    return g


def test_rim_ridge_matches_outlines_and_keeps_draft():
    angle = 6.0
    f_top, f_bot = _disc(8.0), _disc(10.0)          # bottom half sticks out by 2mm
    h_top, h_bot, st = split.rim_ridge(f_top, f_bot, angle)
    F = st["F"]
    # outlines: own footprint plus ridge base == F, for both halves
    top_base = h_top.sample(F.origin, F.data.shape, F.pitch, fill=-1) >= 0
    own_top = f_top.sample(F.origin, F.data.shape, F.pitch)
    assert ((top_base | own_top) == F.data).all()
    assert not (h_bot.data >= 0).any()              # bigger half needs nothing
    # a low flange: never above the cap (1 mm default), however wide the strip
    hmax = h_top.data.max()
    assert hmax == pytest.approx(1.0, abs=1e-6)
    # its outer edge is drafted: right at the outline it is far below the cap
    xs, ys = h_top.cell_centres()
    r = np.hypot(xs[:, None], ys[None, :])
    edge = (h_top.data >= 0) & (r > 9.9)
    assert edge.any() and (h_top.data[edge] < 0.2 / math.tan(math.radians(angle)) + 1e-6).all()
    # draft holds over the flange: a cross-section at height z+dz never exceeds z's
    zs = np.linspace(0, hmax, 30)
    secs = [(h_top.data >= z) for z in zs]
    for a, b in zip(secs, secs[1:]):
        assert not (b & ~a).any()


def test_flange_stays_low_for_wide_gaps():
    """A 5 mm wide gap used to make a ridge ~24 mm tall (2.5 / tan 6deg)."""
    f_top, f_bot = _disc(5.0), _disc(10.0)
    h_top, _, _ = split.rim_ridge(f_top, f_bot, 6.0, max_height=0.6, max_width=6.0)
    assert h_top.data.max() == pytest.approx(0.6, abs=1e-6)


def test_wide_difference_left_as_ledge():
    """A leg only the bottom half reaches the parting line with gets no flat plate on the
    top half; the thin draft sliver all round still gets the flange."""
    f_top = _disc(8.0)
    f_bot = _disc(8.6)                                   # 0.6 mm draft sliver
    xs, ys = f_bot.cell_centres()
    leg = ((xs[:, None] - 9.0) ** 2 + ys[None, :] ** 2) <= 9   # 3 mm leg sticking out at +x
    f_bot.data |= leg
    h_top, _, st = split.rim_ridge(f_top, f_bot, 6.0, max_width=1.5)
    own = f_top.sample(h_top.origin, h_top.data.shape, h_top.pitch)
    added = (h_top.data >= 0) & ~own
    hx, hy = h_top.cell_centres()
    r = np.hypot(hx[:, None], hy[None, :])
    far_leg = (hx[:, None] > 10.5) & (np.abs(hy[None, :]) < 1.0)
    assert not (added & far_leg).any()                   # leg region: ledge, no plate
    # nor spikes where the leg's ledge tapers into the outline beside it
    leg_t = f_bot.sample(h_top.origin, h_top.data.shape, h_top.pitch) & ~own & (r > 8.7)
    from scipy import ndimage
    by_leg = ndimage.binary_dilation(leg_t, iterations=10)   # within 1 mm
    assert not (added & by_leg).any()
    sliver = (r > 8.1) & (r < 8.5) & (hx[:, None] < 0)
    assert (added[sliver]).all()                         # sliver opposite the leg: closed
    assert st["top_ledge_area"] > 10.0


def test_ridge_grid_stays_on_lattice():
    """Footprints on the global lattice give a ridge grid on it too, so every tile's
    nearest-cell lookup hits whole cells (no rounding ties between neighbouring tiles)."""
    f_top, f_bot = _disc(8.0, pitch=0.4), _disc(8.4, pitch=0.4)
    h_top, h_bot, st = split.rim_ridge(f_top, f_bot, 3.0)
    for g in (h_top, h_bot, st["F"]):
        frac = g.origin / 0.4 - np.round(g.origin / 0.4)
        assert np.abs(frac).max() < 1e-9


def test_ridge_on_mirrored_frame():
    """An off-centre bulge on the bottom half at +y appears at -y in its own frame."""
    f_top = _disc(5.0)
    f_bot = _disc(5.0)
    xs, ys = f_bot.cell_centres()
    f_bot.data |= ((xs[:, None]) ** 2 + (ys[None, :] + 6) ** 2) <= 4   # bulge at y=-6 (bottom frame)
    h_top, _, _ = split.rim_ridge(f_top, f_bot, 6.0, max_width=6.0)
    xs, ys = h_top.cell_centres()
    own = f_top.sample(h_top.origin, h_top.data.shape, h_top.pitch)
    added = (h_top.data >= 0) & ~own                 # what the flange adds to the top half
    jj = np.flatnonzero(added.any(axis=0))
    assert len(jj) and ys[jj].min() > 4.0           # it sits at +y on the top half


# ---------------------------------------------------------------- pins
def test_auto_place_respects_margin():
    m = trimesh.creation.box([40, 20, 10])
    foot = section_footprint(m)
    pins = auto_place(foot, 2, min_clearance=5.0)
    assert len(pins) == 2
    for x, y in pins:
        assert clearance_at(foot, x, y) >= 5.0 - foot.pitch
    d = np.linalg.norm(np.subtract(*pins))
    assert d > 20                                   # spread to opposite ends


def test_auto_place_no_room():
    m = trimesh.creation.box([4, 4, 4])
    assert auto_place(section_footprint(m), 2, min_clearance=5.0) == []


def test_blind_hole_boolean():
    half = trimesh.creation.box([30, 30, 15])
    half.apply_translation([0, 0, 7.5])             # parting face at z = 0
    cfg = {"type": "blind_hole", "diameter": 6.0, "depth": 8.0, "clearance": 0.2, "chamfer": 0.0}
    feat = make_feature(cfg)
    out = apply_features(half, feat, [(5.0, 5.0), (-5.0, -5.0)], "top", log=lambda m: None)
    assert out.is_watertight
    r = 3.1
    removed = half.volume - out.volume
    assert removed == pytest.approx(2 * math.pi * r * r * 8.0, rel=0.02)
    # bottom half mirrors y: the hole at (5, 5) on the top half is at (5, -5) here
    out_b = apply_features(half, feat, [(5.0, 5.0)], "bottom", log=lambda m: None)
    assert out_b.contains([[5.0, -5.0, 1.0]]).tolist() == [False]
    assert out_b.contains([[5.0, 5.0, 1.0]]).tolist() == [True]


def test_unknown_feature_type():
    with pytest.raises(ValueError):
        make_feature({"type": "nope"})
