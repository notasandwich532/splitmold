"""Screw holes to lift the pattern out: placement, cutting, and the pipeline."""
import math

import numpy as np
import pytest
import trimesh

from splitmold.config import Settings
from splitmold.core.features import apply_features
from splitmold.core.features.placement import (auto_place_screws, break_through, clearance_at,
                                               screw_footprint, shadow_footprint)
from splitmold.core.features.screws import ScrewHole, screw_halves, thin_warning


def _box(extents, centre):
    m = trimesh.creation.box(extents=extents)
    m.apply_translation(centre)
    return m


def _cfg(**kw):
    c = Settings.defaults().section("screws")
    c.update(kw)
    return c


def test_defaults():
    s = Settings.defaults()
    assert s["screws.diameter"] == 3.0
    assert s["screws.enabled"] is False
    f = ScrewHole.from_settings(s.section("screws"))
    assert f.radius == pytest.approx(1.5)                # no clearance added
    # separate from the pins
    s["pins.diameter"] = 10.0
    assert ScrewHole.from_settings(s.section("screws")).radius == pytest.approx(1.5)


def test_halves():
    s = Settings.defaults()
    assert screw_halves(s) == ("top",)                   # one-piece: the base
    s["split.enabled"] = True
    assert screw_halves(s) == ("top", "bottom")
    s["screws.halves"] = "bottom"
    assert screw_halves(s) == ("bottom",)


def test_shadow_covers_overhangs_and_skips_recesses():
    # a T: a 10 mm stem standing on the floor, a 40 mm wide bar on top of it
    import manifold3d as m3d
    from splitmold.core.split import _from_manifold
    stem = m3d.Manifold.cube((10, 10, 10)).translate((-5, -5, 0))
    bar = m3d.Manifold.cube((40, 10, 4)).translate((-20, -5, 10))
    m = _from_manifold(stem + bar)
    foot = shadow_footprint(m)
    assert clearance_at(foot, 15.0, 0.0) > 3.0            # under the bar's ends, too
    assert clearance_at(foot, 0.0, 8.0) == 0.0
    # with the bar's underside as a recess, its columns are open
    under = np.flatnonzero((m.triangles_center[:, 2] < 10.01) &
                           (m.triangles_center[:, 2] > 9.99) & (m.face_normals[:, 2] < -0.9))
    foot2 = shadow_footprint(m, exclude_faces=under)
    assert clearance_at(foot2, 15.0, 0.0) == 0.0
    assert clearance_at(foot2, 0.0, 0.0) > 3.0


def test_one_screw_goes_near_the_centre_where_it_is_thick():
    # a 3 mm plate with a 15 mm tall boss off to one side: an 8 mm hole only fits there
    plate = _box([60, 30, 3], [0, 0, 1.5])
    boss = _box([12, 12, 15], [18, 0, 7.5])
    m = trimesh.util.concatenate([plate, boss])
    foot, z0 = screw_footprint(m, split=False)
    assert z0 == pytest.approx(0.0)
    f = ScrewHole.from_settings(_cfg())
    pts, thickest = auto_place_screws(m, foot, 1, 3.0 + f.footprint_radius, f.radius, f.depth,
                                      ("top",), z0, target=(0.0, 0.0))
    assert thickest == pytest.approx(15.0, abs=0.1) and len(pts) == 1
    x, y = pts[0]
    assert 12 + f.radius <= x <= 24 - f.radius and abs(y) <= 6 - f.radius
    assert x < 18                                        # the side nearest the target
    assert break_through(m, pts, f, z0=z0, halves=("top",)) == []
    # nowhere thick enough: in the thickest spot, flagged with how deep a hole fits
    step = _box([20, 30, 2], [-20, 0, 4])                  # a 5 mm thick end on the plate
    m2 = trimesh.util.concatenate([plate, step])
    pts, thickest = auto_place_screws(m2, screw_footprint(m2, False)[0], 1, 4.0,
                                      f.radius, f.depth, ("top",), 0.0, target=(0.0, 0.0))
    assert len(pts) == 1 and pts[0][0] < -10 + f.radius
    assert thickest == pytest.approx(5.0, abs=0.1)
    assert "at most 4.5mm deep" in thin_warning(thickest, f.depth)
    assert thin_warning(15.0, f.depth) is None


