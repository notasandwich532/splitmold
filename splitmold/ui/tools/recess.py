"""Irregular parting line tool: select the underside recesses the parting line follows
(flood / brush / auto-detect). They stay open, and the drag sand fills them as
green-sand cores. (Internal names and setting keys still say "recess".)"""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from ...project import RecessGroup
from .. import theme
from ..viewport.renderer import FLAG_CANDIDATE, FLAG_HOVER, FLAG_SELECTED
from .base import Tool

INPUT = "input"


class RecessTool(Tool):
    key = "recess"
    label = "Irregular parting line"
    modes = ("single",)
    hint = ("Click a recess ceiling: new recess  |  Shift+click: add to selected  |  "
            "Ctrl+click: remove  |  Right-drag orbit  |  Esc: done")
    brush_hint = ("Left-drag: paint into selected recess  |  Ctrl+drag: erase  |  "
                  "Right-drag orbit  |  Esc: done")

    def __init__(self, app):
        super().__init__(app)
        self.labels: np.ndarray | None = None
        self.candidates: list[np.ndarray] = []
        self.hover: np.ndarray = np.empty(0, dtype=np.int64)
        self.current = -1                 # selected group index
        self.mode = "Flood"
        self.brush_px = 18
        self._label_key = None
        self._last_mouse = None

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section("Irregular parting line", parent) as (h, body):
            self.header = h
            dpg.add_text("Let the parting line follow selected underside recesses that open "
                         "to the floor: they stay open and the drag sand fills them as "
                         "green-sand cores, instead of the pattern filling them in.",
                         wrap=360, color=theme.TEXT_DIM)
            self.app.binder.build_fields(body, ["recess.enabled", "recess.draft_angle_deg",
                                             "recess.min_wall", "recess.flood_angle_deg"])
            with dpg.group(horizontal=True):
                self.btn = dpg.add_button(label="Select recesses", width=170,
                                          callback=self._toggle_active)
                dpg.add_button(label="Auto-detect", width=-1, callback=self.cmd_detect)
            with dpg.group(horizontal=True):
                dpg.add_radio_button(["Flood", "Brush"], horizontal=True, default_value="Flood",
                                     callback=lambda s, a: self._set_mode(a))
                dpg.add_slider_int(label="px", default_value=self.brush_px, min_value=3,
                                   max_value=80, width=110,
                                   callback=lambda s, a: setattr(self, "brush_px", a))
            with dpg.group(horizontal=True, show=False) as g:
                self.cand_group = g
                self.cand_text = dpg.add_text("", color=(190, 120, 255))
                dpg.add_button(label="Accept all", callback=self.cmd_accept_candidates)
                dpg.add_button(label="Dismiss", callback=self.cmd_dismiss_candidates)
            self.list = dpg.add_group()
            dpg.add_button(label="Clear all recesses", callback=self.cmd_clear)
        self.rebuild_list()

    def _toggle_active(self, *_):
        self.app.set_active_tool(None if self.active else self)

    def _set_mode(self, mode):
        self.mode = mode
        self.app.update_status()

    def activate(self):
        super().activate()
        self.hint = type(self).hint if self.mode == "Flood" else self.brush_hint
        dpg.bind_item_theme(self.btn, self.app.themes["active_tool"])
        dpg.configure_item(self.btn, label="Done selecting")
        if not self.app.settings["recess.enabled"]:
            self.app.settings["recess.enabled"] = True
            self.app.binder.refresh(["recess.enabled"])
            self.app.log("Irregular parting line enabled")
        self.ensure_labels()

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn, 0)
        dpg.configure_item(self.btn, label="Select recesses")
        self.hover = np.empty(0, dtype=np.int64)
        self.update_flags()

    # ------------------------------------------------------------------ list
    @property
    def groups(self) -> list[RecessGroup]:
        return self.app.project.recesses

    def rebuild_list(self):
        dpg.delete_item(self.list, children_only=True)
        if not self.groups:
            dpg.add_text("No recesses selected", parent=self.list, color=theme.TEXT_DIM)
        for i, g in enumerate(self.groups):
            with dpg.group(horizontal=True, parent=self.list):
                dpg.add_checkbox(default_value=g.enabled, user_data=i,
                                 callback=lambda s, a, u: self._set_enabled(u, a))
                sel = dpg.add_selectable(label=f"{g.name}", width=150,
                                         default_value=(i == self.current), user_data=i,
                                         callback=lambda s, a, u: self._select(u))
                dpg.add_text(f"{len(g.faces)} faces", color=theme.TEXT_DIM)
                dpg.add_button(label="x", user_data=i, callback=lambda s, a, u: self._delete(u))

    def _set_enabled(self, i, on):
        self.groups[i].enabled = on
        self.update_flags()

    def _select(self, i):
        self.current = i
        self.rebuild_list()

    def _delete(self, i):
        del self.groups[i]
        self.current = min(self.current, len(self.groups) - 1)
        self.rebuild_list()
        self.update_flags()

    def cmd_clear(self, *_):
        self.groups.clear()
        self.current = -1
        self.rebuild_list()
        self.update_flags()

    # ------------------------------------------------------------------ detection
    def ensure_labels(self):
        app = self.app
        if app.mesh is None:
            self.labels = None
            return
        T = app.project.transform()
        key = (id(app.mesh), T.tobytes(), app.settings["recess.flood_angle_deg"])
        if key == self._label_key:
            return
        b = app.oriented_bounds()
        from ...core.recess import downward_components
        self.labels = downward_components(app.mesh, T, app.settings["recess.flood_angle_deg"],
                                          z_floor=float(b[0][2]),
                                          floor_tol=max(1e-3, 1e-4 * float(app.mesh.scale)))
        self._label_key = key

    def cmd_detect(self, *_):
        app = self.app
        if app.mesh is None:
            return
        from ...core.recess import detect_recesses
        self.candidates = detect_recesses(app.mesh, app.project.transform(),
                                          app.settings["recess.flood_angle_deg"])
        taken = set(int(f) for g in self.groups for f in g.faces)
        self.candidates = [c for c in self.candidates if not taken.issuperset(c.tolist())]
        n = len(self.candidates)
        app.log(f"Auto-detect: {n} recess candidate(s)" + ("" if n else
                " - only recesses that open straight down to the base and are enclosed by the part are found"))
        dpg.set_value(self.cand_text, f"{n} candidate(s) shown in purple")
        dpg.configure_item(self.cand_group, show=n > 0)
        self.update_flags()

    def cmd_accept_candidates(self, *_):
        for c in self.candidates:
            self._new_group(c)
        self.cmd_dismiss_candidates()
        if not self.app.settings["recess.enabled"]:
            self.app.settings["recess.enabled"] = True
            self.app.binder.refresh(["recess.enabled"])

    def cmd_dismiss_candidates(self, *_):
        self.candidates = []
        dpg.configure_item(self.cand_group, show=False)
        self.rebuild_list()
        self.update_flags()

    # ------------------------------------------------------------------ editing
    def _new_group(self, faces: np.ndarray):
        n = 1 + max([0] + [int(g.name.split()[-1]) for g in self.groups
                           if g.name.startswith("Recess ") and g.name.split()[-1].isdigit()])
        self.groups.append(RecessGroup(f"Recess {n}", sorted(int(f) for f in faces)))
        self.current = len(self.groups) - 1

    def _add(self, faces: np.ndarray):
        if self.current < 0 or self.current >= len(self.groups):
            self._new_group(faces)
            return
        g = self.groups[self.current]
        g.faces = sorted(set(g.faces) | set(int(f) for f in faces))

    def _remove(self, faces: np.ndarray):
        rm = set(int(f) for f in faces)
        for g in self.groups:
            g.faces = [f for f in g.faces if f not in rm]
        self.groups[:] = [g for g in self.groups if g.faces]
        self.current = min(self.current, len(self.groups) - 1)

    def _flood_at(self, vp, x, y) -> np.ndarray | None:
        ids, _ = vp.pick(INPUT, x, y)
        if len(ids) == 0 or self.labels is None:
            return None
        lab = self.labels[ids[0]]
        if lab < 0:
            return np.empty(0, dtype=np.int64)
        return np.flatnonzero(self.labels == lab)

    def on_press(self, vp, x, y, mods):
        if self.app.mesh is None:
            return False
        if self.mode == "Brush":
            self._paint(vp, x, y, mods)
            return True
        faces = self._flood_at(vp, x, y)
        if faces is None:
            return False                       # clicked background: orbit
        if len(faces) == 0:
            self.app.log("That face does not point down - pick the ceiling of a recess "
                         "(or use the brush)")
            return True
        if mods["ctrl"]:
            self._remove(faces)
        elif mods["shift"]:
            self._add(faces)
        else:
            self._new_group(faces)
        self.candidates = [c for c in self.candidates if not np.isin(c, faces).all()]
        self.rebuild_list()
        self.update_flags()
        return True

    def _paint(self, vp, x, y, mods):
        ids, _ = vp.pick(INPUT, x, y, radius=self.brush_px)
        if len(ids) == 0:
            return
        if mods["ctrl"]:
            self._remove(ids)
        else:
            self._add(ids)
        self.update_flags()

    def on_drag(self, vp, x, y, mods):
        if self.mode == "Brush":
            self._paint(vp, x, y, mods)

    def on_release(self, vp, x, y, mods):
        self.rebuild_list()

    def on_hover(self, vp, x, y, mods):
        if self.mode != "Flood" or (x, y) == self._last_mouse:
            return
        self._last_mouse = (x, y)
        faces = self._flood_at(vp, x, y)
        faces = np.empty(0, dtype=np.int64) if faces is None else faces
        if len(faces) != len(self.hover) or not np.array_equal(faces, self.hover):
            self.hover = faces
            self.update_flags()

    # ------------------------------------------------------------------ display
    def update_flags(self):
        app = self.app
        if app.mesh is None:
            return
        flags = np.zeros(len(app.mesh.faces), dtype=np.uint8)
        for c in self.candidates:
            flags[c] |= FLAG_CANDIDATE
        for g in self.groups:
            if g.enabled and g.faces:
                flags[np.asarray(g.faces)] |= FLAG_SELECTED
        if len(self.hover):
            flags[self.hover] |= FLAG_HOVER
        app.viewport.renderer.set_flags(INPUT, flags if flags.any() else None)
        app.viewport.dirty = True

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self.candidates = []
        self.current = len(self.groups) - 1
        self._label_key = None
        dpg.configure_item(self.cand_group, show=False)
        self.rebuild_list()
        self.update_flags()

    def on_orientation_changed(self):
        if self.active:
            self.ensure_labels()

    def on_settings_changed(self, key):
        if key == "recess.flood_angle_deg":
            self._label_key = None
            if self.active:
                self.ensure_labels()
        if key == "split.enabled" and self.app.settings["split.enabled"] and self.active:
            self.app.set_active_tool(None)      # panel is hidden for split patterns

    def contribute_job(self, job):
        s = job.settings
        faces = self.app.project.recess_faces()
        if s["recess.enabled"] and len(faces) and not s["split.enabled"]:
            job.extras["recess_faces"] = faces
        return True
