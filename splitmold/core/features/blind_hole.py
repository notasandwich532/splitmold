"""Matching blind holes in both halves, for separate dowel pins."""
from __future__ import annotations

from dataclasses import dataclass

from .base import FeatureGeometry, Half, PartingFeature, register


@register
@dataclass
class BlindHole(PartingFeature):
    kind = "blind_hole"
    label = "Blind holes (both halves)"

    diameter: float = 6.0
    hole_depth: float = 8.0
    clearance: float = 0.2
    chamfer: float = 0.5
    segments: int = 48

    @classmethod
    def from_settings(cls, c: dict) -> "BlindHole":
        return cls(float(c["diameter"]), float(c["depth"]), float(c["clearance"]),
                   float(c["chamfer"]))

    @property
    def radius(self) -> float:
        return (self.diameter + self.clearance) / 2

    @property
    def footprint_radius(self) -> float:
        return self.radius + self.chamfer

    @property
    def depth(self) -> float:
        return self.hole_depth

    def build(self, x: float, y: float, half: Half) -> FeatureGeometry:
        import manifold3d as m3d

        below = 1.0                      # start under the face so the cut is clean
        r = self.radius
        hole = m3d.Manifold.cylinder(self.hole_depth + below, r, r, self.segments)
        hole = hole.translate((x, y, -below))
        if self.chamfer > 0:
            c = self.chamfer
            cone = m3d.Manifold.cylinder(c + below, r + c + below, r, self.segments)
            hole = hole + cone.translate((x, y, -below))
        return FeatureGeometry(subtract=hole)
