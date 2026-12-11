"""Parting plane search: known answers on simple shapes."""
import math

import numpy as np
import pytest
import trimesh

from splitmold.core import parting_search as ps


def _angle(a, b):
    return math.degrees(math.acos(min(1.0, abs(float(np.dot(a, b))))))


def test_envelope_matches_brute_force():
    rng = np.random.default_rng(1)
    c = ps.Columns.__new__(ps.Columns)
    c.zmin = rng.uniform(-5, 2, 300)
    c.zmax = c.zmin + rng.uniform(0.1, 6, 300)
    c.cell = 0.5
    hs = np.linspace(-6, 9, 61)
    brute = np.array([np.sum(np.maximum(c.zmax, h) - np.minimum(c.zmin, h)) for h in hs]) * 0.25
    assert np.allclose(c.envelope(hs), brute)


def test_min_width():
    sq = np.array([[0, 0], [10, 0], [10, 4], [0, 4]], float)
    assert abs(ps.min_width(sq) - 4.0) < 1e-9
    rot = sq @ np.array([[math.cos(0.5), -math.sin(0.5)], [math.sin(0.5), math.cos(0.5)]])
    assert abs(ps.min_width(rot) - 4.0) < 1e-9


@pytest.fixture(scope="module")
def t_shape():
    return trimesh.boolean.union(
        [trimesh.creation.box([80, 20, 10]).apply_translation([0, 0, 25]),
         trimesh.creation.box([20, 20, 40])], engine="manifold")


def _search(mesh):
    """Results, the angle they must be within, and the fill allowed (fraction of the
    volume). The OpenGL depth maps are exact. Without OpenGL 3.3 (e.g. on CI runners)
    the search bins sampled surface points instead: coarser, and it overcounts the
    columns along the outline (see the module docstring; test_cpu_fallback_agrees)."""
    s = ps.PartingSearch(mesh)
    res = s.run()
    return (res, 2.0, 0.002) if s.gpu else (res, 4.0, 0.05)


def test_box_lies_flat():
    res, tol, fill = _search(trimesh.creation.box([100, 60, 20]))
    best = res[0]
    assert _angle(best.normal, [0, 0, 1]) < tol
    assert best.fill < fill * 120000
    assert abs(best.top_height - best.bottom_height) < 0.5      # split in the middle


def test_t_shape_splits_through_its_plane(t_shape):
    res, tol, fill = _search(t_shape)
    assert _angle(res[0].normal, [0, 1, 0]) < tol
    assert res[0].fill < fill * t_shape.volume
    for c in res[1:]:                                    # distinct options only
        assert _angle(c.normal, res[0].normal) > 19.0


def test_height_rule_excludes_standing_up():
    """A long bar: lying on its side is 4x as wide as tall; standing it up is not allowed
    with max_aspect 2 even though it would fill nothing either."""
    bar = trimesh.creation.box([200, 30, 30])
    res = ps.PartingSearch(bar, max_aspect=2.0).run()
    assert res
    for c in res:
        assert c.height <= 2.0 * c.width + 1.0
        assert _angle(c.normal, [1, 0, 0]) > 30.0


def test_cpu_fallback_agrees(t_shape):
    res = ps.PartingSearch(t_shape, use_gl=False).run(coarse=200)
    assert _angle(res[0].normal, [0, 1, 0]) < 4.0
