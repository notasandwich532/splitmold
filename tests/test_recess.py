import math
from pathlib import Path

import numpy as np
import pytest
import trimesh

from splitmold.core import recess, voxel_draft

FIX = Path(__file__).parent / "fixtures"
PITCH = 0.25


@pytest.fixture(scope="module")
def box():
    p = FIX / "box_with_pocket.stl"
    if not p.exists():
        from make_fixtures import main
        main()
    return trimesh.load(p, force="mesh")


def _grids(mesh, main_angle, recess_angle, enabled):
    volume, origin = voxel_draft.voxelize(mesh, PITCH, pad=12, z_offset=0.0, extra_floor_layers=0)
    filled = voxel_draft.fill_undercuts(volume)
    draft = voxel_draft.apply_draft(filled, main_angle)
    if not enabled:
        return draft, origin
    faces = recess.detect_recesses(mesh, np.eye(4), 30.0)
    assert len(faces) == 1
    rm = recess.rasterize_faces_xy(mesh, faces[0], PITCH)
    mask2d = rm.sample(origin[:2], volume.shape[:2], PITCH)
    void = recess.reverse_draft(recess.recess_void(volume, mask2d), recess_angle)
    return draft & ~void, origin


def _void_width(grid, origin, z_mm):
    """Width (mm) of the empty run through the centre column at height z_mm."""
    k = int(round((z_mm - origin[2]) / PITCH))
    i = int(round((0 - origin[0]) / PITCH))
    j0 = int(round((0 - origin[1]) / PITCH))
    row = grid[i, :, k]
    if row[j0]:
        return 0.0
    lo = j0
    while lo > 0 and not row[lo - 1]:
        lo -= 1
    hi = j0
    while hi < len(row) - 1 and not row[hi + 1]:
        hi += 1
    return (hi - lo + 1) * PITCH


def test_detect_finds_pocket_only(box):
    cands = recess.detect_recesses(box, np.eye(4), 30.0)
    assert len(cands) == 1
    n = box.face_normals[cands[0]]
    assert (n[:, 2] < -0.9).all()
    assert box.triangles_center[cands[0]][:, 2].min() > 1.0     # ceiling, not the floor


def test_mushroom_cap_is_not_a_recess():
    m = trimesh.load(FIX / "mushroom.stl", force="mesh")
    assert recess.detect_recesses(m, np.eye(4), 30.0) == []


def test_disabled_fills_pocket(box):
    g, o = _grids(box, 3.0, 10.0, enabled=False)
    assert _void_width(g, o, 2.0) == 0.0


def test_pocket_kept_with_reverse_draft(box):
    angle = 10.0
    g, o = _grids(box, 3.0, angle, enabled=True)
    top = _void_width(g, o, 4.6)      # just under the ceiling (pocket is 0..5mm)
    bottom = _void_width(g, o, 0.2)
    assert top == pytest.approx(8.0, abs=2 * PITCH)
    expected_growth = 2 * 4.4 * math.tan(math.radians(angle))
    assert bottom - top == pytest.approx(expected_growth, abs=3 * PITCH)


def test_recess_angle_independent_of_main_angle(box):
    g1, o1 = _grids(box, 1.0, 10.0, enabled=True)
    g2, o2 = _grids(box, 8.0, 10.0, enabled=True)
    assert _void_width(g1, o1, 0.2) == pytest.approx(_void_width(g2, o2, 0.2), abs=PITCH)
    g3, o3 = _grids(box, 1.0, 0.0, enabled=True)
    assert _void_width(g3, o3, 0.2) == pytest.approx(_void_width(g3, o3, 4.6), abs=PITCH)


def test_global_void_matches_local(box):
    """compute_void (global, sampled into a tile grid) gives the same pocket shape."""
    angle = 10.0
    faces = recess.detect_recesses(box, np.eye(4), 30.0)[0]
    vg, wall = recess.compute_void(box, faces, PITCH, 3.0, angle, min_wall=1.0)
    assert vg is not None and wall > 2.0          # pocket walls are 6mm thick
    volume, origin = voxel_draft.voxelize(box, PITCH, pad=12, z_offset=0.0, extra_floor_layers=4)
    draft = voxel_draft.apply_draft(voxel_draft.fill_undercuts(volume), 3.0)
    g = draft & ~vg.sample(origin, draft.shape, PITCH)
    top, bottom = _void_width(g, origin, 4.6), _void_width(g, origin, 0.2)
    assert top == pytest.approx(8.0, abs=2 * PITCH)
    assert bottom - top == pytest.approx(2 * 4.4 * math.tan(math.radians(angle)), abs=3 * PITCH)
    # below the floor (plinth layers) the void stays open
    assert _void_width(g, origin, -0.6) >= bottom - PITCH


def test_thin_wall_detected():
    box = trimesh.creation.box([20, 20, 10])
    box.apply_translation([0, 0, 5])
    pocket = trimesh.creation.box([8, 8, 5])
    pocket.apply_translation([5.2, 0, 2.5 - 0.01])     # 0.8mm from the +X wall
    m = trimesh.boolean.difference([box, pocket], engine="manifold")
    faces = recess.detect_recesses(m, np.eye(4), 30.0)
    assert len(faces) == 1
    _, wall = recess.compute_void(m, faces[0], PITCH, 3.0, 10.0, min_wall=1.0)
    assert wall < 1.0


def test_mask_roundtrip(tmp_path, box):
    faces = recess.detect_recesses(box, np.eye(4), 30.0)[0]
    rm = recess.rasterize_faces_xy(box, faces, PITCH)
    rm.save(tmp_path / "m.npz")
    rm2 = recess.RecessMask.load(tmp_path / "m.npz")
    assert (rm2.mask == rm.mask).all() and rm2.pitch == rm.pitch


def test_void_grid_on_lattice():
    """The void grid is resampled onto the tiles' lattice, keeping the same cells."""
    p, floor = 0.4, -3.17
    g = np.zeros((10, 10, 8), bool)
    g[3:6, 2:7, 1:5] = True
    vg = recess.VoidGrid(g, np.array([1.13, -2.71, floor + 0.37]), p)
    lv = vg.on_lattice(floor)
    assert np.allclose(lv.origin[:2] / p, np.round(lv.origin[:2] / p))
    k = (lv.origin[2] - floor) / p - 0.5
    assert abs(k - round(k)) < 1e-9
    assert lv.grid.sum() == g.sum()
    # a tile on the lattice sees the void where the original grid had it (to a cell)
    centre = vg.origin + np.array([4, 4.5, 2.5]) * p
    idx = np.rint((centre - lv.origin) / p).astype(int)
    assert lv.grid[tuple(idx)]
