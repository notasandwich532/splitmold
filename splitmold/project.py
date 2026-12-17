"""Project file (.splitmold, JSON): everything needed to reproduce a job."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .config import Settings

FORMAT_VERSION = 1
PROJECT_EXT = ".splitmold"
LEGACY_PROJECT_EXTS = (".dmsproj",)        # Draft My STL, the app's old name


def is_project_file(path) -> bool:
    return str(path).lower().endswith((PROJECT_EXT,) + LEGACY_PROJECT_EXTS)


# Units a mesh file may be in -> factor to millimetres (the pipeline works in mm).
UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}


def guess_scale(extents) -> tuple[float, str | None]:
    """Scale to mm for a mesh of these extents, and why, when its size in mm makes no
    sense for a casting pattern. STL has no units: a mesh smaller than 2 mm across was
    almost certainly exported in metres (CAD and Blender commonly do)."""
    size = float(max(extents))
    if 0 < size < 2.0 and 5.0 <= size * 1000 <= 5000:
        return 1000.0, (f"the mesh is only {size:.3g} mm across, so it looks like it was "
                        f"exported in metres; using m (x1000: {size * 1000:.0f} mm)")
    return 1.0, None


# Densities (g/cm3) for the casting-weight readout. Typical casting alloys sit close:
# A356 / LM6 aluminium 2.66-2.68, bronzes and brasses 8.4-8.9.
METALS = {"aluminium": 2.70, "copper": 8.96}


def fmt_mass(grams: float) -> str:
    return f"{grams / 1000:.2f} kg" if grams >= 1000 else f"{grams:.0f} g"


def scale_matrix(scale: float) -> np.ndarray:
    S = np.eye(4)
    S[:3, :3] *= scale
    return S


@dataclass
class RecessGroup:
    name: str
    faces: list[int]
    enabled: bool = True


@dataclass
class PinSpec:
    x: float              # position on the parting plane (oriented frame, z = 0)
    y: float
    auto: bool = True     # placed by auto-placement (replaced on re-run of auto)


@dataclass
class HoleSpec:
    """A hole to fill and leave divots in: its wall's face ids (like recesses, so it
    stays on the same faces whatever the scale and orientation)."""
    faces: list[int]


@dataclass
class Project:
    mesh_path: str = ""
    output_path: str = ""
    # Parting plane / base plane in input-mesh coordinates; None = use mesh as-is.
    plane_point: list[float] | None = None
    plane_normal: list[float] | None = None
    recesses: list[RecessGroup] = field(default_factory=list)
    pins: list[PinSpec] = field(default_factory=list)
    # screw holes to lift the pattern out: like pins, on the parting plane of a split
    # pattern, on the base (the part's lowest z, as oriented) of a one-piece one
    screws: list[PinSpec] = field(default_factory=list)
    holes: list[HoleSpec] = field(default_factory=list)   # holes to divots
    mesh_face_count: int = 0          # sanity check for recess and hole face ids
    settings: dict = field(default_factory=dict)   # overrides vs. defaults+user
    # Mesh file units -> mm (see UNITS). None = not chosen yet: guessed on load.
    # The plane and pins are stored in scaled (mm) coordinates.
    scale: float | None = None
    # Uniform resize on top of the units (1.0 = as modelled): makes the part bigger or
    # smaller than the file. The plane and pins are in the resized mm frame too.
    user_scale: float = 1.0

    def mm_scale(self) -> float:
        """Mesh file -> mm of the part to make: units times the resize."""
        return (self.scale or 1.0) * (self.user_scale or 1.0)

    # -- orientation ---------------------------------------------------------
    def transform(self) -> np.ndarray:
        """Orientation of the *scaled* mesh (plane -> z = 0, pull direction +Z)."""
        from .core.orient import plane_transform
        if self.plane_point is None or self.plane_normal is None:
            return np.eye(4)
        return plane_transform(np.array(self.plane_point), np.array(self.plane_normal))

    def full_transform(self) -> np.ndarray:
        """Mesh file -> oriented mm frame: scale, then orient. What the pipeline applies."""
        return self.transform() @ scale_matrix(self.mm_scale())

    def recess_faces(self) -> np.ndarray:
        faces = [f for g in self.recesses if g.enabled for f in g.faces]
        return np.unique(np.array(faces, dtype=np.int64))

    # -- io ----------------------------------------------------------------
    def save(self, path: str | Path) -> None:
        path = Path(path)
        d = asdict(self)
        d["format"] = FORMAT_VERSION
        # Store mesh/output relative to the project file when possible.
        for k in ("mesh_path", "output_path"):
            if d[k]:
                d[k] = _rel(Path(d[k]), path.parent)
        path.write_text(json.dumps(d, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        path = Path(path)
        d = json.loads(path.read_text(encoding="utf-8"))
        d.pop("format", None)
        for k in ("mesh_path", "output_path"):
            if d.get(k):
                d[k] = os.path.normpath(os.path.join(path.parent.absolute(), d[k]))
        d["recesses"] = [RecessGroup(**g) for g in d.get("recesses", [])]
        d["pins"] = [PinSpec(**p) for p in d.get("pins", [])]
        d["screws"] = [PinSpec(**p) for p in d.get("screws", [])]
        d["holes"] = [HoleSpec(**h) for h in d.get("holes", [])]
        return cls(**d)

    def make_settings(self, base: Settings | None = None) -> Settings:
        s = (base or Settings.load()).copy()
        s.update(self.settings)
        return s


def _rel(p: Path, base: Path) -> str:
    try:
        return os.path.relpath(p.absolute(), base.absolute())
    except ValueError:          # different drive on Windows
        return str(p.absolute())
