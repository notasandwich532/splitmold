"""Holes to divots: finding round holes, plugging them, and cutting divots."""
import math

import manifold3d as m3d
import numpy as np
import pytest
import trimesh

from splitmold.core import holes
from splitmold.core.split import _from_manifold


def _solid(man) -> trimesh.Trimesh:
    return _from_manifold(man)


def _block_with_hole(r=3.0, through=True, tilt_deg=0.0, size=(40.0, 40.0, 20.0)):
    """A block (top at z = 10) with a round hole drilled from the top, optionally tilted
    about X; blind holes are 8 mm deep."""
    block = m3d.Manifold.cube(size, center=True)
    length = 60.0 if through else 8.0
    drill = m3d.Manifold.cylinder(length, r, r, 64)
    if through:
        drill = drill.translate((0, 0, -length / 2))
    else:
        drill = drill.translate((0, 0, size[2] / 2 - length))
        drill = drill + m3d.Manifold.cylinder(5.0, r, r, 64).translate((0, 0, size[2] / 2))
    if tilt_deg:
        drill = drill.rotate((tilt_deg, 0.0, 0.0))
    return _solid(block - drill)


def _wall_face(m: trimesh.Trimesh, r: float, axis=(0, 0, 1)) -> int:
    """A face on the hole's wall: at the hole's radius from the axis, facing it."""
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    c = m.triangles_center
    radial = c - np.outer(c @ a, a)
    dist = np.linalg.norm(radial, axis=1)
    inward = -(m.face_normals * radial).sum(axis=1) / np.maximum(dist, 1e-9)
    cand = np.flatnonzero((np.abs(dist - r) < 0.1 * r) & (inward > 0.9)
                          & (np.abs(c @ a) < 8.0))
    assert len(cand)
    return int(cand[0])


def test_through_hole_found_and_fitted():
    m = _block_with_hole(3.0)
    faces = holes.select_hole(m, _wall_face(m, 3.0))
    h = holes.fit_hole(m, faces)
    assert h.radius == pytest.approx(3.0, rel=0.02)
    assert abs(h.axis[2]) == pytest.approx(1.0, abs=1e-3)
    assert h.length == pytest.approx(20.0, abs=0.01)
    assert h.coverage >= 350 and h.roundness < 0.01


def test_through_hole_plug_and_mouths():
    m = _block_with_hole(3.0)
    faces = holes.select_hole(m, _wall_face(m, 3.0))
    h, plug, mouths = holes.hole_ends(m, faces, seal=0.1)
    assert plug.is_watertight
    # the plug fills the hole: a cylinder 20 mm long, slightly wider than the hole
    assert plug.volume == pytest.approx(math.pi * 3.1 ** 2 * 20.0, rel=0.03)
    assert len(mouths) == 2
    tops = sorted(mouths, key=lambda q: q.point[2])
    assert tops[1].point[2] == pytest.approx(10.0, abs=1e-6) and tops[1].out[2] == pytest.approx(1.0)
    assert tops[0].point[2] == pytest.approx(-10.0, abs=1e-6) and tops[0].out[2] == pytest.approx(-1.0)
    assert len(holes.facing_up(mouths)) == 1


def test_blind_hole_has_one_mouth_and_plug_reaches_the_bottom():
    m = _block_with_hole(2.0, through=False)
    faces = holes.select_hole(m, _wall_face(m, 2.0))
    h, plug, mouths = holes.hole_ends(m, faces, seal=0.05)
    assert len(mouths) == 1 and mouths[0].out[2] == pytest.approx(1.0)
    assert mouths[0].point[2] == pytest.approx(10.0, abs=1e-6)
    assert plug.bounds[0][2] < 2.0 - 0.1            # past the hole's bottom (z = 2)
    assert plug.bounds[1][2] == pytest.approx(10.0, abs=1e-6)   # no higher than the rim


def test_tilted_hole():
    m = _block_with_hole(2.5, tilt_deg=30.0)
    a = np.array([0.0, -math.sin(math.radians(30)), math.cos(math.radians(30))])
    faces = holes.select_hole(m, _wall_face(m, 2.5, a))
    h, plug, mouths = holes.hole_ends(m, faces)
    assert abs(float(h.axis @ a)) == pytest.approx(1.0, abs=2e-3)
    assert h.radius == pytest.approx(2.5, rel=0.02)
    # the plug's end follows the block's flat top, not the tilted hole
    assert plug.bounds[1][2] == pytest.approx(10.0, abs=1e-6)
    up = [q for q in mouths if q.out[2] > 0]
    assert len(up) == 1 and up[0].tilt() == pytest.approx(30.0, abs=0.5)


