"""Tiles must share one grid: same lattice, same floor, whatever the mesh looks like."""
import numpy as np
import trimesh

from splitmold.core.tiling import clip_to_box
from splitmold.core.voxel_draft import column_fill

PITCH = 0.3


def _scene():
    """A block on the floor, a raised bar whose underside is well above the floor, and
    an open sliver: like the snake sword's broken bodies."""
    block = trimesh.creation.box([20, 10, 6])
    block.apply_translation([0, 0, 3])
    bar = trimesh.creation.box([6, 4, 2])
    bar.apply_translation([15, 0, 8])                 # underside at z = 7
    sliver = trimesh.creation.box([0.3, 5, 5])
    sliver.apply_translation([-5, 8, 2.5])
    sliver = trimesh.Trimesh(sliver.vertices, sliver.faces[:-2])   # open: drop 2 faces
    return trimesh.util.concatenate([block, bar, sliver])


def _world(volume, origin, i, j, k):
    return origin + np.array([i, j, k]) * PITCH


def test_tiles_share_lattice_and_floor():
    m = _scene()
    floor = float(m.bounds[0][2])
    grids = []
    for x0, x1 in ((-12, 3), (1, 20)):               # overlapping tiles
        t = clip_to_box(m, x0, x1, -10, 12)
        grids.append(column_fill(t, PITCH, pad=3, floor_z=floor, below=4))
    (va, oa), (vb, ob) = grids
    # same lattice: origins differ by whole cells, and z layers coincide
    d = (ob - oa) / PITCH
    assert np.allclose(d, np.round(d), atol=1e-6)
    assert np.isclose(oa[2], ob[2])
    # same floor: the first layer at/above the floor is solid wherever the part is
    k_floor = int(round((floor - oa[2]) / PITCH + 0.5))
    assert va[:, :, k_floor].any() and vb[:, :, k_floor].any()
    # the overlap (x in 1..3) is identical voxel for voxel
    shift = np.round(d).astype(int)
    nz = min(va.shape[2], vb.shape[2])          # grids stop at their own top; layers align
    xs = oa[0] + np.arange(va.shape[0]) * PITCH
    checked = 0
    for i in np.flatnonzero((xs > 1.2) & (xs < 2.8)):
        ib = i - shift[0]
        jj = np.arange(va.shape[1])
        jb = jj - shift[1]
        ok = (jb >= 0) & (jb < vb.shape[1])
        assert (va[i, jj[ok], :nz] == vb[ib, jb[ok], :nz]).all()
        checked += int(va[i, jj[ok], :nz].sum())
    assert checked > 0


def test_raised_part_is_filled_to_the_floor():
    """The tile holding only the raised bar (its own lowest point is z = 7) must still
    start at the part's floor, z = 0, not at its own bottom."""
    m = _scene()
    t = clip_to_box(m, 13, 18, -3, 3)
    assert t.bounds[0][2 ] > 6.9
    v, o = column_fill(t, PITCH, pad=2, floor_z=0.0, below=4)
    zc = o[2] + np.arange(v.shape[2]) * PITCH
    i, j = int(round((15 - o[0]) / PITCH)), int(round((0 - o[1]) / PITCH))
    col = v[i, j]
    assert col[(zc > 0) & (zc < 8.8)].all()          # filled from the floor to the top (9)
    assert not col[zc > 9.2].any()


def test_open_sliver_does_not_break_columns():
    m = _scene()
    v, o = column_fill(m, PITCH, pad=2, floor_z=0.0, below=2)
    zc = o[2] + np.arange(v.shape[2]) * PITCH
    i, j = int(round((-5 - o[0]) / PITCH)), int(round((8 - o[1]) / PITCH))
    assert v[i, j][(zc > 0) & (zc < 4.8)].all()      # sliver column solid to the floor
    # and the block's columns are all filled from the floor
    ii = int(round((-8 - o[0]) / PITCH))
    jj = int(round((0 - o[1]) / PITCH))
    assert v[ii, jj][(zc > 0) & (zc < 5.8)].all()
