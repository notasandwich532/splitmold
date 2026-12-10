import numpy as np

from splitmold.config import Settings
from splitmold.project import PinSpec, Project, RecessGroup


def test_project_roundtrip(tmp_path):
    mesh = tmp_path / "meshes" / "part.stl"
    mesh.parent.mkdir()
    mesh.write_text("solid x\nendsolid x\n")
    p = Project(mesh_path=str(mesh), output_path=str(tmp_path / "out" / "part_pattern.stl"),
                plane_point=[1.0, 2.0, 3.0], plane_normal=[0.0, 1.0, 0.0],
                recesses=[RecessGroup("Recess 1", [4, 5, 6], True)],
                pins=[PinSpec(1.5, -2.0, False)], mesh_face_count=100,
                settings={"voxel.draft_angle_deg": 4.0, "split.enabled": True})
    f = tmp_path / "proj" / "a.splitmold"
    f.parent.mkdir()
    p.save(f)
    q = Project.load(f)
    assert q == p
    assert "meshes" in f.read_text() and str(tmp_path) not in f.read_text()  # stored relative
    s = q.make_settings(Settings.defaults())
    assert s["voxel.draft_angle_deg"] == 4.0 and s["split.enabled"] is True
    T = q.transform()
    assert np.allclose(T[:3, :3] @ [0, 1, 0], [0, 0, 1])
    assert np.allclose(q.recess_faces(), [4, 5, 6])