def test_hole_in_a_dense_curved_mesh():
    """Like a sculpt: small even triangles, and the hole opens onto a curved surface."""
    ball = m3d.Manifold.sphere(15.0, 96)
    drill = m3d.Manifold.cylinder(40.0, 2.0, 2.0, 48).translate((4.0, 0.0, -20.0))
    m = _solid(ball - drill)
    v, f = trimesh.remesh.subdivide_to_size(m.vertices, m.faces, max_edge=0.6)
    m = trimesh.Trimesh(v, f)
    c = m.triangles_center
    r = np.hypot(c[:, 0] - 4.0, c[:, 1])
    f0 = int(np.flatnonzero((np.abs(r - 2.0) < 0.1) & (np.abs(c[:, 2]) < 2.0))[0])
    faces = holes.select_hole(m, f0)
    h, plug, mouths = holes.hole_ends(m, faces, seal=0.05)
    assert h.radius == pytest.approx(2.0, rel=0.03)
    assert abs(h.axis[2]) == pytest.approx(1.0, abs=2e-3)
    assert len(mouths) == 2
    # each mouth sits on the sphere's surface where the hole comes out
    for q in mouths:
        assert np.linalg.norm(q.point) == pytest.approx(15.0, abs=0.3)


def test_peg_is_not_a_hole():
    block = m3d.Manifold.cube((40, 40, 20), center=True)
    peg = m3d.Manifold.cylinder(10.0, 3.0, 3.0, 64).translate((0, 0, 10))
    m = _solid(block + peg)
    c = m.triangles_center
    r = np.hypot(c[:, 0], c[:, 1])
    f = int(np.flatnonzero((np.abs(r - 3.0) < 0.3) & (c[:, 2] > 12) & (np.abs(m.face_normals[:, 2]) < 0.1))[0])
    with pytest.raises(holes.HoleError, match="peg"):
        holes.select_hole(m, f)


def test_flat_face_is_not_a_hole():
    m = _block_with_hole(3.0)
    f = int(np.flatnonzero(m.face_normals[:, 2] > 0.99)[0])     # the block's top
    with pytest.raises(holes.HoleError):
        holes.select_hole(m, f)


def test_sharp_divot_at_half_depth_is_a_half_sphere():
    m = trimesh.creation.box([30, 30, 20])                       # top at z = 10
    mouth = holes.Mouth(np.array([0.0, 0.0, 10.0]), np.array([0, 0, 1.0]), 3.0)
    out = holes.apply_divots(m, [mouth], 0.5, 3.0, log=lambda s: None)
    assert out.is_watertight
    removed = m.volume - out.volume
    assert removed == pytest.approx(2 / 3 * math.pi * 27.0, rel=0.03)
    # 3 mm deep at the centre, solid below that
    assert out.contains([[0, 0, 6.8]]).tolist() == [True]
    assert out.contains([[0, 0, 7.2]]).tolist() == [False]


def _pipeline_settings(**extra):
    from splitmold.config import Settings
    s = Settings.defaults()
    s["voxel.voxel_size"] = 0.4
    s["voxel.draft_angle_deg"] = 3.0
    s["tiling.tile_size"] = 20.0
    s["tiling.max_workers"] = 2
    s["reconstruct.enabled"] = False
    s["pins.enabled"] = False
    s["paths.keep_intermediates"] = False
    for k, v in extra.items():
        s[k] = v
    return s


def _block_part(tmp_path):
    """A 30 x 30 x 12 block on z = 0 with a 5 mm hole straight through its middle."""
    block = m3d.Manifold.cube((30, 30, 12)).translate((-15, -15, 0))
    drill = m3d.Manifold.cylinder(30.0, 2.5, 2.5, 64).translate((0, 0, -10))
    m = _solid(block - drill)
    src = tmp_path / "block.stl"
    m.export(src)
    m = trimesh.load(src, force="mesh")                 # the faces as the pipeline sees them
    faces = holes.select_hole(m, _wall_face(m, 2.5))
    return src, faces


