"""Draft must grow outlines as circles, not squares."""
import math

import numpy as np

from splitmold.core.recess import reverse_draft
from splitmold.core.voxel_draft import apply_draft


def _pillar(n=201, height=300, r=6):
    """A thin round pillar standing on the floor, with a disc on top (layer -1)."""
    v = np.zeros((n, n, height), dtype=bool)
    c = n // 2
    x, y = np.mgrid[:n, :n]
    disc = (x - c) ** 2 + (y - c) ** 2 <= r * r
    v[:, :, -1] = disc
    return v, c, r


def _shape_at_bottom(out, c):
    layer = out[:, :, 0]
    xs, ys = np.nonzero(layer)
    axis = xs.max() - c                                   # reach along +x
    diag = max(np.hypot(xs - c, ys - c)[(xs - c) == (ys - c)])   # reach along the diagonal
    return layer, axis, diag


def test_draft_is_round():
    angle = 6.0
    v, c, r = _pillar()
    out = apply_draft(v, angle)
    layer, axis, diag = _shape_at_bottom(out, c)
    R = r + (v.shape[2] - 1) * math.tan(math.radians(angle))   # expected radius, ~37.3
    # square growth reached R along x but R*sqrt(2) along the diagonal
    assert abs(axis - R) <= 1.0
    assert abs(diag - R) <= 1.5, f"diagonal reach {diag:.1f} vs radius {R:.1f}"
    assert abs(layer.sum() - math.pi * R * R) / (math.pi * R * R) < 0.03


def test_draft_is_monotonic_and_keeps_input():
    v, c, r = _pillar(height=120)
    v[c - 20:c - 15, c:c + 5, 30:40] = True          # an extra block lower down
    out = apply_draft(v, 6.0)
    assert (out | v).sum() == out.sum()              # nothing removed
    for z in range(out.shape[2] - 1):                # every layer contains the one above
        assert not (out[:, :, z + 1] & ~out[:, :, z]).any()


def test_zero_angle_is_identity_for_filled_columns():
    v, c, r = _pillar(height=40)
    v = np.maximum.accumulate(v[:, :, ::-1], axis=2)[:, :, ::-1]   # undercuts filled
    assert (apply_draft(v, 0.0) == v).all()


def test_reverse_draft_is_round_too():
    v, c, r = _pillar()
    out = reverse_draft(v, 3.0)
    _, axis, diag = _shape_at_bottom(out, c)
    assert abs(diag - axis) <= 1.5
