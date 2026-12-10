import tomllib

import pytest

from splitmold.config import FIELDS, Settings
from splitmold.config.settings import DEFAULTS_PATH, _flatten


def test_schema_matches_defaults():
    with open(DEFAULTS_PATH, "rb") as f:
        keys = set(_flatten(tomllib.load(f)))
    assert keys == set(FIELDS), (keys ^ set(FIELDS))


def test_default_types_match_schema():
    s = Settings.defaults()
    for key, f in FIELDS.items():
        v = s[key]
        if f.type is float:
            assert isinstance(v, (int, float)), key
        else:
            assert isinstance(v, f.type), key


def test_round_trip(tmp_path):
    s = Settings.defaults()
    s["voxel.draft_angle_deg"] = 4.5
    s["recess.enabled"] = True
    p = tmp_path / "s.toml"
    s.save(p)
    s2 = Settings.load(p, user=False)
    assert s2.as_flat() == s.as_flat()


def test_validation():
    s = Settings.defaults()
    with pytest.raises(ValueError):
        s["voxel.voxel_size"] = -1
    with pytest.raises(ValueError):
        s["pins.type"] = "nope"
    s["tiling.max_workers"] = "4"
    assert s["tiling.max_workers"] == 4


def test_legacy_settings_file(tmp_path):
    p = tmp_path / "old.toml"
    p.write_text('[mesh]\nreconstruct_output = "x.stl"\n[paths]\nworker_script = "./worker.py"\n'
                 '[voxel]\npad = 8\nvoxel_size = 0.2\n', encoding="utf-8")
    warnings = []
    s = Settings.load(p, user=False, warn=warnings.append)
    assert s["mesh.output_file"] == "x.stl"
    assert s["voxel.voxel_size"] == 0.2
    assert warnings == []
