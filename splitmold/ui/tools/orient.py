"""Orientation (pull direction) and split-pattern parting plane."""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from .. import theme
from .base import Tool

INPUT = "input"
DIRS = {"+Z": (0, 0, 1), "-Z": (0, 0, -1), "+X": (1, 0, 0),
        "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0)}


class OrientTool(Tool):
    key = "orient"
    label = "Orientation & split"
    hint = "Click a face  |  Right-drag orbit  |  Esc: cancel"

    def __init__(self, app):
        super().__init__(app)
        self.pick_mode = None        # "normal" | "flat"
        self._outline_key = None
        self._search = None          # running parting plane search (see cmd_search)
        self.candidates = []         # its results, best first
        self._search_ref = None      # pull direction when it ran (for the Tilt column)
        self._search_mesh = None     # id of the mesh it ran on

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section("Orientation", parent, default_open=True) as (h, _):
            self.header = h
            dpg.add_text("Pull direction (up = pulled out of the sand):", color=theme.TEXT_DIM)
            self.dir_text = dpg.add_text("+Z (mesh as loaded)")
            with dpg.group(horizontal=True):
                for name in DIRS:
                    dpg.add_button(label=name, width=48, user_data=name,
                                   callback=lambda s, a, u: self.set_direction(DIRS[u]))
            with dpg.group(horizontal=True):
                self.btn_normal = dpg.add_button(label="Pick face: pull along it", width=178,
                                                 callback=lambda: self.start_pick("normal"))
                self.btn_flat = dpg.add_button(label="Pick face: lay on plate", width=-1,
                                               callback=lambda: self.start_pick("flat"))
            with dpg.group(show=False) as g:
                self.split_group = g
                dpg.add_separator()
                dpg.add_text("Parting plane height along the pull direction:",
                             color=theme.TEXT_DIM)
                with dpg.group(horizontal=True):
                    self.offset = dpg.add_slider_float(width=-150, format="%.2f mm",
                                                       callback=lambda s, a: self.set_offset(a))
                    dpg.add_button(label="Max section", width=-1, callback=self.cmd_max_section)
                self.section_text = dpg.add_text("", color=theme.TEXT_DIM)
                self.app.binder.build_fields(g, ["split.match_outline", "split.match_height",
                                                  "split.match_max_width"])
                dpg.add_separator()
                with dpg.group(horizontal=True):
                    self.btn_search = dpg.add_button(
                        label="Find best parting planes", width=-80, callback=self.cmd_search)
                    self.btn_search_cancel = dpg.add_button(
                        label="Cancel", width=-1, enabled=False, callback=self.cmd_search_cancel)
                with dpg.tooltip(self.btn_search):
                    dpg.add_text("Tries every pull direction and plane height and lists the "
                                 "best few. They are ranked by how much material the two "
                                 "drafted halves add to the part (undercuts filled in plus "
                                 "draft): less means the casting keeps more of the detail. "
                                 "Click one to use it; the overhang heatmap then shows what "
                                 "gets filled (red/orange).", wrap=320)
                self.app.binder.build_fields(g, ["split.max_aspect", "split.search_tolerance"])
                self.search_text = dpg.add_text("", color=theme.TEXT_DIM, wrap=330)
                with dpg.table(header_row=True, show=False, row_background=True,
                               borders_innerH=False, policy=dpg.mvTable_SizingStretchProp,
                               pad_outerX=False) as t:
                    self.search_table = t
                    for name, tip in (
                            ("#", ""),
                            ("Added", "Material the drafted halves add, as % of the part's "
                                      "volume: undercuts filled in plus draft"),
                            ("Halves", "Height of the top / bottom half (mm)"),
                            ("Face", "Area of the parting face (cm2)"),
                            ("Tilt", "Angle from the pull direction that was set when the "
                                     "search ran")):
                        c = dpg.add_table_column(label=name)
                self._rows: list[int] = []

    # ------------------------------------------------------------------ direction
    def _normal(self) -> np.ndarray:
        n = self.app.project.plane_normal
        return np.array(n if n is not None else (0.0, 0.0, 1.0))

    def _range(self, n: np.ndarray) -> tuple[float, float, np.ndarray]:
        """Offset range along n, measured from the mesh's bounds centre."""
        m = self.app.mesh
        c = m.bounds.mean(axis=0)
        proj = (m.vertices - c) @ n
        return float(proj.min()), float(proj.max()), c

    def set_direction(self, n, point=None) -> None:
        if self.app.mesh is None:
            return
        n = np.asarray(n, dtype=float)
        n /= np.linalg.norm(n)
        if point is None:
            lo, hi, c = self._range(n)
            # split: start in the middle; single: plane at the base (only direction matters)
            point = c if self.app.settings["split.enabled"] else c + n * lo
        self.app.set_plane(point, n)
        self.sync()

    def set_offset(self, t: float) -> None:
        if self.app.mesh is None:
            return
        n = self._normal()
        _, _, c = self._range(n)
        self.app.set_plane(c + n * t, n)
        self._update_section_text()

    def cmd_max_section(self, *_):
        """Move the parting plane to the largest cross-section (best for a 2-part mold)."""
        if self.app.mesh is None:
            return
        from ...core.features.placement import section_footprint
        n = self._normal()
        lo, hi, c = self._range(n)
        best, best_t = -1.0, 0.0
        m = self.app.oriented_mesh()
        cur = self.app.project.transform()
        # sample in the oriented frame: plane offset t maps to z = t - t_current
        t_cur = float(np.dot(np.asarray(self.app.project.plane_point or c) - c, n))
        for t in np.linspace(lo + 0.02 * (hi - lo), hi - 0.02 * (hi - lo), 41):
            shifted = m.copy()
            shifted.apply_translation([0, 0, -(t - t_cur)])
            g = section_footprint(shifted)
            area = 0.0 if g is None else float(g.data.sum()) * g.pitch ** 2
            if area > best:
                best, best_t = area, float(t)
        self.app.set_plane(c + n * best_t, n)
        self.sync()
        self.app.log(f"Parting plane moved to the largest section ({best:.1f} mm2)")

    # ------------------------------------------------------------------ plane search
    def cmd_search(self, *_):
        """Search all directions for the best parting planes (background thread)."""
        app = self.app
        if app.mesh is None or self._search is not None:
            return
        import threading
        s = app.settings
        state = {"progress": (0.0, "Starting"), "result": None, "error": None,
                 "cancel": threading.Event(), "info": {}}
        mesh, ref = app.mesh, self._normal()
        args = dict(draft_angle_deg=s["voxel.draft_angle_deg"], max_aspect=s["split.max_aspect"],
                    tol_frac=s["split.search_tolerance"] / 100.0)

        def work():
            from ...core.parting_search import PartingSearch, SearchCancelled
            try:
                ps = PartingSearch(mesh, progress=lambda f, m: state.__setitem__("progress", (f, m)),
                                   cancelled=state["cancel"].is_set, **args)
                state["info"] = {"gpu": ps.gpu, "volume": ps.volume}
                state["result"] = ps.run(extra_dirs=[ref])
                state["info"]["evals"] = ps.evals
            except SearchCancelled:
                state["error"] = "cancelled"
            except Exception as e:
                import traceback
                traceback.print_exc()
                state["error"] = f"{type(e).__name__}: {e}"

        state["thread"] = threading.Thread(target=work, daemon=True)
        state["t0"] = __import__("time").perf_counter()
        self._search = state
        self._search_ref, self._search_mesh = ref, id(mesh)
        dpg.configure_item(self.btn_search, enabled=False)
        dpg.configure_item(self.btn_search_cancel, enabled=True)
        dpg.configure_item(self.search_text, color=theme.TEXT_DIM)
        state["thread"].start()

    def cmd_search_cancel(self, *_):
        if self._search is not None:
            self._search["cancel"].set()

    def tick(self):
        st = self._search
        if st is None:
            return
        if st["thread"].is_alive():
            f, msg = st["progress"]
            dpg.set_value(self.search_text, f"{msg}... {100 * f:.0f}%")
            return
        self._search = None
        dpg.configure_item(self.btn_search, enabled=True)
        dpg.configure_item(self.btn_search_cancel, enabled=False)
        if st["error"]:
            text = "Search cancelled" if st["error"] == "cancelled" else f"Search failed: {st['error']}"
            dpg.set_value(self.search_text, text)
            if st["error"] != "cancelled":
                dpg.configure_item(self.search_text, color=theme.ERR)
                self.app.log(f"ERROR: parting plane search: {st['error']}")
            return
        if self._search_mesh != id(self.app.mesh):       # a new mesh was loaded meanwhile
            return
        import time
        self.candidates = st["result"] or []
        info = st["info"]
        dt = time.perf_counter() - st["t0"]
        if not self.candidates:
            dpg.set_value(self.search_text, "No direction keeps the part within the height "
                                             "limit - raise Max height : width")
            dpg.configure_item(self.search_text, color=theme.WARN)
        else:
            dpg.set_value(self.search_text,
                          f"{len(self.candidates)} distinct option(s), best first "
                          f"({info.get('evals', 0)} tries, {dt:.1f}s). Click one to use it.")
        self._fill_table()
        lines = [f"Parting plane search ({dt:.1f}s, "
                 f"{'GPU' if info.get('gpu') else 'CPU fallback'}):"]
        V = info.get("volume") or 1.0
        for i, c in enumerate(self.candidates):
            lines.append(f"  #{i + 1}: adds {100 * c.added / V:.1f}% of the part "
                         f"(undercut fill {c.fill / 1000:.1f} cm3, draft {c.draft / 1000:.1f} cm3), "
                         f"halves {c.top_height:.1f} / {c.bottom_height:.1f} mm, parting face "
                         f"{c.face_area / 100:.1f} cm2, tilt {self._tilt(c):.0f} deg")
        self.app.log("\n".join(lines))
        if self.candidates and not self.app.heatmap:
            self.app.set_heatmap(True)

    def _tilt(self, c) -> float:
        ref = self._search_ref if self._search_ref is not None else np.array([0, 0, 1.0])
        return float(np.degrees(np.arccos(np.clip(abs(np.dot(c.normal, ref)), 0, 1))))

    def _fill_table(self):
        for r in self._rows:
            if dpg.does_item_exist(r):
                dpg.delete_item(r)
        self._rows = []
        self._sel = []
        V = self._search_volume()
        for i, c in enumerate(self.candidates):
            with dpg.table_row(parent=self.search_table) as row:
                sel = dpg.add_selectable(label=f"{i + 1}", span_columns=True, user_data=i,
                                         callback=lambda s, a, u: self.use_candidate(u))
                dpg.add_text(f"{100 * c.added / V:.1f} %")
                dpg.add_text(f"{c.top_height:.0f} / {c.bottom_height:.0f}")
                dpg.add_text(f"{c.face_area / 100:.0f}")
                dpg.add_text(f"{self._tilt(c):.0f} deg")
            with dpg.tooltip(sel):
                dpg.add_text(f"Undercut fill {c.fill / 1000:.2f} cm3, draft {c.draft / 1000:.2f} cm3\n"
                             f"Narrowest width in the flask {c.width:.0f} mm", wrap=320)
            self._rows.append(row)
            self._sel.append(sel)
        dpg.configure_item(self.search_table, show=bool(self.candidates))

    def _search_volume(self) -> float:
        m = self.app.mesh
        return abs(float(m.volume)) if m is not None and abs(float(m.volume)) > 0 else 1.0

    def use_candidate(self, i: int):
        if not (0 <= i < len(self.candidates)) or self.app.mesh is None:
            return
        c = self.candidates[i]
        # n and -n split the same: keep the side that is up now, or if the current
        # direction is roughly sideways to n, the side that is up in the mesh as loaded
        n = c.normal
        cur = float(np.dot(n, self._normal()))
        if (cur < 0) if abs(cur) > 0.3 else (n[2] < 0):
            n = -n
        self.app.set_plane(c.point(self.app.mesh.bounds.mean(axis=0)), n)
        self.sync()
        for k, s in enumerate(getattr(self, "_sel", [])):
            dpg.set_value(s, k == i)
        self.app.log(f"Parting plane: option #{i + 1}")

    def _clear_search(self, note: str = ""):
        self.candidates = []
        if hasattr(self, "search_table"):
            self._fill_table()
            dpg.set_value(self.search_text, note)

    # ------------------------------------------------------------------ picking
    def start_pick(self, mode):
        if self.app.mesh is None:
            return
        self.pick_mode = mode
        self.hint = ("Click the face that should point UP (pull direction)" if mode == "normal"
                     else "Click the face that should sit flat on the plate") + \
            "  |  Right-drag orbit  |  Esc: cancel"
        self.app.set_active_tool(self)

    def activate(self):
        super().activate()
        btn = self.btn_normal if self.pick_mode == "normal" else self.btn_flat
        dpg.bind_item_theme(btn, self.app.themes["active_tool"])

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn_normal, 0)
        dpg.bind_item_theme(self.btn_flat, 0)
        self.pick_mode = None

    def on_press(self, vp, x, y, mods):
        ids, _ = vp.pick(INPUT, x, y)
        if len(ids) == 0:
            return False
        m = self.app.mesh
        f = int(ids[0])
        n = m.face_normals[f]
        if self.pick_mode == "flat":
            self.set_direction(-n, point=m.triangles_center[f])
        else:
            self.set_direction(n)
        self.app.set_active_tool(None)
        return True

    # ------------------------------------------------------------------ display
    def sync(self):
        app = self.app
        n = self._normal()
        named = next((k for k, v in DIRS.items() if np.allclose(v, n)), None)
        dpg.set_value(self.dir_text, named or f"({n[0]:.3f}, {n[1]:.3f}, {n[2]:.3f})")
        split = app.settings["split.enabled"]
        dpg.configure_item(self.split_group, show=split)
        dpg.configure_item(self.header, label="Orientation & parting plane" if split
                           else "Orientation")
        if app.mesh is not None:
            lo, hi, c = self._range(n)
            dpg.configure_item(self.offset, min_value=lo, max_value=hi)
            p = app.project.plane_point
            t = float(np.dot(np.asarray(p) - c, n)) if p is not None else lo
            dpg.set_value(self.offset, t)
        self._update_section_text()
        self.update_overlays()

    def _update_section_text(self):
        app = self.app
        if app.mesh is None or not app.settings["split.enabled"]:
            return
        m = app.oriented_mesh()
        zmin, zmax = m.bounds[0][2], m.bounds[1][2]
        if not self._plane_cuts():
            dpg.set_value(self.section_text, "The parting plane does not cut the part - "
                                             "move it or use Max section")
            dpg.configure_item(self.section_text, color=theme.ERR)
        else:
            dpg.set_value(self.section_text,
                          f"Top half {zmax:.1f} mm tall, bottom half {-zmin:.1f} mm")
            dpg.configure_item(self.section_text, color=theme.TEXT_DIM)

    def _plane_cuts(self) -> bool:
        """True if the parting plane (z = 0) cuts the part, not merely touches it."""
        m = self.app.oriented_mesh()
        zmin, zmax = m.bounds[0][2], m.bounds[1][2]
        eps = max(1e-3 * (zmax - zmin), 1e-4)
        return zmin < -eps and zmax > eps

    def update_overlays(self):
        app = self.app
        r = app.viewport.renderer
        if app.mesh is None or not app.settings["split.enabled"]:
            for k in ("plane", "plane_edge", "outline"):
                r.remove(k)
            app.viewport.dirty = True
            return
        m = app.oriented_mesh()
        lo, hi = m.bounds
        pad = 0.15 * float(np.max(hi[:2] - lo[:2]))
        x0, y0, x1, y1 = lo[0] - pad, lo[1] - pad, hi[0] + pad, hi[1] + pad
        quad = np.array([[x0, y0, 0], [x1, y0, 0], [x1, y1, 0],
                         [x0, y0, 0], [x1, y1, 0], [x0, y1, 0]])
        r.set_overlay("plane", quad, "tris", (1.0, 0.54, 0.12, 0.18))
        edge = np.array([[x0, y0, 0], [x1, y0, 0], [x1, y0, 0], [x1, y1, 0],
                         [x1, y1, 0], [x0, y1, 0], [x0, y1, 0], [x0, y0, 0]])
        r.set_overlay("plane_edge", edge, "lines", (1.0, 0.54, 0.12, 1.0))
        key = app._om_key
        if key != self._outline_key:
            self._outline_key = key
            segs = None
            try:
                import trimesh
                segs = trimesh.intersections.mesh_plane(m, [0, 0, 1], [0, 0, 0])
            except Exception:
                pass
            if segs is not None and len(segs):
                r.set_overlay("outline", segs.reshape(-1, 3), "lines", (1.0, 0.85, 0.3, 1.0),
                              depth_test=False)
            else:
                r.remove("outline")
        app.viewport.dirty = True

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self._outline_key = None
        if self._search is not None:
            self._search["cancel"].set()
        self._clear_search()
        self.sync()

    def on_orientation_changed(self):
        if self.app.mesh is not None:
            self.update_overlays()

    def on_settings_changed(self, key):
        if self.candidates and key in ("voxel.draft_angle_deg", "split.max_aspect",
                                       "split.search_tolerance"):
            dpg.set_value(self.search_text, "Settings changed since the search - run it "
                                            "again for up-to-date options")
            dpg.configure_item(self.search_text, color=theme.WARN)
        if key in ("split.enabled", "*"):
            if self.app.settings["split.enabled"] and self.app.mesh is not None:
                if not self._plane_cuts():
                    # plane at the base: move it to the middle so it actually splits
                    n = self._normal()
                    _, _, c = self._range(n)
                    self.app.set_plane(c, n)
                    self.app.fit_view()
            self.sync()