def test_pipeline_fills_hole_and_cuts_divot(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src, faces = _block_part(tmp_path)
    job = Job(_pipeline_settings(**{"holes.divot_depth": 0.5}), src, tmp_path / "out.stl")
    job.extras["holes"] = [faces.tolist()]
    log = []
    Pipeline(job, log=log.append).run()
    out = trimesh.load(tmp_path / "out.stl", force="mesh")
    assert out.is_watertight
    # filled below the divot; the divot (2.5 mm deep) is open at the top
    assert out.contains([[0, 0, 2.0], [0, 0, 8.5]]).tolist() == [True, True]
    assert out.contains([[0, 0, 10.5], [0, 0, 11.8]]).tolist() == [False, False]
    assert any("hole 1" in line and "1 divot" in line for line in log)


def test_pipeline_split_puts_a_divot_in_each_half(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src, faces = _block_part(tmp_path)
    T = np.eye(4)
    T[2, 3] = -6.0                                       # parting plane through the middle
    job = Job(_pipeline_settings(**{"split.enabled": True, "holes.divot_depth": 0.5}), src, tmp_path / "out.stl")
    job.extras["holes"] = [faces.tolist()]
    job.extras["transform"] = T
    Pipeline(job, log=lambda s: None).run()
    for name in ("top", "bottom"):
        half = trimesh.load(tmp_path / f"out_{name}.stl", force="mesh")
        assert half.is_watertight, name
        # each half is 6 mm tall from its parting face; its divot is at the outer end
        assert half.contains([[0, 0, 1.5]]).tolist() == [True], name
        assert half.contains([[0, 0, 5.0]]).tolist() == [False], name


def test_divot_side_rules():
    up = holes.Mouth(np.array([0, 0, 12.0]), np.array([0, 0, 1.0]), 2.5)
    base = holes.Mouth(np.array([0, 0, 0.0]), np.array([0, 0, -1.0]), 2.5)
    ceiling = holes.Mouth(np.array([0, 0, 4.0]), np.array([0, 0, -1.0]), 2.5)
    side = holes.Mouth(np.array([0, 0, 4.0]), np.array([1.0, 0, 0]), 2.5)
    ds = holes.divot_side
    assert ds(up, False, 0.0)[1] == "up"
    assert ds(base, False, 0.0)[1] is None and "Both sides" in ds(base, False, 0.0)[2]
    assert ds(base, False, 0.0, both_sides=True)[1] == "under"
    assert ds(base, False, 0.0, both_sides=True, cut_floor=False)[1] is None
    # above the floor: only into a kept recess (else it's filled in from below)
    assert ds(ceiling, False, 0.0, both_sides=True)[1] is None
    assert ds(ceiling, False, 0.0, both_sides=True, into_recess=True)[1] == "under"
    assert ds(side, False, 0.0, both_sides=True)[1] is None
    # a split half's end facing back into it is an undercut there
    assert ds(ceiling, True, -6.0, both_sides=True)[1] is None


def test_pipeline_divot_on_both_sides(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src, faces = _block_part(tmp_path)
    job = Job(_pipeline_settings(**{"holes.divot_depth": 0.5, "holes.divots_both_sides": True}),
              src, tmp_path / "out.stl")
    job.extras["holes"] = [faces.tolist()]
    log = []
    Pipeline(job, log=log.append).run()
    out = trimesh.load(tmp_path / "out.stl", force="mesh")
    assert out.is_watertight
    # a 2.5 mm divot at each end: up from the base, and down from the top; filled between
    assert out.contains([[0, 0, 0.5], [0, 0, 11.5]]).tolist() == [False, False]
    assert out.contains([[0, 0, 3.5], [0, 0, 8.5], [5, 0, 0.5]]).tolist() == [True] * 3
    assert any("hole 1" in line and "2 divot" in line for line in log)
    # off: the base end is only filled, and the log says why
    job = Job(_pipeline_settings(**{"holes.divot_depth": 0.5}), src, tmp_path / "out2.stl")
    job.extras["holes"] = [faces.tolist()]
    log = []
    Pipeline(job, log=log.append).run()
    out = trimesh.load(tmp_path / "out2.stl", force="mesh")
    assert out.contains([[0, 0, 0.5]]).tolist() == [True]
    assert any("in the base" in line and "Both sides" in line for line in log)


def test_pipeline_divot_in_a_recess_ceiling(tmp_path):
    """A hole down through an overhang whose underside is a kept recess: with Both
    sides, a divot opens down from the underside, and the space below stays open."""
    from splitmold.core.pipeline import Job, Pipeline
    block = m3d.Manifold.cube((20, 20, 10)).translate((-10, -10, 0))
    shelf = m3d.Manifold.cube((10.5, 8, 8)).translate((9.5, -4, 2))
    drill = m3d.Manifold.cylinder(20, 1.5, 1.5, 48).translate((15, 0, -5))
    m = _solid(block + shelf - drill)
    src = tmp_path / "shelf.stl"
    m.export(src)
    m = trimesh.load(src, force="mesh")
    under = np.flatnonzero((m.face_normals[:, 2] < -0.99)
                           & (np.abs(m.triangles_center[:, 2] - 2.0) < 1e-6))
    c = m.triangles_center
    faces = np.flatnonzero((np.abs(np.hypot(c[:, 0] - 15, c[:, 1]) - 1.5) < 0.2)
                           & (np.abs(m.face_normals[:, 2]) < 0.1))
    s = _pipeline_settings(**{"holes.divot_depth": 0.5, "holes.divots_both_sides": True,
                              "recess.enabled": True, "voxel.voxel_size": 0.2,
                              "tiling.tile_size": 40.0})
    job = Job(s, src, tmp_path / "out.stl")
    job.extras["holes"] = [faces.tolist()]
    job.extras["recess_faces"] = under.tolist()
    log = []
    Pipeline(job, log=log.append).run()
    out = trimesh.load(tmp_path / "out.stl", force="mesh")
    assert out.is_watertight
    # divots 1.5 mm deep at the top (z 10) and in the underside (z 2)
    assert out.contains([[15, 0, 2.5], [15, 0, 9.5], [15, 0, 1.0]]).tolist() == [False] * 3
    assert out.contains([[15, 0, 6.0], [15, 2.8, 2.5]]).tolist() == [True, True]
    assert any("hole 1" in line and "2 divot" in line for line in log)


def test_divots_off_only_fills(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src, faces = _block_part(tmp_path)
    job = Job(_pipeline_settings(**{"holes.divots": False}), src, tmp_path / "out.stl")
    job.extras["holes"] = [faces.tolist()]
    Pipeline(job, log=lambda s: None).run()
    out = trimesh.load(tmp_path / "out.stl", force="mesh")
    assert out.contains([[0, 0, 11.0]]).tolist() == [True]


def test_project_keeps_holes(tmp_path):
    from splitmold.project import HoleSpec, Project
    p = Project(mesh_path=str(tmp_path / "a.stl"), holes=[HoleSpec([3, 4, 5]), HoleSpec([9])])
    p.save(tmp_path / "a.splitmold")
    q = Project.load(tmp_path / "a.splitmold")
    assert [h.faces for h in q.holes] == [[3, 4, 5], [9]]
    # projects from before holes existed still open
    import json
    d = json.loads((tmp_path / "a.splitmold").read_text())
    del d["holes"]
    (tmp_path / "old.splitmold").write_text(json.dumps(d))
    assert Project.load(tmp_path / "old.splitmold").holes == []


def test_default_depth_is_a_quarter_of_the_diameter():
    from splitmold.config import Settings
    assert Settings.defaults()["holes.divot_depth"] == 0.25


def test_divot_leaves_a_countersink_alone():
    """A short hole at the bottom of a 45 deg countersink (like the adapter's): the divot
    goes in the hole's mouth, and the cone around it keeps its shape."""
    block = m3d.Manifold.cube((30, 30, 10)).translate((-15, -15, 0))          # top z = 10
    cone = m3d.Manifold.cylinder(8.0, 2.0, 10.0, 64).translate((0, 0, 4.0))  # r 2 at z 4
    drill = m3d.Manifold.cylinder(30.0, 2.0, 2.0, 64).translate((0, 0, -10))
    part = _solid(block - cone - drill)
    faces = holes.select_hole(part, _wall_face(part, 2.0))
    hole, plug, mouths = holes.hole_ends(part, faces)
    top = [q for q in mouths if q.out[2] > 0]
    assert len(top) == 1 and top[0].point[2] == pytest.approx(4.0, abs=0.05)
    filled = _solid(block - cone)                     # the hole filled in
    out = holes.apply_divots(filled, top, 0.25, 6.0, log=lambda s: None)
    assert out.is_watertight
    # the divot: 1 mm deep in the mouth
    assert out.contains([[0, 0, 3.2], [0, 0, 2.8]]).tolist() == [False, True]
    # nothing else removed: only the cap's volume is gone, and the cone's wall just
    # outside the hole is still there
    assert filled.volume - out.volume == pytest.approx(
        math.pi * 1.0 * (3 * 4.0 + 1.0) / 6, rel=0.05)
    assert out.contains([[2.3, 0, 4.15], [0, 2.3, 4.15]]).tolist() == [True, True]


def test_shallower_divot():
    m = trimesh.creation.box([30, 30, 20])
    mouth = holes.Mouth(np.array([0.0, 0.0, 10.0]), np.array([0, 0, 1.0]), 3.0)
    out = holes.apply_divots(m, [mouth], 0.25, 3.0, log=lambda s: None)
    h, r = 1.5, 3.0
    cap = math.pi * h * (3 * r * r + h * h) / 6
    assert m.volume - out.volume == pytest.approx(cap, rel=0.03)
