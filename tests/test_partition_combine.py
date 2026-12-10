"""Partition combine: tiled drafts joined without booleans must equal the boolean union."""
from pathlib import Path

import numpy as np
import pytest
import trimesh

from splitmold.core import combine as C
from splitmold.core import tiling
from splitmold.core.voxel_draft import process_tile

VOX = {"voxel_size": 0.5, "draft_angle_deg": 6.0, "smooth_sigma_xy": 1.5, "smooth_sigma_z": 0.3,
       "extra_floor_layers": 2, "cut_at_floor": True}
CFG = {"batch_size": 16}


def _part():
    """Two bumps and a ring on a slab: curved walls cross every seam."""
    parts = [trimesh.creation.box([34, 26, 3]).apply_translation([0, 0, 1.5]),
             trimesh.creation.icosphere(3, 6).apply_translation([-6, 3, 3]),
             trimesh.creation.cylinder(4, 9, sections=48).apply_translation([8, -4, 7.5]),
             trimesh.creation.annulus(5, 7.5, 6, sections=48).apply_translation([3, 6, 6])]
    return trimesh.boolean.union(parts, engine="manifold")


@pytest.fixture(scope="module")
def drafted(tmp_path_factory):
    work = tmp_path_factory.mktemp("partition")
    mesh = _part()
    overlap, pad = tiling.auto_overlap_pad(float(mesh.extents[2]), VOX["draft_angle_deg"],
                                           VOX["voxel_size"], 1.25, VOX["smooth_sigma_xy"])
    tiles = tiling.make_tiles(mesh, 11.0, overlap, work / "tiles")
    (work / "processed").mkdir()
    for t in tiles:
        process_tile(str(t.path), str(work / "processed" / t.path.name), VOX, pad,
                     floor_z=float(mesh.bounds[0][2]), cut_floor=True)
    return work, sorted((work / "processed").glob("tile_*.stl"))


def test_partition_matches_boolean(drafted):
    work, tiles = drafted
    assert len(tiles) >= 6
    cores = tiling.read_cores(work / "tiles" / "cores.json")
    p = C.try_partition(tiles, work / "p.stl", CFG, cores, VOX["voxel_size"])
    assert p is not None and p.is_watertight
    b = C.boolean_combine(tiles, work / "b.stl", CFG)
    assert abs(p.volume - b.volume) / b.volume < 1e-4
    _, d, _ = trimesh.proximity.closest_point(b, p.sample(3000, seed=1))
    assert d.max() < 1e-3


def test_partition_refuses_a_gap(drafted, tmp_path):
    """A hole in a tile's own share: partition must give up so booleans can run."""
    work, tiles = drafted
    cores = tiling.read_cores(work / "tiles" / "cores.json")
    k = max(range(len(tiles)), key=lambda i: tiles[i].stat().st_size)
    m = trimesh.load(tiles[k], process=False)
    x0, x1, y0, y1 = cores[tiles[k].stem]
    c = m.triangles_center
    inside = ((c[:, 0] > x0 + 1) & (c[:, 0] < x1 - 1) & (c[:, 1] > y0 + 1) & (c[:, 1] < y1 - 1)
              & (m.face_normals[:, 2] > 0.5))
    drop = np.flatnonzero(inside)[:20]
    assert len(drop)
    keep = np.setdiff1d(np.arange(len(m.faces)), drop)
    holed = tmp_path / tiles[k].name
    trimesh.Trimesh(m.vertices, m.faces[keep], process=False).export(holed)
    assert C.partition(tiles[:k] + [holed] + tiles[k + 1:], cores, VOX["voxel_size"]) is None


def test_cores_cover_the_plane_once():
    mesh = trimesh.creation.box([40, 25, 5])
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        tiles = tiling.make_tiles(mesh, 12.0, 3.0, Path(d))
        cores = tiling.read_cores(Path(d) / "cores.json")
    pts = np.random.default_rng(0).uniform([-30, -20], [30, 20], (2000, 2))
    hits = np.zeros(len(pts), int)
    for x0, x1, y0, y1 in cores.values():
        hits += (pts[:, 0] >= x0) & (pts[:, 0] < x1) & (pts[:, 1] >= y0) & (pts[:, 1] < y1)
    assert len(tiles) == len(cores) and (hits == 1).all()


def test_owner_outside_every_core_is_nearest_tile():
    """Drafted growth can reach a grid cell with no tile: the nearest tile keeps it,
    and every point gets exactly one owner."""
    import math
    inf = math.inf
    # 2x2 grid of 10 mm cells with the top-right tile missing
    cores = [(-inf, 10, -inf, 10), (10, inf, -inf, 10), (-inf, 10, 10, inf)]
    boxes = C._lattice_boxes(cores, 0.5)
    pts = np.array([[5, 5], [15, 5], [5, 15], [11, 12], [12, 11], [30, 30]]) / 0.5
    own = C._owners(pts.astype(float), boxes)
    assert own.tolist()[:3] == [0, 1, 2]
    assert own[3] == 1 or own[3] == 2
    assert own[4] == 1                       # closer to the right tile (1 mm vs 2 mm)
    assert own[3] == 2                       # closer to the upper tile


def test_tile_grid_is_anchored_and_shared_by_split_halves(tmp_path):
    """Tile borders sit on whole multiples of the tile size, so the turned-over bottom
    half (y -> -y) gets the same cells of the parting plane as the top half."""
    from splitmold.core.split import split_at_z0
    m = trimesh.creation.icosphere(3, 20.0).apply_translation([3.3, -7.1, 0.0])
    m.apply_scale([1.0, 1.4, 1.0])
    top, bottom = split_at_z0(m)
    ts = 12.0
    borders = []
    for name, half in (("top", top), ("bottom", bottom)):
        tiling.make_tiles(half, ts, 3.0, tmp_path / name)
        cores = tiling.read_cores(tmp_path / name / "cores.json")
        xs = {v for c in cores.values() for v in c[:2] if np.isfinite(v)}
        ys = {v for c in cores.values() for v in c[2:] if np.isfinite(v)}
        for v in xs | ys:
            assert v / ts == pytest.approx(round(v / ts), abs=1e-9)
        if name == "bottom":
            ys = {-v for v in ys}
        borders.append((xs, ys))
    assert borders[0] == borders[1]
