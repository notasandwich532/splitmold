"""Pipeline orchestration.

Single pattern:  tile -> draft (parallel) -> reduce (parallel) -> combine -> rebuild
Split pattern:   split at the parting plane, then for each half: tile -> draft stage A;
                 match parting outlines; for each half: draft stage B -> reduce ->
                 combine -> rebuild -> trim flat -> pins.

Used by both the GUI (in a background thread) and the CLI.
"""
from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import trimesh

from ..config import Settings
from . import tiling
from .procs import Cancelled, ProcRunner, module_cmd
from .voxel_draft import EXIT_EMPTY

LogFn = Callable[[str], None]
# progress(stage_label, overall_fraction 0..1)
ProgressFn = Callable[[str, float], None]

SINGLE_STAGES = [("tiling", 0.05), ("draft", 0.50), ("reduce", 0.15),
                 ("combine", 0.15), ("rebuild", 0.15)]
# Split runs: both halves' tiles share one worker queue (stage A, then stage B + reduce),
# then each half is combined, rebuilt and pinned in turn.
SPLIT_A_STAGES = [("tiling", 0.12), ("draft", 0.88)]                 # 0.00 .. 0.40
SPLIT_B_STAGES = [("draft", 0.75), ("reduce", 0.25)]                 # 0.40 .. 0.65
SPLIT_FINISH_STAGES = [("combine", 0.35), ("rebuild", 0.55), ("pins", 0.10)]  # per half


class PipelineError(RuntimeError):
    pass


@dataclass
class Job:
    settings: Settings
    input_path: Path
    output_path: Path
    work_dir: Path | None = None
    resume: bool = False
    # transform (4x4), recess_faces (face ids), pins [(x, y), ...] in the parting frame
    extras: dict = field(default_factory=dict)

    def resolved_work_dir(self) -> Path:
        if self.work_dir:
            return Path(self.work_dir)
        wd = self.settings["paths.work_dir"]
        if wd:
            return Path(wd)
        return self.output_path.with_name(self.output_path.stem + "_work")


@dataclass
class Part:
    """One mesh going through the stages (the whole pattern, or one split half)."""
    name: str                     # "" | "top" | "bottom"
    mesh: trimesh.Trimesh
    work: Path
    out_path: Path
    floor_z: float
    cut_floor: bool
    recess_void: Path | None = None
    tiles: list = field(default_factory=list)
    pad: int = 0
    combine_in: Path | None = None  # set by the reduce stage: tiles the combine stage reads
    # detail preview: inclusive tile-cell ranges (kx0, kx1, ky0, ky1) in this part's frame
    cells: tuple[int, int, int, int] | None = None

    @property
    def tiles_dir(self): return self.work / "tiles"
    @property
    def proc_dir(self): return self.work / "processed"
    @property
    def red_dir(self): return self.work / "reduced"
    @property
    def occ_dir(self): return self.work / "occupancy"


