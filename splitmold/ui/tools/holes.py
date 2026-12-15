"""Holes to divots: pick round holes to fill in, leaving a divot at each open end."""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from ...project import HoleSpec
from .. import theme
from ..viewport.renderer import FLAG_HOLE
from .base import Tool

INPUT = "input"
OVERLAYS = ("divots_yes", "divots_no")


class HolesTool(Tool):
    key = "holes"
    label = "Holes to divots"
    hint = ("Click the inside wall of a round hole: fill it  |  Ctrl+click: remove  |  "
            "Right-drag orbit  |  Esc: done")

    def __init__(self, app):
        super().__init__(app)
        self._info: dict = {}       # cache: (frame key, faces) -> (hole, mouths) or error

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section("Holes to divots", parent, default_open=False) as (h, body):
            self.header = h
            dpg.add_text("Holes too small to cast are filled in. Each open end that faces "
                         "the pull direction gets a rounded divot instead, to start a "
                         "drill in the casting.", wrap=360, color=theme.TEXT_DIM)
            self.app.binder.build_fields(body, ["holes.divots", "holes.divot_depth"])
            with dpg.group(horizontal=True):
                self.btn = dpg.add_button(label="Select holes", width=170,
                                          callback=lambda: self.app.set_active_tool(
                                              None if self.active else self))
                dpg.add_button(label="Clear all", width=-1, callback=self.cmd_clear)
            self.list = dpg.add_group()
        self.rebuild_list()

    @property
    def holes(self) -> list[HoleSpec]:
        return self.app.project.holes

    # ------------------------------------------------------------------ geometry
    def _frame_key(self):
        app = self.app
        return getattr(app, "_om_key", None), bool(app.settings["split.enabled"])

    def info(self, spec: HoleSpec):
        """(hole, [(mouth, gets_divot)]) in the oriented frame, or an error string."""
        app = self.app
        om = app.oriented_mesh()
        if om is None:
            return "no mesh"
        key = (self._frame_key(), tuple(spec.faces[:4]), len(spec.faces))
        if key not in self._info:
            from ...core.holes import MAX_TILT_DEG, hole_ends
            try:
                hole, _, mouths = hole_ends(om, spec.faces)
            except Exception as e:                       # noqa: BLE001 (shown to the user)
                self._info[key] = str(e)
            else:
                split = app.settings["split.enabled"]
                rows = []
                for q in mouths:
                    up = (0.0, 0.0, -1.0) if split and q.point[2] < 0 else (0.0, 0.0, 1.0)
                    rows.append((q, q.tilt(up) <= MAX_TILT_DEG))
                self._info[key] = (hole, rows)
        return self._info[key]

    # ------------------------------------------------------------------ commands
    def cmd_clear(self, *_):
        self.holes.clear()
        self.refresh()

    def _delete(self, i):
        del self.holes[i]
        self.refresh()

    def _hole_with(self, face: int) -> int:
        for i, h in enumerate(self.holes):
            if face in h.faces:
                return i
        return -1

    # ------------------------------------------------------------------ viewport
    def activate(self):
        super().activate()
        dpg.bind_item_theme(self.btn, self.app.themes["active_tool"])
        dpg.configure_item(self.btn, label="Done selecting")

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn, 0)
        dpg.configure_item(self.btn, label="Select holes")

    def on_press(self, vp, x, y, mods):
        app = self.app
        if app.mesh is None:
            return False
        ids, _ = vp.pick(INPUT, x, y)
        if len(ids) == 0:
            return False                           # clicked background: orbit
        f = int(ids[0])
        i = self._hole_with(f)
        if mods["ctrl"]:
            if i >= 0:
                del self.holes[i]
                self.refresh()
            return True
        if i >= 0:
            app.log(f"Hole {i + 1} is already selected (ctrl+click removes it)")
            return True
        from ...core.holes import HoleError, select_hole
        try:
            faces = select_hole(app.mesh, f)
        except HoleError as e:
            app.log(f"Holes to divots: {e}")
            return True
        self.holes.append(HoleSpec(sorted(int(v) for v in faces)))
        self.refresh()
        info = self.info(self.holes[-1])
        if isinstance(info, tuple):
            hole, rows = info
            app.log(f"Hole {len(self.holes)}: {hole.diameter:.2f} mm across, "
                    f"{hole.length:.1f} mm long - {self._describe(rows)}")
        return True

    # ------------------------------------------------------------------ display
    def _describe(self, rows) -> str:
        n_div = sum(1 for _, ok in rows if ok) if self.app.settings["holes.divots"] else 0
        kind = {2: "through", 1: "blind"}.get(len(rows), "closed")
        return f"{kind}, filled" + (f", {n_div} divot{'s' if n_div != 1 else ''}"
                                    if n_div else ", no divot")

    def refresh(self):
        self.rebuild_list()
        self.update_overlays()
        self.app.update_face_flags()

    def rebuild_list(self):
        dpg.delete_item(self.list, children_only=True)
        if not self.holes:
            dpg.add_text("No holes selected", parent=self.list, color=theme.TEXT_DIM)
            return
        for i, spec in enumerate(self.holes):
            info = self.info(spec) if self.app.mesh is not None else "no mesh"
            with dpg.group(parent=self.list):
                with dpg.group(horizontal=True):
                    ok = isinstance(info, tuple)
                    dpg.add_text(f"Hole {i + 1}", color=theme.ACCENT if ok else theme.ERR)
                    if ok:
                        hole, rows = info
                        dpg.add_text(f"{hole.diameter:.2f} mm  {self._describe(rows)}",
                                     color=theme.TEXT_DIM)
                    dpg.add_button(label="x", user_data=i,
                                   callback=lambda s, a, u: self._delete(u))
                if not ok:
                    dpg.add_text(f"   {info}", color=theme.ERR, wrap=360)

    def face_flags(self, flags: np.ndarray) -> None:
        n = len(flags)
        for spec in self.holes:
            f = np.asarray(spec.faces, dtype=np.int64)
            flags[f[f < n]] |= FLAG_HOLE

    def update_overlays(self):
        """A ring at each open end: green where a divot goes, grey where it can't."""
        app = self.app
        r = app.viewport.renderer
        yes, no = [], []
        show = app.mesh is not None and (app.view_mode == "input" or not app.results)
        if show:
            divots = app.settings["holes.divots"]
            ang = np.linspace(0, 2 * np.pi, 33)
            for spec in self.holes:
                info = self.info(spec)
                if not isinstance(info, tuple):
                    continue
                for q, ok in info[1]:
                    a = np.cross(q.out, [1.0, 0, 0] if abs(q.out[0]) < 0.9 else [0, 1.0, 0])
                    a /= np.linalg.norm(a)
                    b = np.cross(q.out, a)
                    circ = (q.point + q.radius * (np.outer(np.cos(ang), a)
                                                  + np.outer(np.sin(ang), b)))
                    segs = np.stack([circ[:-1], circ[1:]], axis=1).reshape(-1, 3)
                    (yes if ok and divots else no).append(segs)
        for name, items, col in (("divots_yes", yes, (0.35, 0.95, 0.85, 1.0)),
                                 ("divots_no", no, (0.6, 0.6, 0.6, 1.0))):
            if items:
                r.set_overlay(name, np.vstack(items), "lines", col, depth_test=False)
            else:
                r.remove(name)
        app.viewport.dirty = True

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self._info.clear()
        self.refresh()

    def on_orientation_changed(self):
        self.update_overlays()
        self.rebuild_list()

    def on_settings_changed(self, key):
        if key.startswith("holes.") or key in ("split.enabled", "*"):
            self.refresh()

    def contribute_job(self, job):
        if self.holes:
            job.extras["holes"] = [list(h.faces) for h in self.holes]
        return True
