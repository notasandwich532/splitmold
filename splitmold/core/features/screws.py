"""Screw holes for lifting the pattern out of the sand.

A blind pilot hole in the face the pattern is drawn from: the base of a one-piece
pattern, the parting face of each split half. A screw (or a draw spike) goes in, and
the pattern is rapped and lifted by it. Placed like the locating pins, but sized on
their own, and used on one-piece patterns too.
"""
from __future__ import annotations

from dataclasses import dataclass

from .blind_hole import BlindHole

SCREW_HALVES = {"both": ("top", "bottom"), "top": ("top",), "bottom": ("bottom",)}


@dataclass
class ScrewHole(BlindHole):
    kind = "screw_hole"
    label = "Screw holes"

    @classmethod
    def from_settings(cls, c: dict) -> "ScrewHole":
        # the diameter is the hole's own: the screw cuts its thread into the pattern
        return cls(float(c["diameter"]), float(c["depth"]), 0.0, float(c["chamfer"]))


def thin_warning(thickest: float, depth: float, min_skin: float = 0.5) -> str | None:
    """The warning for auto placement that found nowhere thick enough, or None."""
    if thickest >= depth + min_skin:
        return None
    fits = thickest - min_skin
    return (f"WARNING: nowhere clear of the edges is thick enough for a {depth:g}mm screw "
            f"hole (the thickest spot has {thickest:.1f}mm of material): placed in the "
            f"thickest spot; "
            + (f"make the holes at most {fits:.1f}mm deep" if fits >= 0.5 else
               "try a smaller edge margin or place them by hand"))


def screw_halves(settings) -> tuple[str, ...]:
    """The halves that get screw holes: ("top",) stands for a one-piece pattern too."""
    if not settings["split.enabled"]:
        return ("top",)
    return SCREW_HALVES.get(settings["screws.halves"], SCREW_HALVES["both"])
