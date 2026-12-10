"""Mesh units: metre-scale STLs are detected, and a sub-voxel mesh fails clearly."""
import numpy as np
import pytest
import trimesh

from splitmold.config import Settings
from splitmold.core.pipeline import Job, Pipeline, PipelineError
from splitmold.project import Project, guess_scale


def test_guess_metres():
    scale, why = guess_scale([0.29, 0.244, 0.061])        # a 290 mm part saved in metres
    assert scale == 1000.0 and "metres" in why


@pytest.mark.parametrize("ext", [[290, 244, 61], [5, 3, 2], [3000, 10, 10]])
def test_plausible_mm_left_alone(ext):
    assert guess_scale(ext) == (1.0, None)


def test_full_transform_scales_then_orients():
    p = Project(scale=1000.0, plane_point=[0, 0, 50.0], plane_normal=[0, 0, 1.0])
    T = p.full_transform()
    pt = T @ np.array([0.0, 0.0, 0.08, 1.0])               # 80 mm up in the file's metres
    assert pt[2] == pytest.approx(30.0)                    # plane at 50 mm -> z = 0
    assert Project().full_transform() == pytest.approx(np.eye(4))


def test_tiny_mesh_fails_with_units_hint(tmp_path):
    m = trimesh.creation.box(extents=[0.29, 0.24, 0.06])
    m.apply_translation([0, 0, 0.03])
    src = tmp_path / "tiny.stl"
    m.export(src)
    job = Job(Settings.load(user=False), src, tmp_path / "out.stl")
    with pytest.raises(PipelineError, match="Mesh units"):
        Pipeline(job, log=lambda s: None).run()


def test_project_roundtrip_keeps_scale(tmp_path):
    p = Project(mesh_path=str(tmp_path / "a.stl"), scale=25.4)
    p.save(tmp_path / "a.splitmold")
    assert Project.load(tmp_path / "a.splitmold").scale == 25.4


def test_user_scale_multiplies_units(tmp_path):
    p = Project(mesh_path=str(tmp_path / "a.stl"), scale=10.0, user_scale=1.5)
    assert p.mm_scale() == pytest.approx(15.0)
    pt = p.full_transform() @ np.array([1.0, 2.0, 3.0, 1.0])
    assert pt[:3] == pytest.approx([15.0, 30.0, 45.0])
    p.save(tmp_path / "a.splitmold")
    assert Project.load(tmp_path / "a.splitmold").user_scale == 1.5


def test_old_project_without_user_scale(tmp_path):
    import json
    (tmp_path / "old.dmsproj").write_text(json.dumps({"format": 1, "scale": 1.0}))
    assert Project.load(tmp_path / "old.dmsproj").mm_scale() == 1.0


def test_fmt_mass():
    from splitmold.project import fmt_mass
    assert fmt_mass(270.4) == "270 g"
    assert fmt_mass(8960.0) == "8.96 kg"


def test_project_extensions():
    from splitmold.project import is_project_file
    assert is_project_file("x/CuteDino.splitmold") and is_project_file("old.DMSPROJ")
    assert not is_project_file("part.stl")
