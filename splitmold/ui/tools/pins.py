"""Holes placed on the face a pattern is drawn from: locating pins (split patterns) and
screw holes to lift the pattern out (both pattern types). Auto placement plus manual
add / drag / delete; the two share everything but their settings and placement."""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from ...project import PinSpec
from .. import theme
from .base import Tool

INPUT = "input"


class PlaneHolesTool(Tool):
    """Points on the parting plane (z = 0) of a split pattern, or on the base of a
    one-piece one, each the site of a feature cut into the pattern."""
    section = ""                  # settings section and Project attribute
    item = "point"                # what one is called in messages
    title = "Point"               # ... and in the list
    edit_label = "Edit"
    fields: tuple[str, ...] = ()
    auto_note = ""
    split_only = False
    ok_color = (0.35, 0.95, 0.5, 1.0)
    body_color = (0.30, 0.80, 0.45)

    def __init__(self, app):
        super().__init__(app)
        self._foot = None
        self._foot_key = None
        self._drag = -1
        self._through = {}

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section(self.label, parent, default_open=True) as (h, body):
            self.header = h
            self.app.binder.build_fields(body, list(self.fields))
            with dpg.group(horizontal=True):
                dpg.add_button(label="Auto place", width=110, callback=self.cmd_auto)
                self.btn = dpg.add_button(label=self.edit_label, width=130,
                                          callback=lambda: self.app.set_active_tool(
                                              None if self.active else self))
                dpg.add_button(label="Clear", width=-1, callback=self.cmd_clear)
            self.note = dpg.add_text(self.auto_note, color=theme.TEXT_DIM, wrap=360)
            self.list = dpg.add_group()

    @property
    def pins(self) -> list[PinSpec]:
        return getattr(self.app.project, self.section)

    def setting(self, name: str):
        return self.app.settings[f"{self.section}.{name}"]

    def feature(self):
        raise NotImplementedError

    def applies(self) -> bool:
        """The feature is on for the current pattern type."""
        s = self.app.settings
        return bool(s[f"{self.section}.enabled"] and (s["split.enabled"] or not self.split_only))

    def plane_z(self) -> float:
        """Height of the face the holes go in: the parting plane, or the base."""
        if self.app.settings["split.enabled"]:
            return 0.0
        b = self.app.oriented_bounds()
        return float(b[0][2]) if b is not None else 0.0

    def halves(self) -> tuple[str, ...]:
        return ("top", "bottom") if self.app.settings["split.enabled"] else ("top",)

    # ------------------------------------------------------------------ footprint
    def footprint_key(self):
        return self.app._om_key

    def make_footprint(self, mesh):
        from ...core.features.placement import section_footprint
        return section_footprint(mesh)

    def footprint(self):
        app = self.app
        if app.mesh is None or app.oriented_mesh() is None:
            return None
        key = self.footprint_key()
        if key != self._foot_key:
            self._foot = self.make_footprint(app.oriented_mesh())
            self._foot_key = key
        return self._foot

    def min_clearance(self) -> float:
        f = self.feature()
        return self.setting("edge_margin") + (f.footprint_radius if f else 0.0)

    def pin_ok(self, p: PinSpec) -> bool:
        from ...core.features.placement import clearance_at
        foot = self.footprint()
        return foot is not None and clearance_at(foot, p.x, p.y) >= self.min_clearance() - foot.pitch

    def other_problems(self, p: PinSpec) -> list[str]:
        return []

    # ------------------------------------------------------------------ commands
    def place(self, foot, count: int) -> list[tuple[float, float]]:
        from ...core.features.placement import auto_place
        return auto_place(foot, count, self.min_clearance())

    def cmd_auto(self, *_):
        foot = self.footprint()
        if foot is None:
            self.app.log(f"Auto place: the parting plane does not cut the part")
            return
        count = self.setting("count")
        pts = self.place(foot, count)
        manual = [p for p in self.pins if not p.auto]
        self.pins[:] = manual + [PinSpec(x, y, True) for x, y in pts]
        if len(pts) < count:
            self.app.log(f"WARNING: only room for {len(pts)} {self.item}s with the current "
                         f"edge margin")
        self.refresh()

    def cmd_clear(self, *_):
        self.pins.clear()
        self.refresh()

    # ------------------------------------------------------------------ viewport
    def activate(self):
        super().activate()
        dpg.bind_item_theme(self.btn, self.app.themes["active_tool"])
        dpg.configure_item(self.btn, label="Done")
        layer = self.app.viewport.renderer.layers.get(INPUT)
        if layer:
            layer.alpha = 0.35          # x-ray so the plane and holes are visible
        self.app.viewport.dirty = True

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn, 0)
        dpg.configure_item(self.btn, label=self.edit_label)
        layer = self.app.viewport.renderer.layers.get(INPUT)
        if layer:
            layer.alpha = 1.0
        self.app.viewport.dirty = True

    def _plane_point(self, vp, x, y):
        o, d = vp.ray(x, y)
        if abs(d[2]) < 1e-9:
            return None
        t = (self.plane_z() - o[2]) / d[2]
        if t <= 0:
            return None
        return o + t * d

    def _radius(self) -> float:
        f = self.feature()
        return f.footprint_radius if f else 2.0

    def _nearest(self, p, vp) -> int:
        if not self.pins:
            return -1
        r = max(self._radius() * 1.3, 1e-3 * vp.camera.distance * 12)
        d = [np.hypot(q.x - p[0], q.y - p[1]) for q in self.pins]
        i = int(np.argmin(d))
        return i if d[i] <= r else -1

    def on_press(self, vp, x, y, mods):
        if self.split_only and not self.app.settings["split.enabled"]:
            self.app.log(f"Enable Split pattern first - {self.item}s go on the parting plane")
            return False
        p = self._plane_point(vp, x, y)
        if p is None:
            return False
        i = self._nearest(p, vp)
        if mods["ctrl"]:
            if i >= 0:
                del self.pins[i]
                self.refresh()
            return True
        if i < 0:
            self.pins.append(PinSpec(float(p[0]), float(p[1]), False))
            i = len(self.pins) - 1
        self._drag = i
        self.refresh()
        return True

    # -- grabber: they can be dragged any time they are shown, without Edit ---------
    def _visible(self) -> bool:
        app = self.app
        return (app.mesh is not None and self.applies() and bool(self.pins)
                and (app.view_mode == "input" or not app.results))

    def pin_at(self, vp, x, y) -> int:
        """Index of the point drawn under pixel (x, y), or -1. Measured on screen, so
        one can be picked wherever it shows, whatever the angle of the view."""
        if not self._visible():
            return -1
        rad, z = self._radius(), self.plane_z()
        w, h = vp.renderer.w, vp.renderer.h
        best, best_d = -1, float("inf")
        for i, p in enumerate(self.pins):
            c = vp.camera.project((p.x, p.y, z), w, h)
            if c is None:
                continue
            # the circle's size on screen: the farthest of four points on its rim
            rim = [vp.camera.project((p.x + dx, p.y + dy, z), w, h)
                   for dx, dy in ((rad, 0), (-rad, 0), (0, rad), (0, -rad))]
            r_px = max([np.hypot(q[0] - c[0], q[1] - c[1]) for q in rim if q] or [0.0])
            d = float(np.hypot(x - c[0], y - c[1]))
            if d <= max(r_px, 10.0) and d < best_d:
                best, best_d = i, d
        return best

    def grab(self, vp, x, y, mods) -> bool:
        i = self.pin_at(vp, x, y)
        if i < 0:
            return False
        self._drag = i
        return True

    def hover(self, vp, x, y, mods) -> bool:
        return self.pin_at(vp, x, y) >= 0

    def on_drag(self, vp, x, y, mods):
        if self._drag < 0:
            return
        p = self._plane_point(vp, x, y)
        if p is not None:
            pin = self.pins[self._drag]
            pin.x, pin.y, pin.auto = float(p[0]), float(p[1]), False
            self.update_overlays()

    def on_release(self, vp, x, y, mods):
        self._drag = -1
        self.refresh()

    # ------------------------------------------------------------------ display
    def through_problems(self) -> dict[int, list[tuple[str, float]]]:
        """{index: [(half, thickness), ...]} for holes that would break through."""
        app = self.app
        f = self.feature()
        if app.mesh is None or f is None or not self.pins:
            return {}
        from ...core.features.placement import break_through
        out: dict[int, list[tuple[str, float]]] = {}
        for k, half, th in break_through(app.oriented_mesh(), [(p.x, p.y) for p in self.pins], f,
                                         app.settings["voxel.draft_angle_deg"],
                                         z0=self.plane_z(), halves=self.halves()):
            out.setdefault(k, []).append((half, th))
        return out

    def where(self, half: str) -> str:
        return f"{half} half" if self.app.settings["split.enabled"] else "pattern"

    def refresh(self):
        self._through = self.through_problems() if self.applies() else {}
        self.rebuild_list()
        self.update_overlays()

    def rebuild_list(self):
        dpg.delete_item(self.list, children_only=True)
        dpg.configure_item(self.note, show=not self.pins)
        f = self.feature()
        for i, p in enumerate(self.pins):
            problems = []
            if not self.pin_ok(p):
                problems.append("too close to edge")
            for half, th in self._through.get(i, []):
                problems.append(f"breaks through the {self.where(half)} ({th:.1f}mm thick, "
                                f"hole {f.depth:.1f}mm)" if f else
                                f"breaks through the {self.where(half)}")
            problems += self.other_problems(p)
            ok = not problems
            with dpg.group(parent=self.list):
                with dpg.group(horizontal=True):
                    dpg.add_text(f"{self.title} {i + 1}", color=theme.ACCENT if ok else theme.ERR)
                    dpg.add_text(f"x {p.x:7.2f}   y {p.y:7.2f}",
                                 color=theme.TEXT_DIM if ok else theme.ERR)
                    dpg.add_button(label="x", user_data=i,
                                   callback=lambda s, a, u: self._delete(u))
                for msg in problems:
                    dpg.add_text("   " + msg, color=theme.ERR, wrap=360)

    def _delete(self, i):
        del self.pins[i]
        self.refresh()

    @property
    def layer_names(self) -> tuple[str, str, str, str]:
        s = self.section
        return f"{s}_ok", f"{s}_bad", f"{s}_body_ok", f"{s}_body_bad"

    def _body(self, f, x: float, y: float):
        """The feature's real solids at one point, in the oriented frame: what is cut
        from / added to the top half above the plane, and the bottom half's (built in
        its own turned-over frame) below it; for a one-piece pattern, what is cut into
        it above its base. None if it cannot be built."""
        try:
            from ...core.split import _from_manifold
            split = self.app.settings["split.enabled"]
            z0 = self.plane_z()
            parts = []
            for half in self.halves():
                sign = 1.0 if half == "top" else -1.0
                geo = f.build(float(x), float(y * sign), half)
                for solid in (geo.subtract, geo.add):
                    if solid is None:
                        continue
                    m = _from_manifold(solid.trim_by_plane((0.0, 0.0, 1.0), 0.0))
                    if not len(m.faces):
                        continue
                    if half == "bottom":            # its frame is (x, -y, -z)
                        m.vertices = m.vertices * [1.0, -1.0, -1.0]
                        m.faces = m.faces[:, ::-1]
                    if not split:
                        m.vertices = m.vertices + [0.0, 0.0, z0]
                    parts.append(m)
            if not parts:
                return None
            import trimesh
            return trimesh.util.concatenate(parts)
        except Exception:
            return None

    def update_overlays(self):
        app = self.app
        r = app.viewport.renderer
        ok_name, bad_name, body_ok_name, body_bad_name = self.layer_names
        show = app.mesh is not None and self.applies() and bool(self.pins)
        if not show:
            for name in self.layer_names:
                r.remove(name)
            app.viewport.dirty = True
            return
        f = self.feature()
        rad, z = self._radius(), self.plane_z()
        ang = np.linspace(0, 2 * np.pi, 33)
        ok, bad = [], []
        body_ok, body_bad = [], []
        for i, p in enumerate(self.pins):
            circ = np.column_stack([p.x + rad * np.cos(ang), p.y + rad * np.sin(ang),
                                    np.full_like(ang, z)])
            segs = np.stack([circ[:-1], circ[1:]], axis=1).reshape(-1, 3)
            cross = np.array([[p.x - rad, p.y, z], [p.x + rad, p.y, z],
                              [p.x, p.y - rad, z], [p.x, p.y + rad, z]])
            good = self.pin_ok(p) and i not in self._through and not self.other_problems(p)
            (ok if good else bad).append(np.vstack([segs, cross]))
            body = self._body(f, p.x, p.y) if f else None
            if body is not None:
                (body_ok if good else body_bad).append(body)
        for name, items, col in ((ok_name, ok, self.ok_color),
                                 (bad_name, bad, (1.0, 0.3, 0.25, 1.0))):
            if items:
                r.set_overlay(name, np.vstack(items), "lines", col, depth_test=False)
            else:
                r.remove(name)
        # the solid hole bodies: hidden inside an opaque part, so one that pokes out of
        # the surface shows where a hole would break through; with Edit (x-ray) all of
        # them show
        import trimesh
        for name, items, col in ((body_ok_name, body_ok, self.body_color),
                                 (body_bad_name, body_bad, (0.95, 0.30, 0.25))):
            if items:
                m = trimesh.util.concatenate(items)
                r.set_mesh(name, m.vertices, m.faces, color=col, pickable=False)
            else:
                r.remove(name)
        show_input = app.view_mode == "input" or not app.results
        for name in (ok_name, bad_name):
            if name in r.overlays:
                r.overlays[name].visible = show_input
        for name in (body_ok_name, body_bad_name):
            if name in r.layers:
                r.layers[name].visible = show_input
        app.viewport.dirty = True

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self._foot_key = None
        self.sync()

    def sync(self):
        if self.split_only and not self.app.settings["split.enabled"] and self.active:
            self.app.set_active_tool(None)      # panel is hidden for one-piece patterns
        self.refresh()

    def on_orientation_changed(self):
        self.update_overlays()

    def on_settings_changed(self, key):
        if key.startswith(self.section + ".") or key in ("split.enabled", "*"):
            self.sync()

    def preflight(self, job) -> list[str]:
        """Problems to confirm before generating (shown in a dialog by the app)."""
        if not self.applies():
            return []
        if not self.pins:
            # place them now (as the pipeline would) so they can be checked and seen
            self.cmd_auto()
            if self.pins:
                self.app.log(f"Auto-placed {len(self.pins)} {self.item}(s) for this run")
                job.extras[self.section] = [(p.x, p.y) for p in self.pins]
        self.refresh()
        f = self.feature()
        lines = []
        for i, problems in sorted(self._through.items()):
            p = self.pins[i]
            for half, th in problems:
                what = "goes right through" if th <= (f.depth if f else 0) else \
                    "leaves under 0.5mm of material on"
                lines.append(f"{self.title} {i + 1} at ({p.x:.1f}, {p.y:.1f}): the "
                             f"{f.depth:.1f}mm hole {what} the {self.where(half)} - it is only "
                             f"{th:.1f}mm thick there.")
        edge = [i + 1 for i, p in enumerate(self.pins) if not self.pin_ok(p)]
        if edge:
            lines.append(f"{self.title}(s) {edge} are closer to the edge than the edge margin.")
        for i, p in enumerate(self.pins):
            for msg in self.other_problems(p):
                lines.append(f"{self.title} {i + 1} at ({p.x:.1f}, {p.y:.1f}) {msg}.")
        return lines

    def contribute_job(self, job):
        if self.applies() and self.pins:
            job.extras[self.section] = [(p.x, p.y) for p in self.pins]
        return True