class Pipeline:
    def __init__(self, job: Job, log: LogFn = print, progress: ProgressFn | None = None):
        self.job = job
        self.s = job.settings
        self.log = log
        self._progress = progress or (lambda s, f: None)
        self.cancel_event = threading.Event()
        self.runner = ProcRunner(self._child_log, self.cancel_event)
        self._span = (0.0, 1.0)
        self._stages = SINGLE_STAGES
        self._stage = ""
        self._label = ""
        self._stage_base = 0.0
        self._stage_w = 0.0
        self.settings_file: Path | None = None

    # -- control -----------------------------------------------------------
    def cancel(self) -> None:
        self.log("Cancelling...")
        self.runner.kill_all()

    def _check(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()

    # -- progress ----------------------------------------------------------
    def _phase(self, lo: float, hi: float, stages) -> None:
        self._span, self._stages = (lo, hi), stages

    def _enter(self, stage: str, part: Part | None = None, label: str | None = None) -> None:
        self._check()
        base = 0.0
        for name, w in self._stages:
            if name == stage:
                break
            base += w
        self._stage, self._stage_base, self._stage_w = stage, base, dict(self._stages)[stage]
        if label is None:
            label = stage + (f" ({part.name})" if part is not None and part.name else "")
        self._label = label
        self._report(0.0)
        t0 = getattr(self, "_t0", None)
        at = f"   [{time.perf_counter() - t0:.1f}s]" if t0 is not None else ""
        self.log(f"\n== {self._label.upper()} =={at}")

    def _report(self, frac: float) -> None:
        lo, hi = self._span
        f = self._stage_base + self._stage_w * min(max(frac, 0.0), 1.0)
        self._progress(self._label, lo + (hi - lo) * f)

    def _child_log(self, line: str) -> None:
        # Children report fine-grained progress as "PROGRESS <stage> <i> <n>".
        body = line.split("] ", 1)[-1]
        if body.startswith("PROGRESS "):
            parts = body.split()
            if len(parts) == 4 and parts[1] == self._stage:
                self._report(int(parts[2]) / max(int(parts[3]), 1))
            return
        self.log(line)

    # -- run ---------------------------------------------------------------
    def run(self) -> list[Path]:
        t0 = self._t0 = time.perf_counter()
        job, s = self.job, self.s
        work = job.resolved_work_dir()
        if work.exists() and not job.resume:
            shutil.rmtree(work)
        work.mkdir(parents=True, exist_ok=True)
        self.settings_file = work / "job_settings.toml"
        s.save(self.settings_file)

        self.log(f"Loading {job.input_path}")
        mesh = trimesh.load(job.input_path, force="mesh")
        T = job.extras.get("transform")
        if T is not None and not np.allclose(T, np.eye(4)):
            mesh.apply_transform(T)
            sc = float(np.cbrt(abs(np.linalg.det(T[:3, :3]))))
            self.log("Applied orientation (parting/base plane -> z=0, pull +Z)"
                     + (f" and scale x{sc:g} to mm" if abs(sc - 1) > 1e-9 else ""))
        size = float(mesh.extents.max())
        if size < 3 * s["voxel.voxel_size"]:
            raise PipelineError(
                f"the mesh is only {size:.3g} mm across - smaller than a few "
                f"{s['voxel.voxel_size']:g} mm voxels, so there is nothing to draft. STL files "
                f"have no units: if it was exported in metres, cm or inches, set Mesh units "
                f"(Prepare > Pattern).")

        region = self.region()
        if region is not None:
            ts = s["tiling.tile_size"]
            self.log(f"Detail preview: tile cells x {region[0]}..{region[1]}, "
                     f"y {region[2]}..{region[3]} ({ts:g} mm cells) at "
                     f"{s['voxel.voxel_size']:g} mm voxels")

        plugs = self._prepare_holes(mesh)

        if s["split.enabled"]:
            outputs = self.run_split(mesh, work, plugs)
        else:
            body = trimesh.util.concatenate([mesh] + plugs) if plugs else mesh
            part = Part("", body, work, job.output_path, float(mesh.bounds[0][2]),
                        s["voxel.cut_at_floor"], cells=region)
            part.recess_void = self._make_recess_void(mesh, work, plugs)
            self._auto_screws(mesh)
            self._phase(0.0, 1.0, SINGLE_STAGES)
            self._tile(part, required=True)
            self._draft([part], "all")
            self._reduce([part])
            self._finish(part)
            outputs = [part.out_path]

        if not s["paths.keep_intermediates"]:
            shutil.rmtree(work, ignore_errors=True)
        self._progress("done", 1.0)
        self.log(f"\nPipeline complete in {time.perf_counter() - t0:.1f}s -> "
                 + ", ".join(str(p) for p in outputs))
        return outputs

    # -- split -------------------------------------------------------------
    def run_split(self, mesh: trimesh.Trimesh, work: Path,
                  plugs: list[trimesh.Trimesh] | None = None) -> list[Path]:
        from .orient import flip_x
        from .split import split_at_z0
        s = self.s
        out = self.job.output_path
        self.log("\n== SPLIT ==")
        try:
            top, bottom = split_at_z0(mesh, log=self.log)
        except ValueError as e:
            raise PipelineError(str(e))
        if plugs:
            # hole plugs: cut at the parting plane like the part, each piece to its half
            # (the halves' voxelizer only looks at each column's top surface, so
            # overlapping the half's own mesh is fine)
            tops, bottoms = [top], [bottom]
            for plug in plugs:
                for sign, dest in ((1.0, tops), (-1.0, bottoms)):
                    piece = plug.slice_plane([0, 0, 0], [0, 0, sign], cap=True)
                    if piece is None or not len(piece.faces):
                        continue
                    if sign < 0:
                        piece.apply_transform(flip_x())
                    dest.append(piece)
            top, bottom = trimesh.util.concatenate(tops), trimesh.util.concatenate(bottoms)
        self.log(f"  top half {np.round(top.extents, 2).tolist()} mm, "
                 f"bottom half {np.round(bottom.extents, 2).tolist()} mm")
        region = self.region()
        parts = [Part(name, m, work / name, out.with_name(f"{out.stem}_{name}{out.suffix}"),
                      0.0, True, cells=self.half_cells(region, name))
                 for name, m in (("top", top), ("bottom", bottom))]

        self._phase(0.0, 0.40, SPLIT_A_STAGES)
        for p in parts:
            self._tile(p, required=region is None)
        parts = [p for p in parts if p.tiles]
        if not parts:
            raise PipelineError("the selected detail area does not touch the part")
        self._draft(parts, "A")          # both halves' tiles in one worker queue

        ridges = {}
        if s["split.match_outline"]:
            if region is None:
                ridges = self._match_outlines(parts)
            else:
                self.log("  detail preview: parting outline flange skipped (it needs both "
                         "whole halves)")

        if s["pins.enabled"] and not self.job.extras.get("pins") and region is None:
            from .features import make_feature
            from .features.placement import auto_place, section_footprint
            feat = make_feature(s.section("pins"))
            foot = section_footprint(mesh)
            pts = auto_place(foot, s["pins.count"], s["pins.edge_margin"] + feat.footprint_radius) \
                if foot is not None else []
            self.job.extras["pins"] = pts
            self.log(f"  auto-placed {len(pts)} pin(s): "
                     + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in pts))
            if len(pts) < s["pins.count"]:
                self.log(f"WARNING: only room for {len(pts)} of {s['pins.count']} pins "
                         f"with {s['pins.edge_margin']}mm edge margin")
        self._auto_screws(mesh)

        self._phase(0.40, 0.65, SPLIT_B_STAGES)
        self._draft(parts, "B", ridges)
        self._reduce(parts)
        n = len(parts)
        for i, p in enumerate(parts):
            self._phase(0.65 + 0.35 * i / n, 0.65 + 0.35 * (i + 1) / n, SPLIT_FINISH_STAGES)
            self._finish(p, split=True)
        return [p.out_path for p in parts]

    def _match_outlines(self, parts: list[Part]) -> dict[str, Path]:
        from .grids import Grid2D
        from .split import rim_ridge
        pitch = self.s["voxel.voxel_size"]
        tan = np.tan(np.radians(self.s["voxel.draft_angle_deg"]))
        feet = []
        for p in parts:
            lo, hi = p.mesh.bounds[0][:2], p.mesh.bounds[1][:2]
            grow = float(p.mesh.extents[2]) * tan
            # on the tiles' lattice (cell centres at whole multiples of the pitch): an
            # off-lattice grid makes the tiles' nearest-cell lookups round differently,
            # so neighbouring tiles disagree about the flange at their seam
            lo = np.floor((lo - grow) / pitch) * pitch - 4 * pitch
            g = Grid2D.empty(lo, hi + grow + 4 * pitch, pitch)
            for f in sorted(p.occ_dir.glob("*_foot.npz")):
                g.paste_or(Grid2D.load(f))
            feet.append(g)
        # halves drafted from different heights differ by up to (height difference) x
        # tan(draft) at the parting line: wider differences are real shape, not draft
        width = self.s["split.match_max_width"]
        if width <= 0:
            width = max(float(p.mesh.extents[2]) for p in parts) * tan + 2 * pitch
        h_top, h_bot, st = rim_ridge(feet[0], feet[1], self.s["voxel.draft_angle_deg"],
                                     self.s["split.match_height"], width)
        self.log(f"  parting outline {st['outline_area']:.1f} mm2; flange (max "
                 f"{self.s['split.match_height']:.2f}mm high, strips up to {width:.1f}mm wide) "
                 f"fills {st['top_added_area']:.1f} mm2 on the top half, "
                 f"{st['bottom_added_area']:.1f} mm2 on the bottom half")
        if st["top_ledge_area"] > 0 or st["bottom_ledge_area"] > 0:
            self.log(f"  left as a ledge at the parting line (wider than a flange strip): "
                     f"{st['top_ledge_area']:.1f} mm2 beside the top half, "
                     f"{st['bottom_ledge_area']:.1f} mm2 beside the bottom half")
        self.parting_outline = st["F"]
        out = {}
        for p, h in zip(parts, (h_top, h_bot)):
            if (h.data >= 0).any():
                path = p.work / "rim_ridge.npz"
                h.save(path)
                out[p.name] = path
        return out

    # -- holes to divots ----------------------------------------------------
    def _prepare_holes(self, mesh: trimesh.Trimesh) -> list[trimesh.Trimesh]:
        """Plugs for the selected holes (in the oriented frame), and the divots to cut
        later: self.divots = [(half, Mouth)], half "" for a one-piece pattern."""
        from .holes import divot_side, hole_ends
        s = self.s
        self.divots = []
        self.hole_mouths = []               # every open end, divot or not
        groups = self.job.extras.get("holes") or []
        if not groups:
            return []
        self.log(f"\n== HOLES ==")
        split = s["split.enabled"]
        seal = 0.5 * s["voxel.voxel_size"]
        plugs, found = [], []
        for i, faces in enumerate(groups, 1):
            faces = np.asarray(faces, dtype=np.int64)
            faces = faces[(faces >= 0) & (faces < len(mesh.faces))]
            try:
                hole, plug, mouths = hole_ends(mesh, faces, seal=seal)
            except Exception as e:
                self.log(f"WARNING: hole {i} skipped: {e}")
                continue
            plugs.append(plug)
            self.hole_mouths.extend(mouths)
            found.append((i, hole, mouths))
        # ends that open down into a kept recess (with Both sides, they can get a divot)
        recess = self._recess_faces()
        into = [False] * len(self.hole_mouths)
        if not split and recess is not None:
            from .recess import mouths_into_recess
            rf = np.asarray(recess, dtype=np.int64)
            into = mouths_into_recess(mesh, rf[rf < len(mesh.faces)], self.hole_mouths,
                                      s["voxel.voxel_size"])
        into = {id(q): v for q, v in zip(self.hole_mouths, into)}
        floor_z = float(mesh.bounds[0][2])
        for i, hole, mouths in found:
            kind = {2: "through", 1: "blind"}.get(len(mouths), "closed")
            notes = []
            for q in mouths:
                half, side, why = divot_side(q, split, floor_z, s["holes.divots_both_sides"],
                                             s["voxel.cut_at_floor"], into[id(q)],
                                             tol=max(s["voxel.voxel_size"], 0.05))
                if side is None:
                    notes.append(f"the end at ({q.point[0]:.1f}, {q.point[1]:.1f}, "
                                 f"{q.point[2]:.1f}) {why}")
                elif s["holes.divots"]:
                    self.divots.append((half, q))
            n_div = sum(1 for _, q in self.divots if any(q is m for m in mouths))
            self.log(f"  hole {i}: {hole.diameter:.2f} mm across, {hole.length:.1f} mm long "
                     f"({kind}) - filled" + (f", {n_div} divot(s)" if n_div else ""))
            for n in notes:
                self.log(f"    {n}")
        return plugs

    def _cut_divots_into(self, path: Path, half: str) -> bool:
        """Cut this half's divots (half "" = a one-piece pattern) into the mesh saved at
        `path`. False if there were some but the mesh couldn't be cut."""
        from .holes import Mouth, apply_divots
        from .orient import flip_x
        s = self.s
        mouths = [q for h, q in getattr(self, "divots", []) if h == half]
        if not mouths:
            return True
        if half == "bottom":                # into the bottom half's own (turned-over) frame
            F = flip_x()[:3, :3]
            mouths = [Mouth(F @ q.point, F @ q.out, q.radius) for q in mouths]
        m = trimesh.load(path, force="mesh")
        out = apply_divots(m, mouths, s["holes.divot_depth"], s["voxel.draft_angle_deg"],
                           label=half, log=self.log)
        if out is None:
            return False
        out.export(path)
        return True

    # -- screw holes ---------------------------------------------------------
    def _auto_screws(self, mesh: trimesh.Trimesh) -> None:
        """Place the screw holes if none were given (whole-part runs only)."""
        s = self.s
        if not s["screws.enabled"] or self.job.extras.get("screws") or \
                self.region() is not None:
            return
        from .features.placement import auto_place_screws, screw_footprint
        from .features.screws import ScrewHole, screw_halves, thin_warning
        feat = ScrewHole.from_settings(s.section("screws"))
        split = s["split.enabled"]
        foot, z0 = screw_footprint(mesh, split, self._recess_faces())
        keep_out = []
        if split and s["pins.enabled"]:
            from .features import make_feature
            pr = make_feature(s.section("pins")).footprint_radius
            keep_out = [(x, y, pr + feat.footprint_radius + 1.0)
                        for x, y in self.job.extras.get("pins") or []]
        pts, thickest = [], np.inf
        if foot is not None:
            pts, thickest = auto_place_screws(
                mesh, foot, s["screws.count"], s["screws.edge_margin"] + feat.footprint_radius,
                feat.radius, feat.depth, screw_halves(s), z0, keep_out,
                target=mesh.center_mass[:2] if mesh.is_watertight else None)
        self.job.extras["screws"] = pts
        self.log(f"  auto-placed {len(pts)} screw hole(s): "
                 + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in pts))
        if len(pts) < s["screws.count"]:
            self.log(f"WARNING: only room for {len(pts)} of {s['screws.count']} screw holes "
                     f"with {s['screws.edge_margin']}mm edge margin")
        warn = thin_warning(thickest, feat.depth) if pts else None
        if warn:
            self.log(warn)

    def _recess_faces(self):
        """The irregular parting line's recess ceiling faces, or None."""
        faces = self.job.extras.get("recess_faces")
        if not self.s["recess.enabled"] or faces is None or len(faces) == 0:
            return None
        return faces

    def _in_region(self, pts) -> list[tuple[float, float]]:
        """The points inside a detail preview's cells (all of them for a whole run)."""
        pts = [tuple(xy) for xy in pts or []]
        region = self.region()
        if region is None:
            return pts
        ts = self.s["tiling.tile_size"]
        return [(x, y) for x, y in pts
                if region[0] * ts <= x <= (region[1] + 1) * ts
                and region[2] * ts <= y <= (region[3] + 1) * ts]

    def _apply_screws(self, m: trimesh.Trimesh, half: str) -> trimesh.Trimesh:
        """Cut the screw holes into a finished pattern (half "") or split half."""
        s = self.s
        if not s["screws.enabled"]:
            return m
        from .features import apply_features
        from .features.screws import ScrewHole, screw_halves
        if half and half not in screw_halves(s):
            return m
        pts = self._in_region(self.job.extras.get("screws"))
        if not pts:
            if self.region() is None:
                self.log("  no screw hole positions set - exported without screw holes")
            return m
        # a one-piece pattern is drawn from its base: its lowest face, cut flat or a plinth
        z0 = float(m.bounds[0][2]) if not half else 0.0
        return apply_features(m, ScrewHole.from_settings(s.section("screws")), pts,
                              half or "top", log=self.log, z0=z0, item="screw hole",
                              where=f"{half} half" if half else "pattern")

    # -- recesses ----------------------------------------------------------
    def _make_recess_void(self, mesh: trimesh.Trimesh, work: Path,
                          plugs: list[trimesh.Trimesh] | None = None) -> Path | None:
        s = self.s
        faces = self.job.extras.get("recess_faces")
        if not s["recess.enabled"] or faces is None or len(faces) == 0:
            return None
        from .recess import compute_void
        faces = np.asarray(faces, dtype=np.int64)
        faces = faces[faces < len(mesh.faces)]
        self.log(f"Irregular parting line: keeping recesses with {len(faces)} ceiling faces, "
                 f"reverse draft {s['recess.draft_angle_deg']} deg")
        vg, wall = compute_void(mesh, faces, s["voxel.voxel_size"], s["voxel.draft_angle_deg"],
                                s["recess.draft_angle_deg"], s["recess.min_wall"], log=self.log,
                                plugs=plugs, mouths=getattr(self, "hole_mouths", None))
        if vg is None:
            return None
        limit = s["recess.min_wall"]
        if wall < limit:
            self.log(f"WARNING: recess wall is {wall:.2f}mm, thinner than min wall {limit:.2f}mm"
                     + (" - the recess breaks through the outside!" if wall <= 0 else ""))
        elif np.isfinite(wall):
            self.log(f"  thinnest recess wall: {wall:.2f}mm")
        path = work / "recess_void.npz"
        vg.on_lattice(float(mesh.bounds[0][2])).save(path)
        return path

    # -- stages ------------------------------------------------------------
    # -- detail previews ----------------------------------------------------
    def region(self) -> tuple[int, int, int, int] | None:
        """Detail preview cells (kx0, kx1, ky0, ky1), inclusive, in the oriented frame
        (the top half's), or None for a whole-part run."""
        r = self.job.extras.get("region")
        if r is None:
            return None
        kx0, kx1, ky0, ky1 = (int(v) for v in r)
        return min(kx0, kx1), max(kx0, kx1), min(ky0, ky1), max(ky0, ky1)

    @staticmethod
    def half_cells(region, name: str):
        """The same cells in a half's own frame: the bottom half is turned over
        (y -> -y), so cell ky [k, k+1) becomes [-(k+1), -k), i.e. cell -(k+1)."""
        if region is None or name != "bottom":
            return region
        kx0, kx1, ky0, ky1 = region
        return kx0, kx1, -(ky1 + 1), -(ky0 + 1)

    def _crop_to_cells(self, p: Part) -> None:
        """Cut a detail preview's result to its cells. Tiles reach past their cell by the
        overlap, where they lack their neighbours' geometry; the rebuild ran on that
        closed margin so its edge effects stay outside the cells."""
        if p.cells is None or not p.out_path.exists():
            return
        from .split import _from_manifold, _to_manifold
        import manifold3d as m3d
        ts = self.s["tiling.tile_size"]
        kx0, kx1, ky0, ky1 = p.cells
        m = trimesh.load(p.out_path, force="mesh")
        lo = np.array([kx0 * ts, ky0 * ts, m.bounds[0][2] - 1.0])
        hi = np.array([(kx1 + 1) * ts, (ky1 + 1) * ts, m.bounds[1][2] + 1.0])
        try:
            man = _to_manifold(m)
            if man.status().name != "NoError":
                raise ValueError(man.status().name)
            box = m3d.Manifold.cube(tuple(hi - lo)).translate(tuple(lo))
            out = _from_manifold(man ^ box)
        except Exception as e:
            self.log(f"  (cut to the detail area with plane slices: {e})")
            out = m
            for ax, v, sgn in ((0, lo[0], 1), (0, hi[0], -1), (1, lo[1], 1), (1, hi[1], -1)):
                n = np.zeros(3); n[ax] = sgn
                o = np.zeros(3); o[ax] = v
                out = out.slice_plane(o, n, cap=True)
        out.export(p.out_path)
        self.log(f"  {p.name + ' ' if p.name else ''}detail cut to x {lo[0]:g}..{hi[0]:g}, "
                 f"y {lo[1]:g}..{hi[1]:g} mm: {len(out.faces):,} faces")

    def _tile(self, p: Part, required: bool = True) -> None:
        s = self.s
        self._enter("tiling", p)
        p.work.mkdir(parents=True, exist_ok=True)
        for d in (p.proc_dir, p.red_dir, p.occ_dir):
            d.mkdir(exist_ok=True)
        height = float(p.mesh.extents[2])
        overlap, p.pad = tiling.auto_overlap_pad(height, s["voxel.draft_angle_deg"],
                                                 s["voxel.voxel_size"], s["tiling.overlap_safety"],
                                                 s["voxel.smooth_sigma_xy"])
        self.log(f"Bounds {np.round(p.mesh.bounds, 3).tolist()}  height={height:.2f}mm  "
                 f"overlap={overlap:.1f}mm  pad={p.pad}vx")
        p.tiles = tiling.make_tiles(p.mesh, s["tiling.tile_size"], overlap, p.tiles_dir,
                                    progress=lambda i, n: (self._check(), self._report(i / n)),
                                    cells=p.cells)
        self.log(f"{len(p.tiles)} tiles" + (" in the detail area" if p.cells else ""))
        if not p.tiles:
            if required:
                raise PipelineError("mesh produced no tiles")
            self.log(f"  the detail area misses the {p.name or 'part'}"
                     + (" half - skipped" if p.name else ""))

    @staticmethod
    def _shared_label(stage: str, parts: list[Part]) -> str | None:
        named = [p.name for p in parts if p.name]
        return f"{stage} ({' + '.join(named)})" if len(named) > 1 else None

    @staticmethod
    def _key_text(key) -> str:
        name, tid = key
        return f"{name} {tid}" if name else str(tid)

    def _draft(self, parts: list[Part], stage: str,
               ridges: dict[str, Path] | None = None) -> None:
        """Draft every tile of every part through one worker queue, so no worker idles
        while another part still has tiles waiting."""
        s = self.s
        self._enter("draft", parts[0], self._shared_label("draft", parts))
        jobs = []
        for p in parts:
            ridge = (ridges or {}).get(p.name)
            for t in p.tiles:
                out = p.proc_dir / t.path.name
                occ = p.occ_dir / f"{t.path.stem}.npz"
                if self.job.resume and stage != "A" and out.exists():
                    continue
                cmd = module_cmd("splitmold.core.voxel_draft", t.path, out,
                                 "--settings", self.settings_file, "--pad", p.pad,
                                 "--floor-z", repr(p.floor_z), "--stage", stage)
                if p.recess_void and stage in ("all", "A"):
                    cmd += [f"--recess-void={p.recess_void}"]
                if p.cut_floor:
                    cmd += ["--cut-floor"]
                if stage == "A":
                    cmd += [f"--occ={occ}",
                            f"--footprint={p.occ_dir / (t.path.stem + '_foot.npz')}"]
                elif stage == "B":
                    cmd += [f"--occ={occ}"]
                    if ridge:
                        cmd += [f"--ridge={ridge}"]
                jobs.append(((p.name, t.id), cmd))
        failed, empty = [], []

        def on_done(r, i, n):
            if r.returncode == EXIT_EMPTY:
                empty.append(r.key)
            elif r.returncode != 0:
                failed.append(r.key)
                self.log(f"  tile {self._key_text(r.key)} FAILED:\n{r.tail}")
            self._report(i / n)
        self.runner.run_many(jobs, s["tiling.max_workers"], on_done)
        self._check()
        for p in parts:
            pe = sorted(tid for name, tid in empty if name == p.name)
            pf = [k for k in failed if k[0] == p.name]
            where = f" in the {p.name} half" if p.name else ""
            if pe:
                self.log(f"  {len(pe)} tiles{where} were empty: {pe}")
            if pf:
                self.log(f"WARNING: {len(pf)} tiles{where} failed - output may have gaps")
            if stage != "A" and not list(p.proc_dir.glob("tile_*.stl")):
                raise PipelineError(f"no tiles{where} were drafted successfully")

    def _partition(self) -> bool:
        return self.s["combine.method"] == "partition"

    def _reduce(self, parts: list[Part]) -> None:
        """Merge coplanar faces in every drafted tile of every part (one shared queue)."""
        s = self.s
        self._enter("reduce", parts[0], self._shared_label("reduce", parts))
        for p in parts:
            p.combine_in = p.proc_dir
        if not s["reduce.enabled"] or self._partition():
            # partition combine needs the tiles' identical seam triangles, which reduce
            # would retriangulate; it does not need fewer faces either
            return
        jobs, processed = [], {}
        for p in parts:
            processed[p.name] = sorted(p.proc_dir.glob("tile_*.stl"))
            for f in processed[p.name]:
                out = p.red_dir / f.name
                if self.job.resume and out.exists():
                    continue
                jobs.append(((p.name, f.name), module_cmd(
                    "splitmold.core.reduce", f, out, "--quiet",
                    "--passes", s["reduce.passes"], "--dist-tol", s["reduce.dist_tol"],
                    "--batch-size", s["reduce.batch_size"])))

        def on_reduce(r, i, n):
            if r.returncode != 0:
                self.log(f"  reduce {self._key_text(r.key)} failed - using unreduced tile\n{r.tail}")
            self._report(i / n)
        self.runner.run_many(jobs, s["tiling.max_workers"], on_reduce)
        self._check()
        for p in parts:
            for f in processed[p.name]:
                if not (p.red_dir / f.name).exists():
                    shutil.copyfile(f, p.red_dir / f.name)
            p.combine_in = p.red_dir

    def _finish(self, p: Part, split: bool = False) -> None:
        s = self.s
        combine_in = p.combine_in

        self._enter("combine", p)
        combined = p.work / "combined.stl"
        cmd = module_cmd("splitmold.core.combine", "--settings", self.settings_file,
                         "--tiles-dir", combine_in, "--out", combined)
        cores = p.tiles_dir / "cores.json"
        if self._partition() and cores.exists():
            cmd += [f"--cores={cores}"]
        if s["paths.keep_intermediates"]:
            cmd += [f"--debug-dir={p.work / 'debug_combine'}"]
        r = self.runner.run(cmd)
        if r.returncode != 0 or not combined.exists():
            raise PipelineError(f"combine failed:\n{r.tail}")
        # divots go in now, sharp: the rebuild's smoothing rounds their rims
        late_divots = not self._cut_divots_into(combined, p.name if split else "")

        self._enter("rebuild", p)
        p.out_path.parent.mkdir(parents=True, exist_ok=True)
        if s["reconstruct.enabled"]:
            py = s["paths.rebuild_python"] or None
            r = self.runner.run(module_cmd("splitmold.core.rebuild", combined, p.out_path,
                                           "--settings", self.settings_file, python=py))
            if r.returncode != 0 or not p.out_path.exists():
                raise PipelineError(f"rebuild failed:\n{r.tail}")
        else:
            shutil.copyfile(combined, p.out_path)
        self._report(1.0)

        if late_divots:
            # the combined mesh couldn't be cut: cut the rebuilt one instead (sharp rims)
            self.log("  cutting the divots into the rebuilt pattern instead")
            self._cut_divots_into(p.out_path, p.name if split else "")
        if split:
            self._enter("pins", p)
            self._finish_half(p)
            self._crop_to_cells(p)
            self._report(1.0)
            return
        if p.cut_floor:
            # The rebuild smooths the base edge and can sag a little below the floor:
            # trim it so the pattern sits exactly flat on the floor.
            from .split import trim_below_z0
            m = trimesh.load(p.out_path, force="mesh")
            sag = p.floor_z - float(m.bounds[0][2])
            m = trim_below_z0(m, log=self.log, z=p.floor_z)
            m.export(p.out_path)
            self.log(f"  base trimmed flat at z={p.floor_z:.3f} (was {sag:.2f}mm below); "
                     f"{len(m.faces):,} faces, watertight={m.is_watertight}")
        if s["screws.enabled"]:
            m = self._apply_screws(trimesh.load(p.out_path, force="mesh"), "")
            m.export(p.out_path)
        self._crop_to_cells(p)

    def _finish_half(self, p: Part) -> None:
        """Trim the parting face flat and apply pins."""
        from .split import trim_below_z0
        s = self.s
        m = trimesh.load(p.out_path, force="mesh")
        m = trim_below_z0(m, log=self.log)
        pins = self._in_region(self.job.extras.get("pins"))   # detail preview: its cells only
        if s["pins.enabled"] and pins:
            from .features import apply_features, make_feature
            feature = make_feature(s.section("pins"))
            m = apply_features(m, feature, pins, p.name, log=self.log)
        elif s["pins.enabled"] and self.region() is None:
            self.log("  no pin positions set - halves exported without pins")
        m = self._apply_screws(m, p.name)
        m.export(p.out_path)
        self.log(f"  {p.name} half: {len(m.faces):,} faces, watertight={m.is_watertight}")
