import contextlib
import io

import numpy as np

from splitmold.core import reduce, voxel_draft


def _voxel_mesh(grid):
    return voxel_draft.surface(grid, np.zeros(3), 1.0, 0.0, 0.0, 0.0)


def test_floor_hole_stays_open():
    """A pocket open through the floor must not be sealed by the coplanar merge."""
    g = np.zeros((24, 24, 14), dtype=bool)
    g[2:22, 2:22, 2:12] = True
    g[9:15, 9:15, :7] = False            # pocket opening through the floor
    m = _voxel_mesh(g)
    assert m.is_watertight and len(m.split(only_watertight=False)) == 1
    with contextlib.redirect_stdout(io.StringIO()):
        r = reduce.merge_coplanar_pass(m, debug=False)
    assert r.is_watertight
    assert len(r.split(only_watertight=False)) == 1
    assert abs(r.volume - m.volume) < 1e-6 * m.volume
    assert len(r.faces) < len(m.faces)


def test_plain_box_reduces():
    g = np.zeros((12, 12, 12), dtype=bool)
    g[2:10, 2:10, 2:10] = True
    m = _voxel_mesh(g)
    with contextlib.redirect_stdout(io.StringIO()):
        r = reduce.merge_coplanar_pass(m, debug=False)
    assert r.is_watertight and abs(r.volume - m.volume) < 1e-9 * m.volume
    assert len(r.faces) < 0.75 * len(m.faces)
