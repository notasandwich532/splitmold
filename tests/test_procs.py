import subprocess

from splitmold.core.procs import child_env, module_cmd


def test_negative_values_stay_values():
    cmd = module_cmd("x", "in.stl", "out.stl", "--z-offset", -0.0, "--floor-z", -14.3,
                     "--cut-floor", "--pad", 3)
    assert cmd[3:] == ["in.stl", "out.stl", "--z-offset=-0.0", "--floor-z=-14.3",
                       "--cut-floor", "--pad=3"]


def test_worker_accepts_negative_z_offset(tmp_path):
    """The worker's argparse must accept the command the pipeline builds for a part
    whose base is below z = 0 (it used to fail with 'expected one argument')."""
    cmd = module_cmd("splitmold.core.voxel_draft", tmp_path / "missing.stl", tmp_path / "o.stl",
                     "--settings", tmp_path / "s.toml", "--pad", 2,
                     "--z-offset", -0.0, "--floor-z", -5.5, "--stage", "all")
    r = subprocess.run(cmd, capture_output=True, text=True, env=child_env())
    assert "expected one argument" not in r.stderr
    assert "unrecognized arguments" not in r.stderr
