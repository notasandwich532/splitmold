"""Locating pins on the parting face: auto placement plus manual add / drag / delete."""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from ...project import PinSpec
from .. import theme
from .base import Tool

INPUT = "input"


class PinsTool(Tool):
    key = "pins"
    label = "Locating pins"
    modes = ("split",)
    hint = ("Click the parting plane: add pin  |  Drag a pin: move  |  Ctrl+click: delete  |  "
            "Right-drag orbit  |  Esc: done")

    def __init__(self, app):
        super().__init__(app)
        self._foot = None
        self._foot_key = None
        self._drag = -1

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section("Locating pins", parent, default_open=True) as (h, body):
            self.header = h
            self.app.binder.build_fields(body, ["pins.enabled", "pins.type", "pins.count",
                                             "pins.diameter", "pins.depth", "pins.clearance",
                                             "pins.chamfer", "pins.edge_margin"])
            with dpg.group(horizontal=True):
                dpg.add_button(label="Auto place", width=110, callback=self.cmd_auto)
                self.btn = dpg.add_button(label="Edit pins", width=110,
                                          callback=lambda: self.app.set_active_tool(
                                              None if self.active else self))
                dpg.add_button(label="Clear", width=-1, callback=self.cmd_clear)
            dpg.add_text("No pins placed: they are auto-placed when the pattern is generated.",
                         tag="pins_auto_note", color=theme.TEXT_DIM, wrap=360)
            self.list = dpg.add_group()

    @property
    def pins(self) -> list[PinSpec]:
        return self.app.project.pins

    def feature(self):
        from ...core.features import make_feature
        try:
            return make_feature(self.app.settings.section("pins"))
        except ValueError:
            return None

    # ------------------------------------------------------------------ footprint
    def footprint(self):
        app = self.app
        if app.mesh is None:
            return None
        key = app._om_key if app.oriented_mesh() is not None else None
        if key != self._foot_key:
            from ...core.features.placement import section_footprint
            self._foot = section_footprint(app.oriented_mesh())
            self._foot_key = key
        return self._foot

    def min_clearance(self) -> float:
        f = self.feature()
        return self.app.settings["pins.edge_margin"] + (f.footprint_radius if f else 0.0)

    def pin_ok(self, p: PinSpec) -> bool:
        from ...core.features.placement import clearance_at
        foot = self.footprint()
        return foot is not None and clearance_at(foot, p.x, p.y) >= self.min_clearance() - foot.pitch

    # ------------------------------------------------------------------ commands
    def cmd_auto(self, *_):
        from ...core.features.placement import auto_place
        foot = self.footprint()
        if foot is None:
            self.app.log("Auto place: the parting plane does not cut the part")
            return
        pts = auto_place(foot, self.app.settings["pins.count"], self.min_clearance())
        manual = [p for p in self.pins if not p.auto]
        self.pins[:] = manual + [PinSpec(x, y, True) for x, y in pts]
        if len(pts) < self.app.settings["pins.count"]:
            self.app.log(f"WARNING: only room for {len(pts)} pins with the current edge margin")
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
            layer.alpha = 0.35          # x-ray so the plane and pins are visible
        self.app.viewport.dirty = True

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn, 0)
        dpg.configure_item(self.btn, label="Edit pins")
        layer = self.app.viewport.renderer.layers.get(INPUT)
        if layer:
            layer.alpha = 1.0
        self.app.viewport.dirty = True

    def _plane_point(self, vp, x, y):
        o, d = vp.ray(x, y)
        if abs(d[2]) < 1e-9:
            return None
        t = -o[2] / d[2]
        if t <= 0:
            return None
        return o + t * d

    def _nearest(self, p, vp) -> int:
        if not self.pins:
            return -1
        f = self.feature()
        r = max((f.footprint_radius if f else 2.0) * 1.3,
                1e-3 * vp.camera.distance * 12)
        d = [np.hypot(q.x - p[0], q.y - p[1]) for q in self.pins]
        i = int(np.argmin(d))
        return i if d[i] <= r else -1

    def on_press(self, vp, x, y, mods):
        if not self.app.settings["split.enabled"]:
            self.app.log("Enable Split pattern first - pins go on the parting plane")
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

    # -- grabber: pins can be dragged any time they are shown, without Edit pins -------
    def _visible(self) -> bool:
        app = self.app
        return (app.mesh is not None and app.settings["split.enabled"]
                and app.settings["pins.enabled"] and bool(self.pins)
                and (app.view_mode == "input" or not app.results))

    def pin_at(self, vp, x, y) -> int:
        """Index of the pin drawn under pixel (x, y), or -1. Measured on screen, so a pin
        can be picked wherever it shows, whatever the angle of the view."""
        if not self._visible():
            return -1
        f = self.feature()
        rad = f.footprint_radius if f else 2.0
        w, h = vp.renderer.w, vp.renderer.h
        best, best_d = -1, float("inf")
        for i, p in enumerate(self.pins):
            c = vp.camera.project((p.x, p.y, 0.0), w, h)
            if c is None:
                continue
            # the circle's size on screen: the farthest of four points on its rim
            rim = [vp.camera.project((p.x + dx, p.y + dy, 0.0), w, h)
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
        """{pin index: [(half, thickness), ...]} for holes that would break through."""
        app = self.app
        f = self.feature()
        if app.mesh is None or f is None or not self.pins:
            return {}
        from ...core.features.placement import break_through
        out: dict[int, list[tuple[str, float]]] = {}
        for k, half, th in break_through(app.oriented_mesh(), [(p.x, p.y) for p in self.pins], f,
                                         app.settings["voxel.draft_angle_deg"]):
            out.setdefault(k, []).append((half, th))
        return out

    def refresh(self):
        self._through = self.through_problems() if self.app.settings["split.enabled"] else {}
        self.rebuild_list()
        self.update_overlays()

    def rebuild_list(self):
        dpg.delete_item(self.list, children_only=True)
        dpg.configure_item("pins_auto_note", show=not self.pins)
        f = self.feature()
        through = getattr(self, "_through", {})
        for i, p in enumerate(self.pins):
            problems = []
            if not self.pin_ok(p):
                problems.append("too close to edge")
            for half, th in through.get(i, []):
                problems.append(f"breaks through {half} half ({th:.1f}mm thick, "
                                f"hole {f.depth:.1f}mm)" if f else f"breaks through {half} half")
            ok = not problems
            with dpg.group(parent=self.list):
                with dpg.group(horizontal=True):
                    dpg.add_text(f"Pin {i + 1}", color=theme.ACCENT if ok else theme.ERR)
                    dpg.add_text(f"x {p.x:7.2f}   y {p.y:7.2f}",
                                 color=theme.TEXT_DIM if ok else theme.ERR)
                    dpg.add_button(label="x", user_data=i,
                                   callback=lambda s, a, u: self._delete(u))
                for msg in problems:
                    dpg.add_text("   " + msg, color=theme.ERR, wrap=360)

    def _delete(self, i):
        del self.pins[i]
        self.refresh()

    BODY_LAYERS = ("pins_body_ok", "pins_body_bad")

    @staticmethod
    def _body(f, x: float, y: float):
        """The feature's real solids at one pin, in the oriented (parting z = 0) frame:
        what is cut from / added to the top half above the plane, and the bottom half's
        (built in its own turned-over frame) below it. None if it cannot be built."""
        try:
            from ...core.split import _from_manifold
            parts = []
            for half, sign in (("top", 1.0), ("bottom", -1.0)):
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
        show = app.mesh is not None and app.settings["split.enabled"] and \
            app.settings["pins.enabled"] and bool(self.pins)
        if not show:
            for name in ("pins_ok", "pins_bad") + self.BODY_LAYERS:
                r.remove(name)
            app.viewport.dirty = True
            return
        f = self.feature()
        rad = f.footprint_radius if f else 2.0
        ang = np.linspace(0, 2 * np.pi, 33)
        ok, bad = [], []
        body_ok, body_bad = [], []
        through = getattr(self, "_through", {})
        for i, p in enumerate(self.pins):
            circ = np.column_stack([p.x + rad * np.cos(ang), p.y + rad * np.sin(ang),
                                    np.zeros_like(ang)])
            segs = np.stack([circ[:-1], circ[1:]], axis=1).reshape(-1, 3)
            cross = np.array([[p.x - rad, p.y, 0], [p.x + rad, p.y, 0],
                              [p.x, p.y - rad, 0], [p.x, p.y + rad, 0]])
            good = self.pin_ok(p) and i not in through
            (ok if good else bad).append(np.vstack([segs, cross]))
            body = self._body(f, p.x, p.y) if f else None
            if body is not None:
                (body_ok if good else body_bad).append(body)
        for name, items, col in (("pins_ok", ok, (0.35, 0.95, 0.5, 1.0)),
                                 ("pins_bad", bad, (1.0, 0.3, 0.25, 1.0))):
            if items:
                r.set_overlay(name, np.vstack(items), "lines", col, depth_test=False)
            else:
                r.remove(name)
        # the solid hole bodies: hidden inside an opaque part, so one that pokes out of
        # the surface shows where a hole would break through; with Edit pins (x-ray) all
        # of them show
        import trimesh
        for name, items, col in (("pins_body_ok", body_ok, (0.30, 0.80, 0.45)),
                                 ("pins_body_bad", body_bad, (0.95, 0.30, 0.25))):
            if items:
                m = trimesh.util.concatenate(items)
                r.set_mesh(name, m.vertices, m.faces, color=col, pickable=False)
            else:
                r.remove(name)
        show_input = app.view_mode == "input" or not app.results
        for name in ("pins_ok", "pins_bad"):
            if name in r.overlays:
                r.overlays[name].visible = show_input
        for name in self.BODY_LAYERS:
            if name in r.layers:
                r.layers[name].visible = show_input
        app.viewport.dirty = True

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self._foot_key = None
        self.sync()

    def sync(self):
        if not self.app.settings["split.enabled"] and self.active:
            self.app.set_active_tool(None)      # panel is hidden for one-piece patterns
        self.refresh()

    def on_orientation_changed(self):
        self.update_overlays()

    def on_settings_changed(self, key):
        if key.startswith("pins.") or key in ("split.enabled", "*"):
            self.sync()

    def preflight(self, job) -> list[str]:
        """Problems to confirm before generating (shown in a dialog by the app)."""
        s = job.settings
        if not (s["split.enabled"] and s["pins.enabled"]):
            return []
        if not self.pins:
            # place them now (as the pipeline would) so they can be checked and seen
            self.cmd_auto()
            if self.pins:
                self.app.log(f"Auto-placed {len(self.pins)} pin(s) for this run")
                job.extras["pins"] = [(p.x, p.y) for p in self.pins]
        self.refresh()
        f = self.feature()
        lines = []
        for i, problems in sorted(getattr(self, "_through", {}).items()):
            p = self.pins[i]
            for half, th in problems:
                what = "goes right through" if th <= (f.depth if f else 0) else \
                    "leaves under 0.5mm of material on"
                lines.append(f"Pin {i + 1} at ({p.x:.1f}, {p.y:.1f}): the {f.depth:.1f}mm hole "
                             f"{what} the {half} half - it is only {th:.1f}mm thick there.")
        edge = [i + 1 for i, p in enumerate(self.pins) if not self.pin_ok(p)]
        if edge:
            lines.append(f"Pin(s) {edge} are closer to the edge than the edge margin.")
        return lines

    def contribute_job(self, job):
        s = job.settings
        if s["split.enabled"] and s["pins.enabled"] and self.pins:
            job.extras["pins"] = [(p.x, p.y) for p in self.pins]
        return True