def test_screws_keep_clear_of_pins():
    m = _box([40, 40, 20], [0, 0, 0])                   # parting plane through the middle
    foot, z0 = screw_footprint(m, split=True)
    f = ScrewHole.from_settings(_cfg())
    pts, _ = auto_place_screws(m, foot, 1, 5.0, f.radius, f.depth, ("top", "bottom"), z0,
                               keep_out=[(0.0, 0.0, 6.0)], target=(0.0, 0.0))
    assert np.hypot(*pts[0]) >= 6.0 - foot.pitch


def test_two_screws_spread_apart():
    m = _box([80, 20, 20], [0, 0, 10])
    foot, z0 = screw_footprint(m, split=False)
    pts, thickest = auto_place_screws(m, foot, 2, 5.0, 1.5, 8.0, ("top",), z0)
    assert thickest > 8.5 and len(pts) == 2
    assert abs(pts[0][0] - pts[1][0]) > 50


def test_hole_in_a_one_piece_base():
    m = _box([30, 30, 15], [0, 0, 12.5])                # base at z = 5
    f = ScrewHole.from_settings(_cfg(chamfer=0.0))
    out = apply_features(m, f, [(4.0, -3.0)], "top", log=lambda s: None, z0=5.0,
                         item="screw hole", where="pattern")
    assert out.is_watertight
    assert m.volume - out.volume == pytest.approx(math.pi * 1.5 ** 2 * 8.0, rel=0.02)
    assert out.contains([[4.0, -3.0, 5.5], [4.0, -3.0, 12.5]]).tolist() == [False, False]
    assert out.contains([[4.0, -3.0, 13.5], [0.0, 0.0, 5.5]]).tolist() == [True, True]


def test_project_keeps_screws(tmp_path):
    import json
    from splitmold.project import PinSpec, Project
    p = Project(mesh_path=str(tmp_path / "a.stl"), screws=[PinSpec(1.0, 2.0, False)])
    p.save(tmp_path / "a.splitmold")
    assert Project.load(tmp_path / "a.splitmold").screws == [PinSpec(1.0, 2.0, False)]
    d = json.loads((tmp_path / "a.splitmold").read_text())
    del d["screws"]                                     # projects from before screws
    (tmp_path / "old.splitmold").write_text(json.dumps(d))
    assert Project.load(tmp_path / "old.splitmold").screws == []


def _settings(**extra):
    s = Settings.defaults()
    s["voxel.voxel_size"] = 0.4
    s["voxel.draft_angle_deg"] = 3.0
    s["tiling.tile_size"] = 20.0
    s["tiling.max_workers"] = 2
    s["reconstruct.enabled"] = False
    s["pins.enabled"] = False
    s["screws.enabled"] = True
    s["paths.keep_intermediates"] = False
    for k, v in extra.items():
        s[k] = v
    return s


def test_pipeline_one_piece_auto_places_a_screw_hole(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src = tmp_path / "block.stl"
    _box([30, 20, 12], [0, 0, 6]).export(src)
    job = Job(_settings(), src, tmp_path / "out.stl")
    log = []
    Pipeline(job, log=log.append).run()
    out = trimesh.load(tmp_path / "out.stl", force="mesh")
    assert out.is_watertight
    (x, y), = job.extras["screws"]
    assert abs(x) < 1.0 and abs(y) < 1.0                # the centre of mass
    # open from the base up to 8 mm, solid above
    assert out.contains([[x, y, 0.6], [x, y, 7.5]]).tolist() == [False, False]
    assert out.contains([[x, y, 9.0], [x + 5, y, 0.6]]).tolist() == [True, True]
    assert any("1 screw holes applied" in line for line in log)


def test_pipeline_split_screws_in_both_halves_clear_of_pins(tmp_path):
    from splitmold.core.pipeline import Job, Pipeline
    src = tmp_path / "block.stl"
    _box([50, 24, 24], [0, 0, 0]).export(src)           # parting plane at z = 0
    job = Job(_settings(**{"split.enabled": True, "pins.enabled": True}), src,
              tmp_path / "out.stl")
    job.extras["screws"] = [(0.0, 5.0)]
    Pipeline(job, log=lambda s: None).run()
    for name, y in (("top", 5.0), ("bottom", -5.0)):    # the bottom half is turned over
        half = trimesh.load(tmp_path / f"out_{name}.stl", force="mesh")
        assert half.is_watertight, name
        assert half.contains([[0.0, y, 2.0]]).tolist() == [False], name
        assert half.contains([[0.0, y, 10.0], [0.0, -y, 2.0]]).tolist() == [True, True], name
