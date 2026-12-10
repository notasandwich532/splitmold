"""Detail previews: a run over only some tile cells must give what a full run gives there."""
import numpy as np
import pytest
import trimesh

from splitmold.config import Settings
from splitmold.core import tiling
from splitmold.core.pipeline import Job, Pipeline


def _part():
    parts = [trimesh.creation.box([34, 26, 3]).apply_translation([0, 0, 1.5]),
             trimesh.creation.icosphere(3, 6).apply_translation([-6, 3, 3]),
             trimesh.creation.cylinder(4, 9, sections=48).apply_translation([8, -4, 7.5])]
    return trimesh.boolean.union(parts, engine="manifold")


def _settings(tmp, **extra):
    s = Settings.defaults()
    s["voxel.voxel_size"] = 0.5
    s["voxel.draft_angle_deg"] = 6.0
    s["tiling.tile_size"] = 10.0
    s["tiling.max_workers"] = 2
    s["reconstruct.enabled"] = False         # compare the drafted surfaces themselves
    s["paths.keep_intermediates"] = False
    for k, v in extra.items():
        s[k.replace("__", ".")] = v
    return s


def test_cells_for_box():
    assert tiling.cells_for_box(15, 45, 30, 60, 15.0) == (1, 2, 2, 3)
    assert tiling.cells_for_box(16, 44, 31, 59, 15.0) == (1, 2, 2, 3)
    assert tiling.cells_for_box(-1, 1, -0.5, 0.5, 10.0) == (-1, 0, -1, 0)


def test_region_tiles_are_the_full_runs_tiles(tmp_path):
    mesh = _part()
    full = tiling.make_tiles(mesh, 10.0, 3.0, tmp_path / "full")
    some = tiling.make_tiles(mesh, 10.0, 3.0, tmp_path / "some", cells=(0, 0, -1, 0))
    assert 0 < len(some) < len(full)
    full_by_core = {t.core: t.path.read_bytes() for t in full}
    for t in some:
        assert t.path.read_bytes() == full_by_core[t.core]


def test_detail_preview_matches_full_run(tmp_path):
    mesh = _part()
    src = tmp_path / "part.stl"
    mesh.export(src)
    full = Pipeline(Job(_settings(tmp_path), src, tmp_path / "full.stl"), log=lambda m: None)
    full.run()
    job = Job(_settings(tmp_path), src, tmp_path / "detail.stl")
    job.extras["region"] = (0, 0, -1, 0)                  # x 0..10, y -10..10
    Pipeline(job, log=lambda m: None).run()
    a = trimesh.load(tmp_path / "full.stl")
    d = trimesh.load(tmp_path / "detail.stl")
    assert d.is_watertight
    lo, hi = d.bounds
    assert lo[0] >= -1e-6 and hi[0] <= 10 + 1e-6
    assert lo[1] >= -10 - 1e-6 and hi[1] <= 10 + 1e-6
    # away from the cut faces, the detail surface lies on the full run's surface
    pts = d.sample(4000, seed=2)
    inner = (pts[:, 0] > 0.3) & (pts[:, 0] < 9.7) & (pts[:, 1] > -9.7) & (pts[:, 1] < 9.7)
    _, dist, _ = trimesh.proximity.closest_point(a, pts[inner])
    assert inner.sum() > 500 and dist.max() < 1e-3
