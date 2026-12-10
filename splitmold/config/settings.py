"""Layered settings: defaults.toml -> user defaults -> overrides (file/project/UI)."""
from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any, Iterable

from .schema import FIELDS

DEFAULTS_PATH = Path(__file__).with_name("defaults.toml")
APP_NAME = "splitmold"
OLD_APP_NAME = "draftmystl"          # the app's name before SplitMold

# Keys from the original script-based settings.toml, mapped to new keys.
_LEGACY = {
    "mesh.reconstruct_output": "mesh.output_file",
}
_LEGACY_IGNORED = {
    "mesh.reconstruct_input", "voxel.pad", "tiling.overlap", "combine.max_tile_faces",
    "reconstruct.in_input_quality", "paths.tiles_dir", "paths.processed_dir",
    "paths.reduced_dir", "paths.debug_dir", "paths.worker_script", "paths.merge_script",
    "paths.combiner_script", "paths.rebuild_script", "paths.tile_cache",
    # decimation needed fast_simplification (never installed); rebuild resamples anyway
    "combine.max_intermediate_faces", "combine.final_face_count",
}


def cpu_threads() -> int:
    """Logical CPU threads this process may use (affinity-aware where available),
    clamped to the schema's 1..64 range for parallel workers."""
    import os
    try:
        n = len(os.sched_getaffinity(0))              # Linux: honours taskset / cgroups
    except AttributeError:
        n = os.cpu_count() or 1
    return max(1, min(int(n), 64))


def user_settings_path() -> Path:
    from platformdirs import user_config_dir
    p = Path(user_config_dir(APP_NAME, appauthor=False)) / "settings.toml"
    old = Path(user_config_dir(OLD_APP_NAME, appauthor=False)) / "settings.toml"
    if not p.exists() and old.exists():          # defaults saved under the old name
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(old.read_bytes())
        except OSError:
            return old
    return p


def _flatten(d: dict, prefix: str = "") -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = v
    return out


class Settings:
    """Flat "section.key" -> value store, validated against the schema."""

    def __init__(self, values: dict[str, Any] | None = None):
        self._v: dict[str, Any] = dict(values or {})

    # -- construction ------------------------------------------------------
    @classmethod
    def defaults(cls) -> "Settings":
        with open(DEFAULTS_PATH, "rb") as f:
            v = _flatten(tomllib.load(f))
        if not v.get("tiling.max_workers"):          # 0 = one worker per CPU thread
            v["tiling.max_workers"] = cpu_threads()
        return cls(v)

    @classmethod
    def load(cls, *override_files: str | Path | None, user: bool = True,
             warn=print) -> "Settings":
        s = cls.defaults()
        if user and user_settings_path().exists():
            s.update_from_file(user_settings_path(), warn=warn)
        for p in override_files:
            if p:
                s.update_from_file(p, warn=warn)
        return s

    def copy(self) -> "Settings":
        return Settings(copy.deepcopy(self._v))

    # -- access ------------------------------------------------------------
    def __getitem__(self, key: str) -> Any:
        return self._v[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._v.get(key, default)

    def __setitem__(self, key: str, value: Any) -> None:
        self._v[key] = self.coerce(key, value)

    def section(self, name: str) -> dict[str, Any]:
        p = name + "."
        return {k[len(p):]: v for k, v in self._v.items() if k.startswith(p)}

    def items(self) -> Iterable[tuple[str, Any]]:
        return self._v.items()

    def as_flat(self) -> dict[str, Any]:
        return dict(self._v)

    def diff(self, other: "Settings") -> dict[str, Any]:
        """Keys whose value differs from `other` (e.g. the defaults)."""
        return {k: v for k, v in self._v.items() if other.get(k) != v}

    # -- update / validate -------------------------------------------------
    @staticmethod
    def coerce(key: str, value: Any) -> Any:
        f = FIELDS.get(key)
        if f is None:
            return value
        if f.type is bool:
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if f.type in (int, float):
            v = f.type(value)
            if f.min is not None and v < f.min:
                raise ValueError(f"{key}={v} below minimum {f.min}")
            if f.max is not None and v > f.max:
                raise ValueError(f"{key}={v} above maximum {f.max}")
            return v
        v = str(value)
        if f.choices and v not in f.choices:
            raise ValueError(f"{key}={v!r} not one of {f.choices}")
        return v

    def update(self, values: dict[str, Any], warn=print) -> None:
        for key, val in values.items():
            key = _LEGACY.get(key, key)
            if key in _LEGACY_IGNORED:
                continue
            if key not in self._v:
                warn(f"[settings] unknown key ignored: {key}")
                continue
            self[key] = val

    def update_from_file(self, path: str | Path, warn=print) -> None:
        # utf-8-sig: Windows editors (and PowerShell) often start the file with a BOM,
        # which tomllib rejects
        text = Path(path).read_text(encoding="utf-8-sig")
        self.update(_flatten(tomllib.loads(text)), warn=warn)

    # -- output ------------------------------------------------------------
    def to_toml(self, only: dict[str, Any] | None = None) -> str:
        vals = self._v if only is None else only
        sections: dict[str, dict[str, Any]] = {}
        for k, v in vals.items():
            sec, name = k.split(".", 1)
            sections.setdefault(sec, {})[name] = v
        lines = []
        for sec, kv in sections.items():
            lines.append(f"[{sec}]")
            for name, v in kv.items():
                lines.append(f"{name} = {_toml_value(v)}")
            lines.append("")
        return "\n".join(lines)

    def save(self, path: str | Path, only: dict[str, Any] | None = None) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_toml(only), encoding="utf-8")

    def save_user_defaults(self) -> Path:
        """Persist the values that differ from shipped defaults."""
        p = user_settings_path()
        self.save(p, only=self.diff(Settings.defaults()))
        return p


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    s = str(v).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'
