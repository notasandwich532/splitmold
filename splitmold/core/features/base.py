"""Parting-face features (locating pins, keys, ...).

A feature is built at a point (x, y) on the parting plane, in the frame of the half it
is applied to (parting face at z = 0, the half's material above it). It returns solids
to subtract from and/or add to that half. Add new kinds by subclassing PartingFeature
and registering them in FEATURES; the pipeline does not need to change.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Literal

Half = Literal["top", "bottom"]


@dataclass
class FeatureGeometry:
    subtract: object | None = None      # manifold3d.Manifold
    add: object | None = None


class PartingFeature:
    kind: ClassVar[str] = ""
    label: ClassVar[str] = ""

    @classmethod
    def from_settings(cls, pins_cfg: dict) -> "PartingFeature":
        raise NotImplementedError

    @property
    def footprint_radius(self) -> float:
        """Radius on the parting face (for edge-clearance checks and display)."""
        raise NotImplementedError

    @property
    def depth(self) -> float:
        """How far the feature reaches into a half (for break-through checks)."""
        raise NotImplementedError

    def build(self, x: float, y: float, half: Half) -> FeatureGeometry:
        raise NotImplementedError


FEATURES: dict[str, type[PartingFeature]] = {}


def register(cls: type[PartingFeature]) -> type[PartingFeature]:
    FEATURES[cls.kind] = cls
    return cls


def make_feature(pins_cfg: dict) -> PartingFeature:
    kind = pins_cfg.get("type", "blind_hole")
    if kind not in FEATURES:
        raise ValueError(f"unknown pin type {kind!r}; known: {sorted(FEATURES)}")
    return FEATURES[kind].from_settings(pins_cfg)
