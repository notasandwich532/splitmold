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


def _shelf_part():
    """A 20 x 20 x 10 block on the floor with a shelf sticking out of its +X side
    (x 10..20, y -4..4) 2 mm off the floor, and a 3 mm hole down through the shelf."""
    import manifold3d as m3d
    from splitmold.core.split import _from_manifold
    block = m3d.Manifold.cube((20, 20, 10)).translate((-10, -10, 0))
    shelf = m3d.Manifold.cube((10.5, 8, 8)).translate((9.5, -4, 2))
    hole = m3d.Manifold.cylinder(20, 1.5, 1.5, 48).translate((15, 0, -5))
    m = _from_manifold(block + shelf - hole)
    under = np.flatnonzero((m.face_normals[:, 2] < -0.99)
                           & (np.abs(m.triangles_center[:, 2] - 2.0) < 1e-6))
    return m, under


def _shelf_solid(m, faces, main, plugs=None, mouths=None):
    """The pattern's voxels as a one-piece run makes them: drafted solid (holes
    plugged) minus the global recess void."""
    vg, wall = recess.compute_void(m, faces, PITCH, main, 3.0, min_wall=1.0, log=lambda s: None,
                                   plugs=plugs, mouths=mouths)
    volume, origin = voxel_draft.voxelize(m, PITCH, pad=12, z_offset=0.0, extra_floor_layers=4)
    recess.add_plugs(volume, origin, PITCH, 0.0, plugs)
    draft = voxel_draft.apply_draft(voxel_draft.fill_undercuts(volume), main)
    g = draft & ~vg.sample(origin, draft.shape, PITCH)

    def at(x, y, z):
        i = np.rint((np.array([x, y, z]) - origin) / PITCH).astype(int)
        return bool(g[tuple(i)])
    return at, wall


def test_overhang_has_no_lip_below_it():
    """The parting line steps up to the shelf's underside: the shelf's walls are
    drafted down to it, not on down to the floor as a lip around the open space."""
    m, under = _shelf_part()
    at, wall = _shelf_solid(m, under, main=6.0)
    skirt = lambda z: (10.0 - z) * math.tan(math.radians(6.0))      # noqa: E731
    # beside the shelf's tip and sides, below its underside: open (no lip)
    assert not at(20.0 + 0.5 * skirt(0.5), 0, 0.5)
    assert not at(15.0, 4.0 + 0.5 * skirt(0.5), 1.0)
    # above the underside the shelf's walls are drafted as usual
    assert at(20.0 + 0.5 * skirt(4.0), 0, 4.0)
    # under the shelf it's open, and the block's own walls elsewhere keep their draft
    assert not at(15.0, 2.5, 1.0)
    assert at(-10.0 - 0.5 * skirt(0.5), 0, 0.5)
    assert at(0, 10.0 + 0.5 * skirt(0.5), 0.5)
    # open to the side on purpose: not reported as a wall breaking through
    assert wall > 1.0


def test_filled_hole_over_a_recess_stays_open_below():
    from splitmold.core.holes import hole_ends
    m, under = _shelf_part()
    c = m.triangles_center
    wall = np.flatnonzero((np.abs(np.hypot(c[:, 0] - 15, c[:, 1]) - 1.5) < 0.2)
                          & (np.abs(m.face_normals[:, 2]) < 0.1))
    hole, plug, mouths = hole_ends(m, wall, seal=0.5 * PITCH)
    assert len(mouths) == 2
    at, _ = _shelf_solid(m, under, main=3.0, plugs=[plug], mouths=mouths)
    assert at(15.0, 0.0, 6.0)          # the hole is filled
    assert not at(15.0, 0.0, 1.0)      # but not on down to the floor: open like the rest
    assert not at(15.0, 0.0, 0.2)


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
