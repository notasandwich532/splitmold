"""Rebuild: resolution picked from the voxel size, and the smoothing loops."""
import math

import numpy as np
import pytest
import trimesh

from splitmold.core import rebuild as R


@pytest.mark.parametrize("extent", [3.0, 40.0, 260.0, 900.0])
@pytest.mark.parametrize("voxel", [0.05, 0.1, 0.4])
def test_auto_cell_is_exactly_the_target(extent, voxel):
    pts, depth, scale, cell = R.auto_resolution(extent, 1000.0, voxel, 1.0, 2.0, 10**9)
    assert cell == pytest.approx(voxel)
    assert extent * scale / 2 ** depth == pytest.approx(voxel)      # finest octree cell
    assert scale >= R.OCTREE_MARGIN - 1e-9                          # still covers the part
    assert scale < 2 * R.OCTREE_MARGIN                              # smallest such depth


def test_auto_depth_grows_with_part_size():
    """The old fixed depth 10 gave 0.28 mm cells on a 260 mm part at 0.1 mm voxels."""
    _, d_small, _, _ = R.auto_resolution(30.0, 1.0, 0.1, 1.0, 2.0, 10**9)
    _, d_big, _, _ = R.auto_resolution(260.0, 1.0, 0.1, 1.0, 2.0, 10**9)
    assert d_big == math.ceil(math.log2(1.1 * 260 / 0.1)) == 12
    assert d_small < d_big


def test_auto_points_scale_with_area_and_cap():
    p1, *_ = R.auto_resolution(100.0, 1000.0, 0.2, 1.0, 2.0, 10**9)
    p4, *_ = R.auto_resolution(100.0, 4000.0, 0.2, 1.0, 2.0, 10**9)
    assert p4 == pytest.approx(4 * p1, abs=4)
    assert p1 == pytest.approx(1000.0 / 0.04 * 2, abs=1)
    capped, *_ = R.auto_resolution(100.0, 1e9, 0.2, 1.0, 2.0, 5_000_000)
    assert capped == 5_000_000


def _smooth_reference(tm, fa_angle, fa_iters, boundary_iters, pin_bottom):
    """The previous np.add.at implementation."""
    z_min = tm.vertices[:, 2].min()
    pinned = tm.vertices[:, 2] < z_min + pin_bottom
    sharp_cos = np.cos(np.radians(fa_angle))
    adj_faces = tm.face_adjacency
    a, b = tm.face_adjacency_edges[:, 0], tm.face_adjacency_edges[:, 1]
    for _ in range(fa_iters):
        fn = tm.face_normals
        dot = (fn[adj_faces[:, 0]] * fn[adj_faces[:, 1]]).sum(axis=1).clip(-1.0, 1.0)
        w = ((dot - sharp_cos) / (1.0 - sharp_cos + 1e-8)).clip(0.0, 1.0)
        verts = tm.vertices
        w_sum = np.ones(len(verts))
        w_pos = verts.copy()
        np.add.at(w_sum, a, w); np.add.at(w_sum, b, w)
        np.add.at(w_pos, a, w[:, None] * verts[b]); np.add.at(w_pos, b, w[:, None] * verts[a])
        new_v = w_pos / w_sum[:, None]
        new_v[pinned] = verts[pinned]
        tm.vertices = new_v
    all_edges = set(map(tuple, np.sort(tm.edges_unique, axis=1)))
    int_edges = set(map(tuple, np.sort(tm.face_adjacency_edges, axis=1)))
    boundary = np.zeros(len(tm.vertices), dtype=bool)
    bnd = {v for e in all_edges - int_edges for v in e}
    if bnd:
        boundary[list(bnd)] = True
    boundary |= pinned
    a, b = tm.edges_unique[:, 0], tm.edges_unique[:, 1]
    for _ in range(boundary_iters):
        verts = tm.vertices
        n_sum = np.zeros_like(verts); n_cnt = np.zeros(len(verts))
        np.add.at(n_sum, a, verts[b]); np.add.at(n_cnt, a, 1)
        np.add.at(n_sum, b, verts[a]); np.add.at(n_cnt, b, 1)
        okm = n_cnt > 0
        delta = np.zeros_like(verts)
        delta[okm] = n_sum[okm] / n_cnt[okm, None] - verts[okm]
        new_v = verts + 0.5 * delta
        new_v[boundary] = verts[boundary]
        tm.vertices = new_v
    return tm


@pytest.mark.parametrize("open_mesh", [False, True])
def test_smoothing_matches_previous_implementation(open_mesh):
    m = trimesh.creation.icosphere(4, 10.0)
    rng = np.random.default_rng(3)
    m.vertices += rng.normal(0, 0.15, m.vertices.shape)
    if open_mesh:                                   # exercise the boundary handling
        keep = m.triangles_center[:, 0] < 6.0
        m = trimesh.Trimesh(m.vertices, m.faces[keep], process=True)
    ref = _smooth_reference(m.copy(), 45.0, 6, 3, 0.5)
    new = R.smooth(m.copy(), 45.0, 6, 3, 0.5)
    assert np.allclose(ref.vertices, new.vertices, atol=1e-9)
