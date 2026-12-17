"""UI / validation metadata for every setting.

Default *values* live in defaults.toml; this module describes how to show
and validate them. tests/test_config.py checks the two stay in sync.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Field:
    key: str                      # "section.name"
    label: str
    type: type                    # float | int | bool | str
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str = ""
    tooltip: str = ""
    # Shown only while every (key, value) here holds, e.g. (('reduce.enabled', True),):
    # settings that do nothing in the current setup stay out of the way.
    show_if: tuple[tuple[str, object], ...] = ()
    choices: tuple[str, ...] = ()
    kind: str = ""                # "path_open" | "path_save" | "dir" | "" (UI hint)

    @property
    def section(self) -> str:
        return self.key.split(".", 1)[0]

    @property
    def name(self) -> str:
        return self.key.split(".", 1)[1]


@dataclass(frozen=True)
class Section:
    name: str
    label: str
    fields: tuple[Field, ...] = field(default_factory=tuple)
    hidden: bool = False          # not shown in the generic settings panel
    show_if: tuple[tuple[str, object], ...] = ()   # as Field.show_if, for the whole section


F = Field

# show_if conditions
_BOOLEAN = (("combine.method", "boolean"),)
_REDUCE = (("reduce.enabled", True),)
_REC = (("reconstruct.enabled", True),)
_REC_AUTO = _REC + (("reconstruct.auto_resolution", True),)
_REC_FIXED = _REC + (("reconstruct.auto_resolution", False),)
_FLANGE = (("split.match_outline", True),)
_RECESS = (("recess.enabled", True),)
_PINS = (("pins.enabled", True),)
_DIVOTS = (("holes.divots", True),)
_SCREWS = (("screws.enabled", True),)

SECTIONS: tuple[Section, ...] = (
    Section("mesh", "Mesh", (
        F("mesh.input_file", "Input mesh", str, kind="path_open",
          tooltip="STL / OBJ / 3MF to turn into a pattern"),
        F("mesh.output_file", "Output mesh", str, kind="path_save",
          tooltip="Final mesh. With split enabled, _top and _bottom are appended"),
    ), hidden=True),
    Section("voxel", "Draft", (
        F("voxel.voxel_size", "Voxel size", float, 0.02, 2.0, 0.01, "mm",
          "Resolution of the voxel grid. Smaller = more detail, much slower"),
        F("voxel.draft_angle_deg", "Draft angle", float, 0.0, 30.0, 0.5, "deg",
          "Outward taper applied to walls so the pattern pulls from the sand"),
        F("voxel.smooth_sigma_xy", "Smoothing XY", float, 0.0, 5.0, 0.1, "vox",
          "Gaussian blur across layers before surfacing"),
        F("voxel.smooth_sigma_z", "Smoothing Z", float, 0.0, 5.0, 0.1, "vox",
          "Gaussian blur between layers before surfacing"),
        F("voxel.extra_floor_layers", "Extra floor layers", int, 2, 100, 1, "vox",
          "Grid layers below the part's base. With 'Cut at floor' off this is the depth "
          "of the plinth under the pattern"),
        F("voxel.cut_at_floor", "Cut at floor", bool,
          tooltip="Cut the pattern flat at the part's base, so it is no taller than the "
                  "part. Off: keep a drafted plinth (Extra floor layers deep) below the "
                  "base. Split patterns always cut at the parting plane."),
    )),
    Section("tiling", "Tiling", (
        F("tiling.tile_size", "Tile size", float, 2.0, 500.0, 1.0, "mm",
          "Mesh is cut into XY tiles of this size and processed in parallel"),
        F("tiling.max_workers", "Parallel workers", int, 1, 64, 1, "",
          "How many tiles are processed at once (memory use scales with this). Defaults "
          "to this computer's CPU thread count, found at startup"),
        F("tiling.overlap_safety", "Overlap safety", float, 1.0, 3.0, 0.05, "x",
          "Tile overlap = max draft growth x this factor"),
    )),
    Section("preview", "Preview", (
        F("preview.voxel_size", "Preview voxel size", float, 0.02, 5.0, 0.05, "mm",
          "Voxel size used by Generate preview: coarse and fast, to check the setup before "
          "the full-resolution run"),
        F("preview.tile_size", "Preview tile size", float, 2.0, 1000.0, 1.0, "mm",
          "Tile size used by Generate preview. Coarser voxels allow bigger tiles for the "
          "same memory per worker: 3x the voxel size, 3x the tile keeps it the same"),
    )),
    Section("combine", "Combine", (
        F("combine.method", "Method", str,
          tooltip="partition: each tile keeps its own triangles and the seams are welded - "
                  "fast, low memory, no reduce step needed. boolean: union the tiles (the "
                  "old way; also the automatic fallback if the seams do not close)",
          choices=("partition", "boolean")),
        F("combine.batch_size", "Batch size", int, 1, 256, 1, "",
          "Boolean method: tiles unioned per batch before the pairwise merge",
          show_if=_BOOLEAN),
    )),
    # Only the boolean combine uses it: partition needs the tiles' seams untouched.
    Section("reduce", "Triangle reduction", (
        F("reduce.enabled", "Enabled", bool,
          tooltip="Losslessly merge coplanar voxel faces before the boolean combine"),
        F("reduce.passes", "Passes", int, 1, 10, 1, show_if=_REDUCE),
        F("reduce.dist_tol", "Plane tolerance", float, 0.0, 0.01, 0.0001, "mm",
          show_if=_REDUCE),
        F("reduce.batch_size", "Batch size", int, 1, 4096, 1, show_if=_REDUCE),
    ), show_if=_BOOLEAN),
    Section("reconstruct", "Reconstruction", (
        F("reconstruct.enabled", "Enabled", bool,
          tooltip="Poisson-rebuild and smooth the combined mesh"),
        F("reconstruct.auto_resolution", "Match voxel size", bool,
          tooltip="Pick the Poisson depth and sample points from the voxel size and the "
                  "part's size, so the rebuild keeps the detail the voxels have (at any part "
                  "size, in previews and detail previews alike). Off: use the fixed Sample "
                  "points and Poisson depth below", show_if=_REC),
        F("reconstruct.cell_voxels", "Rebuild cell size", float, 0.5, 8.0, 0.25, "vox",
          "Match voxel size: the rebuild's finest cell, in voxels. 1 keeps all of the "
          "voxel detail; 2 is ~4x lighter (output faces, time, RAM) and a little softer", show_if=_REC_AUTO),
        F("reconstruct.points_per_cell", "Points per cell", float, 0.5, 20.0, 0.5, "",
          "Match voxel size: sample points per finest rebuild cell of surface. Above ~2 "
          "adds time but no accuracy (measured)", show_if=_REC_AUTO),
        F("reconstruct.max_points", "Max sample points", int, 100_000, 200_000_000, 1_000_000,
          "", "Match voxel size: cap on sample points (each costs ~100 bytes of RAM while "
          "rebuilding)", show_if=_REC_AUTO),
        F("reconstruct.point_count", "Sample points", int, 10_000, 10_000_000, 10_000,
          tooltip="Used when Match voxel size is off", show_if=_REC_FIXED),
        F("reconstruct.sampler", "Point sampler", str,
          tooltip="How the surface points for Poisson are picked. uniform: random, "
                  "near-instant. poisson_disk: evenly spaced, far slower; only worth it "
                  "when points are sparse for the detail (low point count, very large "
                  "model)", choices=("uniform", "poisson_disk"), show_if=_REC),
        F("reconstruct.poisson_depth", "Poisson depth", int, 5, 13, 1, "",
          "Used when Match voxel size is off. 8 = smoother, 10 = more detail; each step "
          "halves the finest cell (part size x 1.1 / 2^depth)", show_if=_REC_FIXED),
        F("reconstruct.density_trim", "Density trim", float, 0.0, 0.5, 0.01, "",
          "Drop this fraction of lowest-density vertices", show_if=_REC),
        F("reconstruct.fa_laplacian_angle", "Feature angle", float, 0.0, 180.0, 1.0, "deg",
          "Edges sharper than this are preserved while smoothing", show_if=_REC),
        F("reconstruct.fa_laplacian_iters", "Smoothing iterations", int, 0, 500, 1,
          show_if=_REC),
        F("reconstruct.boundary_lap_iters", "Polish iterations", int, 0, 100, 1,
          show_if=_REC),
        F("reconstruct.pin_bottom_z_thresh", "Pin base height", float, 0.0, 10.0, 0.1, "mm",
          "Vertices this close to the base are not smoothed", show_if=_REC),
    )),
    Section("recess", "Irregular parting line", (
        F("recess.enabled", "Enabled", bool,
          tooltip="Parting line follows the selected underside recesses: they stay open "
                  "and become green-sand cores"),
        F("recess.draft_angle_deg", "Recess draft", float, 0.0, 30.0, 0.5, "deg",
          "Reverse draft on recess walls: recess widens toward its opening", show_if=_RECESS),
        F("recess.min_wall", "Min wall", float, 0.0, 20.0, 0.1, "mm",
          "Warn when material around a recess gets thinner than this", show_if=_RECESS),
        F("recess.flood_angle_deg", "Flood angle", float, 0.0, 89.0, 1.0, "deg",
          "Selection flood includes faces within this angle of straight down"),
    )),
    Section("split", "Split pattern", (
        F("split.enabled", "Enabled", bool,
          tooltip="Cut along the parting plane and draft each half away from it"),
        F("split.match_outline", "Match parting outlines", bool,
          tooltip="Where one half's base falls short of the other's by a thin sliver (the "
                  "halves are drafted from different heights), add a low drafted flange so "
                  "they meet without a small ledge at the parting line. Off (default): the "
                  "ledge stays - the other mold half's sand sits on it, which molds fine, "
                  "and the flange's flat shelf can look like a fin beside the wall"),
        F("split.match_height", "Flange height", float, 0.1, 10.0, 0.1, "mm",
          "Height of the outline-matching flange. Its outer edge is drafted; its top is "
          "flat at this height", show_if=_FLANGE),
        F("split.match_max_width", "Flange max width", float, 0.0, 50.0, 0.5, "mm",
          "Widest ledge between the halves' parting outlines that the flange closes. "
          "Halves drafted from different heights differ by a thin sliver; wider differences "
          "(a leg or overhang only one half reaches the parting line with) are left as a "
          "ledge, which molds fine. 0 = auto (tallest half x tan(draft angle))", show_if=_FLANGE),
        F("split.max_aspect", "Max height : width", float, 0.5, 10.0, 0.1, "",
          "Parting plane search: never suggest a direction in which the part stands more "
          "than this many times as tall as its narrowest width in the flask"),
        F("split.search_tolerance", "Equal-fit tolerance", float, 0.05, 10.0, 0.05, "%",
          "Parting plane search: plane heights and directions whose added material differs "
          "by less than this (percent of the part's volume) count as equally good. Within "
          "that the plane goes as near the middle as possible, and bigger parting faces "
          "rank first"),
    )),
    Section("pins", "Locating pins", (
        F("pins.enabled", "Enabled", bool, tooltip="Add pin holes to split halves"),
        F("pins.type", "Type", str, choices=("blind_hole",), show_if=_PINS),
        F("pins.count", "Auto count", int, 1, 12, 1, show_if=_PINS),
        F("pins.diameter", "Pin diameter", float, 0.5, 50.0, 0.1, "mm", show_if=_PINS),
        F("pins.depth", "Hole depth", float, 0.5, 100.0, 0.5, "mm", "Depth into each half",
          show_if=_PINS),
        F("pins.clearance", "Clearance", float, 0.0, 2.0, 0.05, "mm",
          "Added to the hole diameter", show_if=_PINS),
        F("pins.chamfer", "Chamfer", float, 0.0, 5.0, 0.1, "mm", show_if=_PINS),
        F("pins.edge_margin", "Edge margin", float, 0.0, 50.0, 0.5, "mm",
          "Minimum material between a hole and the parting outline", show_if=_PINS),
    )),
    Section("screws", "Screw holes", (
        F("screws.enabled", "Enabled", bool,
          tooltip="Pilot holes in the face the pattern is drawn from (the base of a one-piece "
                  "pattern, the parting face of a split half): drive a screw in to rap the "
                  "pattern loose and lift it out of the sand"),
        F("screws.count", "Auto count", int, 1, 12, 1,
          tooltip="How many holes Auto place puts down. One goes as near the centre of mass "
                  "as it can, so the pattern lifts level; more are spread apart",
          show_if=_SCREWS),
        F("screws.diameter", "Hole diameter", float, 0.5, 30.0, 0.1, "mm",
          "The hole's own diameter, separate from the pins'. A pilot hole: the screw cuts "
          "its thread into the pattern", show_if=_SCREWS),
        F("screws.depth", "Hole depth", float, 0.5, 100.0, 0.5, "mm", show_if=_SCREWS),
        F("screws.chamfer", "Chamfer", float, 0.0, 5.0, 0.1, "mm",
          "Countersink at the mouth, to start the screw", show_if=_SCREWS),
        F("screws.edge_margin", "Edge margin", float, 0.0, 50.0, 0.5, "mm",
          "Minimum material between a hole and the edge of the face", show_if=_SCREWS),
        F("screws.halves", "Halves", str, choices=("both", "top", "bottom"),
          tooltip="Split patterns: which halves get the holes. Each half is drawn from its "
                  "own flask half, so usually both", show_if=_SCREWS + (("split.enabled", True),)),
    )),
    Section("holes", "Holes to divots", (
        F("holes.divots", "Divots", bool,
          tooltip="Leave a rounded divot at each open end of a filled hole that faces the "
                  "pull direction, to centre a drill in the casting. Off: the holes are "
                  "only filled"),
        F("holes.divot_depth", "Divot depth", float, 0.05, 0.5, 0.05, "x dia",
          "Depth of a divot as a fraction of the hole's diameter. 0.5 = a half-sphere as "
          "wide as the hole; less is a shallower dip of the same width", show_if=_DIVOTS),
        F("holes.divots_both_sides", "Both sides", bool,
          tooltip="Also put a divot at an end that faces away from the pull direction, "
                  "where it comes out in the pattern's underside: the flat base of a "
                  "one-piece pattern, or the ceiling of a kept recess (irregular parting "
                  "line). It opens downward, into the other mold half's sand, so a through "
                  "hole can be drilled from either side. Ends that the pattern fills in "
                  "from below, or that face back into a split half, still get none",
          show_if=_DIVOTS),
    )),
    Section("paths", "Files", (
        F("paths.work_dir", "Work folder", str, kind="dir",
          tooltip="Intermediate files. Empty = <output>_work next to the output"),
        F("paths.rebuild_python", "Rebuild Python", str, kind="path_open",
          tooltip="Interpreter for reconstruction. Empty = same as the app"),
        F("paths.keep_intermediates", "Keep intermediates", bool),
    )),
)

FIELDS: dict[str, Field] = {f.key: f for s in SECTIONS for f in s.fields}