class PinsTool(PlaneHolesTool):
    key = "pins"
    label = "Locating pins"
    modes = ("split",)
    section = "pins"
    item = "pin"
    title = "Pin"
    edit_label = "Edit pins"
    split_only = True
    fields = ("pins.enabled", "pins.type", "pins.count", "pins.diameter", "pins.depth",
              "pins.clearance", "pins.chamfer", "pins.edge_margin")
    auto_note = "No pins placed: they are auto-placed when the pattern is generated."
    hint = ("Click the parting plane: add pin  |  Drag a pin: move  |  Ctrl+click: delete  |  "
            "Right-drag orbit  |  Esc: done")

    def feature(self):
        from ...core.features import make_feature
        try:
            return make_feature(self.app.settings.section("pins"))
        except ValueError:
            return None

    def refresh(self):
        super().refresh()
        # screw holes are checked against the pins: show any new overlap
        for t in self.app.tools:
            if isinstance(t, ScrewsTool):
                t.refresh()


class ScrewsTool(PlaneHolesTool):
    key = "screws"
    label = "Screw holes"
    section = "screws"
    item = "screw hole"
    title = "Screw"
    edit_label = "Edit screw holes"
    fields = ("screws.enabled", "screws.count", "screws.diameter", "screws.depth",
              "screws.chamfer", "screws.edge_margin", "screws.halves")
    auto_note = ("No screw holes placed: they are auto-placed when the pattern is generated, "
                 "near the centre of mass where the pattern is thick enough.")
    hint = ("Click the base / parting plane: add a screw hole  |  Drag one: move  |  "
            "Ctrl+click: delete  |  Right-drag orbit  |  Esc: done")
    ok_color = (0.35, 0.75, 1.0, 1.0)
    body_color = (0.30, 0.60, 0.95)

    def feature(self):
        from ...core.features.screws import ScrewHole
        return ScrewHole.from_settings(self.app.settings.section("screws"))

    def halves(self) -> tuple[str, ...]:
        from ...core.features.screws import screw_halves
        return screw_halves(self.app.settings)

    def _recess_faces(self):
        if not self.app.settings["recess.enabled"]:
            return None
        faces = self.app.project.recess_faces()
        return faces if len(faces) else None

    def footprint_key(self):
        faces = self._recess_faces()
        return (self.app._om_key, bool(self.app.settings["split.enabled"]),
                None if faces is None else faces.tobytes())

    def make_footprint(self, mesh):
        from ...core.features.placement import screw_footprint
        return screw_footprint(mesh, bool(self.app.settings["split.enabled"]),
                               self._recess_faces())[0]

    def _pin_tool(self):
        return next((t for t in self.app.tools if isinstance(t, PinsTool)), None)

    def _pins_in_use(self) -> list[tuple[float, float, float]]:
        """(x, y, r) of each locating pin on the same face, r = its footprint radius."""
        pt = self._pin_tool()
        if pt is None or not pt.applies():
            return []
        f = pt.feature()
        r = f.footprint_radius if f else 0.0
        return [(p.x, p.y, r) for p in pt.pins]

    def other_problems(self, p: PinSpec) -> list[str]:
        r = self._radius()
        for k, (x, y, pr) in enumerate(self._pins_in_use()):
            if np.hypot(p.x - x, p.y - y) < r + pr + 0.5:
                return [f"overlaps locating pin {k + 1}"]
        return []

    def place(self, foot, count: int) -> list[tuple[float, float]]:
        from ...core.features.placement import auto_place_screws
        f = self.feature()
        mesh = self.app.oriented_mesh()
        keep = [(x, y, pr + f.footprint_radius + 1.0) for x, y, pr in self._pins_in_use()]
        from ...core.features.screws import thin_warning
        pts, thickest = auto_place_screws(
            mesh, foot, count, self.min_clearance(), f.radius, f.depth, self.halves(),
            self.plane_z(), keep, target=mesh.center_mass[:2] if mesh.is_watertight else None)
        warn = thin_warning(thickest, f.depth) if pts else None
        if warn:
            self.app.log(warn)
        return pts

    def on_settings_changed(self, key):
        if key.startswith("recess.") or key.startswith("pins."):
            self.refresh()
        super().on_settings_changed(key)
