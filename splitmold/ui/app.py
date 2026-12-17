"""SplitMold - Dear PyGui desktop application."""
from __future__ import annotations

import sys
import time
from pathlib import Path

from typing import TYPE_CHECKING

import dearpygui.dearpygui as dpg
import numpy as np

from .. import __version__
from ..config import Settings
from ..project import PROJECT_EXT, UNITS, Project, is_project_file
from . import preload

if TYPE_CHECKING:            # trimesh & co. are imported lazily: see preload.py
    import trimesh
    from ..core.pipeline import Job
from . import theme
from . import dialogs
from . import keys
from .dialogs import MESH_TYPES, PROJECT_SAVE_TYPES, PROJECT_TYPES, ask_open, ask_save
from .jobs import JobThread
from .panels.settings_panel import SettingsBinder, build_settings_tab
from .viewport.widget import Viewport

LEFT_W = theme.LEFT_W
LOG_H = 150
STATUS_H = 34 + 3 * (theme.FONT_SIZE - 17)   # status row + the main window's bottom padding (10)
RUN_AREA_H = 156 + 10 * (theme.FONT_SIZE - 17) + 2 * (theme.FRAME_PADDING[1] - 5)  # left panel below the tabs: output, progress, run buttons
MAX_LOG_LINES = 3000
DIALOG_MUTE_FRAMES = 8     # frames of input ignored after a file dialog closes
SPLITTER_H = 6             # height of the drag handle above the log
LOG_MIN_H = 60
VP_MIN_H = 200
# Prepare-tab pattern type -> split.enabled
PATTERN_TYPES = {"One-piece": False, "Split (2 halves)": True}
PATTERN_HELP = {
    False: "One pattern, flat on the plate. An irregular parting line can keep underside "
           "recesses open as green-sand cores.",
    True: "Cut along a parting plane into top and bottom halves, each drafted away from "
          "the plane, with locating pin holes.",
}

ICON_ICO = Path(__file__).with_name("assets") / "icon.ico"   # built from assets/icon.svg


def _set_app_id() -> None:
    """Windows groups taskbar buttons by app id; without our own, the window would sit
    under python.exe with its icon instead of SplitMold's."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SplitMold.App")
        except Exception:
            pass


INPUT = "input"
RESULT_COLORS = [(0.86, 0.62, 0.38), (0.55, 0.70, 0.86)]


class App:
    def __init__(self):
        self.baseline = Settings.load(warn=self.log)     # defaults + user defaults
        self.settings = self.baseline.copy()
        self.project = Project()
        self.project_path: Path | None = None
        self.mesh: trimesh.Trimesh | None = None       # in mm (file mesh x project.scale)
        self.mesh_raw: trimesh.Trimesh | None = None   # as stored in the file
        self.results: list[tuple[str, trimesh.Trimesh]] = []
        self.view_mode = "input"
        self.heatmap = True
        self.job: JobThread | None = None
        self.tools = []
        self.active_tool = None
        self._log_lines: list[str] = []
        self._log_counts = [0, 0]          # warnings, errors
        self._log_dirty = False
        self._log_scroll = 0               # frames left to keep pinning the log to its end
        self._pending_log: list[str] = []
        self._dialog_gen = 0
        self._preload_reported = False
        self._reported_errors: set[str] = set()
        self._held_keys: set[int] = set()      # pressed, release not seen yet
        self.log_h = LOG_H
        self._split_drag: tuple[float, float] | None = None   # (mouse y, log height) at grab
        self._mute_frames = 0
        self.binder = SettingsBinder(lambda: self.settings, lambda: self.baseline,
                                     self.on_setting_changed)

    # ======================================================================
    # building
    # ======================================================================
    def build(self) -> None:
        dpg.create_context()
        # Run every callback on the main thread (see run()): callbacks touch the GL context
        # and open tkinter dialogs, neither of which is safe from DPG's callback thread.
        dpg.configure_app(manual_callback_management=True)
        self.fonts = theme.load_fonts()
        self.themes = theme.apply_theme()
        _set_app_id()
        icon = str(ICON_ICO) if ICON_ICO.exists() else ""
        dpg.create_viewport(title=f"SplitMold {__version__}", width=1600, height=960,
                            min_width=1000, min_height=640, clear_color=theme.BG,
                            small_icon=icon, large_icon=icon)

        from .tools.view import ViewTool
        from .tools.orient import OrientTool
        from .tools.recess import RecessTool
        from .tools.pins import PinsTool, ScrewsTool
        from .tools.holes import HolesTool
        from .tools.detail import DetailTool
        self.tools = [ViewTool(self), OrientTool(self), RecessTool(self), PinsTool(self),
                      ScrewsTool(self), HolesTool(self), DetailTool(self)]

        # The frame is a fixed layout: only the inner panels (tabs, log) scroll. The outer
        # containers ignore the mouse wheel, so zooming the viewport can't nudge the UI.
        with dpg.window(tag="main", no_scrollbar=True, menubar=True, no_scroll_with_mouse=True):
            self._build_menu()
            with dpg.group(horizontal=True):
                self._build_left()
                with dpg.group():
                    with dpg.child_window(tag="vp_area", width=-1, height=self._vp_height(),
                                          no_scrollbar=True, no_scroll_with_mouse=True,
                                          border=False) as vpa:
                        pass
                    dpg.bind_item_theme(vpa, self.themes["viewport"])
                    # drag handle: drag up/down to resize the log
                    h = dpg.add_button(tag="log_splitter", label="", width=-1,
                                       height=SPLITTER_H)
                    dpg.bind_item_theme(h, self.themes["splitter"])
                    with dpg.tooltip(h, delay=0.6):
                        dpg.add_text("Drag to resize the log")
                    with dpg.child_window(width=-1, height=-STATUS_H, border=False,
                                          no_scrollbar=True, no_scroll_with_mouse=True) as lg:
                        with dpg.group(horizontal=True):
                            dpg.add_text("Log", color=theme.TEXT_DIM)
                            dpg.add_text("", tag="log_counts")
                            dpg.add_spacer(width=12)
                            dpg.add_button(label="Copy all", small=True, callback=self.cmd_copy_log)
                            dpg.add_button(label="Clear", small=True, callback=self.clear_log)
                            dpg.add_text("  select text with the mouse, Ctrl+C to copy",
                                         color=theme.TEXT_DIM)
                        with dpg.child_window(tag="log", width=-1, height=-1):
                            dpg.add_input_text(tag="log_text", multiline=True, readonly=True,
                                               width=-1, height=40, tab_input=False)
                    dpg.bind_item_theme(lg, self.themes["log"])
            with dpg.group(horizontal=True):
                dpg.add_text("", tag="status_left", color=theme.TEXT_DIM)
                dpg.add_spacer(width=30)
                m = dpg.add_text("", tag="status_mass")
                with dpg.tooltip(m):
                    dpg.add_text("", tag="status_mass_tip", wrap=380)
                dpg.add_spacer(width=30)
                dpg.add_text("", tag="status_hint", color=theme.TEXT_DIM)

        self.viewport = Viewport("vp_area")
        # pins and screw holes can be dragged whenever they're shown, not only with Edit
        self.viewport.grabbers = [t for t in self.tools
                                  if isinstance(t, (PinsTool, ScrewsTool))]
        self._build_view_overlay()
        dpg.set_primary_window("main", True)
        with dpg.handler_registry():
            dpg.add_key_press_handler(callback=self._on_key)
            dpg.add_key_release_handler(callback=self._on_key_up)
        dpg.set_exit_callback(self._on_exit)
        dpg.setup_dearpygui()
        dpg.show_viewport()
        for msg in self._pending_log:
            self.log(msg)
        self._pending_log.clear()
        self.apply_pattern_type()
        self._update_preview_tip()
        self.update_status()

    def _build_menu(self) -> None:
        with dpg.menu_bar():
            with dpg.menu(label="File"):
                dpg.add_menu_item(label="Open mesh...", shortcut="Ctrl+O", callback=self.cmd_open_mesh)
                dpg.add_menu_item(label="Open project...", callback=self.cmd_open_project)
                dpg.add_separator()
                dpg.add_menu_item(label="Save project", shortcut="Ctrl+S", callback=self.cmd_save_project)
                dpg.add_menu_item(label="Save project as...", callback=lambda: self.cmd_save_project(as_new=True))
                dpg.add_separator()
                dpg.add_menu_item(label="Quit", callback=lambda: dpg.stop_dearpygui())
            with dpg.menu(label="View"):
                for name in ("iso", "top", "front", "back", "left", "right", "bottom"):
                    dpg.add_menu_item(label=name.capitalize(), callback=lambda s, a, u: self.viewport.preset(u),
                                      user_data=name)
                dpg.add_separator()
                dpg.add_menu_item(label="Zoom to fit", shortcut="F", callback=self.fit_view)
                dpg.add_menu_item(label="Orthographic", shortcut="O", check=True,
                                  default_value=False, tag="menu_ortho",
                                  callback=lambda s, a: self.set_ortho(a))
                dpg.add_menu_item(label="Overhang heatmap", check=True, default_value=True,
                                  tag="menu_heatmap", callback=lambda s, a: self.set_heatmap(a))
            with dpg.menu(label="Settings"):
                dpg.add_menu_item(label="Reset all to defaults", callback=self.binder.reset_all)
                dpg.add_menu_item(label="Save current settings as my defaults",
                                  callback=self.cmd_save_user_defaults)
            with dpg.menu(label="Help"):
                dpg.add_menu_item(label="Controls", callback=self._show_help)

    def _build_left(self) -> None:
        with dpg.child_window(tag="left", width=LEFT_W, height=-STATUS_H, border=False,
                              no_scrollbar=True, no_scroll_with_mouse=True):
            t = dpg.add_text("SPLITMOLD", color=theme.ACCENT)
            if self.fonts.get("big"):
                dpg.bind_item_font(t, self.fonts["big"])
            dpg.add_text("No mesh loaded", tag="mesh_label", color=theme.TEXT_DIM, wrap=LEFT_W - 20)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Open mesh", callback=self.cmd_open_mesh, width=120)
                dpg.add_button(label="Open project", callback=self.cmd_open_project, width=120)
                dpg.add_button(label="Save", callback=self.cmd_save_project, width=-1)
            dpg.add_spacer(height=2)
            with dpg.child_window(height=-RUN_AREA_H, border=False):
                with dpg.tab_bar(tag="left_tabs"):
                    with dpg.tab(label="  Prepare  ", tag="tab_prepare") as prep:
                        with dpg.group(horizontal=True):
                            dpg.add_text("Pattern type")
                            dpg.add_radio_button(list(PATTERN_TYPES), tag="pattern_type",
                                                 horizontal=True,
                                                 default_value=self._pattern_label(),
                                                 callback=lambda s, a: self.binder.set(
                                                     "split.enabled", PATTERN_TYPES[a]))
                        dpg.add_text("", tag="pattern_help", color=theme.TEXT_DIM,
                                     wrap=LEFT_W - 30)
                        dpg.add_spacer(height=2)
                        # the two settings that shape the pattern most (also on Settings)
                        with theme.section("Pattern", prep, default_open=True) as (_, body):
                            self._build_size_rows(body)
                            self.binder.build_fields(body, ["voxel.voxel_size",
                                                            "voxel.draft_angle_deg"])
                        for tool in self.tools:
                            tool.build(prep)
                    with dpg.tab(label="  Settings  ", tag="tab_settings"):
                        build_settings_tab(dpg.last_container(), self.binder,
                                           exclude_sections=("recess", "split", "pins",
                                                             "screws", "holes"))
                        with dpg.group(horizontal=True):
                            dpg.add_button(label="Reset all", callback=self.binder.reset_all)
                            dpg.add_button(label="Save as my defaults",
                                           callback=self.cmd_save_user_defaults)
            # -- run area --
            dpg.add_separator()
            dpg.add_text("Output")
            with dpg.group(horizontal=True):
                dpg.add_input_text(tag="output_path", width=-34, hint="output .stl",
                                   callback=lambda s, a: self._set_output(a))
                dpg.add_button(label="...", width=28, callback=self.cmd_choose_output)
            dpg.add_progress_bar(tag="progress", default_value=0.0, width=-1, overlay="Idle")
            with dpg.group(horizontal=True):
                p = dpg.add_button(label="Preview", tag="preview_btn", width=90, height=36,
                                   callback=lambda *_: self.cmd_run(preview=True))
                with dpg.tooltip(p):
                    dpg.add_text("", tag="preview_tip", wrap=320)
                b = dpg.add_button(label="Generate pattern", tag="run_btn", width=-110,
                                   callback=lambda *_: self.cmd_run(), height=36)
                dpg.bind_item_theme(b, self.themes["primary"])
                c = dpg.add_button(label="Cancel", tag="cancel_btn", width=-1, height=36,
                                   callback=self.cmd_cancel, enabled=False)
                dpg.bind_item_theme(c, self.themes["danger"])

    def _build_size_rows(self, parent) -> None:
        """Mesh units, resize (%) and the resulting size, laid out like the settings rows."""
        from .panels.settings_panel import LABEL_W

        def label(text, tip):
            t = dpg.add_text(text)
            with dpg.tooltip(t):
                dpg.add_text(tip, wrap=320)

        with dpg.table(parent=parent, header_row=False, borders_innerV=False,
                       policy=dpg.mvTable_SizingStretchProp, pad_outerX=False):
            dpg.add_table_column(width_fixed=True, init_width_or_weight=LABEL_W)
            dpg.add_table_column(width_stretch=True)
            dpg.add_table_column(width_fixed=True, init_width_or_weight=22)
            with dpg.table_row():
                label("Mesh units", "STL files have no units. Pick what the file was exported "
                                    "in; the pattern is made in mm. Guessed when a mesh is opened.")
                dpg.add_combo(list(UNITS), tag="mesh_units", default_value="mm",
                              width=-1, callback=lambda s, a: self.set_units(a))
                dpg.add_spacer()
            with dpg.table_row():
                label("Scale (%)", "Resize the part uniformly: 100% = as modelled. Add your "
                                   "metal's shrinkage here too (about 101.3% for aluminium, "
                                   "102% for copper alloys).")
                dpg.add_input_float(tag="mesh_scale_pct", default_value=100.0, width=-1,
                                    step=1.0, step_fast=10.0, format="%.2f", on_enter=True,
                                    callback=lambda s, a: self.set_user_scale(a / 100.0))
                b = dpg.add_button(label="R", width=22, callback=lambda: self.set_user_scale(1.0))
                with dpg.tooltip(b):
                    dpg.add_text("Back to 100%")
            with dpg.table_row():
                label("Size X / Y / Z (mm)", "The part's size as oriented. Type a size for "
                                             "one axis to scale the whole part to it "
                                             "(uniformly), then press Enter.")
                with dpg.group(horizontal=True):
                    for i, ax in enumerate("xyz"):
                        dpg.add_input_float(tag=f"mesh_size_{ax}", width=58, step=0,
                                            format="%.1f", on_enter=True, user_data=i,
                                            callback=lambda s, a, u: self.set_size(u, a))
                dpg.add_spacer()

    def _build_view_overlay(self) -> None:
        with dpg.group(parent="vp_area", horizontal=True, pos=(10, 10), tag="view_overlay"):
            dpg.add_radio_button(["Input", "Result"], tag="view_mode", horizontal=True,
                                 default_value="Input", show=False,
                                 callback=lambda s, a: self.set_view_mode(a.lower()))
            dpg.add_spacer(width=12, tag="view_mode_gap", show=False)
            for name in ("iso", "top", "front", "right"):
                dpg.add_button(label=name.capitalize(), small=True,
                               callback=lambda s, a, u: self.viewport.preset(u), user_data=name)
            dpg.add_button(label="Fit", small=True, callback=self.fit_view)
            dpg.add_spacer(width=12)
            b = dpg.add_button(label="Perspective", tag="proj_btn", small=True,
                               callback=lambda *_: self.set_ortho(not self.viewport.camera.ortho))
            with dpg.tooltip(b):
                dpg.add_text("Switch between perspective and orthographic (O)")

    # ======================================================================
    # logging / status
    # ======================================================================
    def log(self, msg: str) -> None:
        try:
            exists = dpg.does_item_exist("log")
        except Exception:
            exists = False
        if not exists:
            self._pending_log.append(msg)
            print(msg)
            return
        # follow the end of the log only if the user hasn't scrolled up to read
        at_end = dpg.get_y_scroll("log") >= dpg.get_y_scroll_max("log") - 4
        for line in str(msg).splitlines() or [""]:
            low = line.lower()
            if "error" in low or "failed" in low:
                self._log_counts[1] += 1
            elif "warning" in low:
                self._log_counts[0] += 1
            self._log_lines.append(line)
        del self._log_lines[:-MAX_LOG_LINES]
        self._log_dirty = True
        if at_end:
            self._log_scroll = 2

    def _flush_log(self) -> None:
        """Push new log lines to the text box (once per frame, not once per line)."""
        if not self._log_dirty:
            return
        self._log_dirty = False
        dpg.set_value("log_text", "\n".join(self._log_lines))
        # The text box is as tall as its content, so the panel around it does the scrolling.
        line_h = self._line_h()
        dpg.configure_item("log_text", height=int(len(self._log_lines) * line_h + 8))
        w, e = self._log_counts
        parts = ([f"{e} error{'s' * (e != 1)}"] if e else []) + \
                ([f"{w} warning{'s' * (w != 1)}"] if w else [])
        dpg.set_value("log_counts", ", ".join(parts))
        dpg.configure_item("log_counts", color=theme.ERR if e else theme.WARN)

    def _line_h(self) -> float:
        if not getattr(self, "_lh", None):
            try:
                h = dpg.get_text_size("Ag")[1]
            except Exception:
                h = 0
            if not h:
                return 17.0            # before the first frame: rough guess, measured later
            self._lh = float(h)
        return self._lh

    def clear_log(self, *_) -> None:
        self._log_lines.clear()
        self._log_counts = [0, 0]
        self._log_dirty = True

    def cmd_copy_log(self, *_) -> None:
        dpg.set_clipboard_text("\n".join(self._log_lines))
        dpg.set_value("status_hint", f"Copied {len(self._log_lines)} log lines to the clipboard")

    def update_status(self) -> None:
        if self.mesh is not None:
            m = self.mesh
            b = self.oriented_bounds()
            dpg.set_value("status_left", f"{Path(self.project.mesh_path).name}   "
                                         f"{len(m.faces):,} faces   "
                                         f"{'x'.join(f'{e:.1f}' for e in b[1] - b[0])} mm   "
                                         f"{'watertight' if m.is_watertight else 'NOT watertight'}")
        else:
            dpg.set_value("status_left", "Open a mesh to begin (File > Open mesh)")
        self._update_mass()
        dpg.set_value("status_hint", self._status_hint())

    GRAB_HINT = ("Left-drag: move it  |  Edit pins / Edit screw holes to add or delete "
                 "pins and screw holes")

    def _status_hint(self) -> str:
        if self.active_tool:
            return self.active_tool.hint
        vp = getattr(self, "viewport", None)
        if vp is not None and (vp.grab_hover or vp.dragging_grab()):
            return self.GRAB_HINT
        return ("Right-drag orbit  |  Middle-drag / Shift+right pan  |  Wheel zoom  |  F fit  |  "
                "O ortho")

    def _update_grab_hint(self) -> None:
        """The status bar says a pin can be dragged while the mouse is over one."""
        hint = self._status_hint()
        if hint != dpg.get_value("status_hint"):
            dpg.set_value("status_hint", hint)

    def _update_mass(self) -> None:
        """Volume and casting weight of what is on screen: the part, or the finished
        pattern (both halves together). A detail preview is only a piece, so the part's
        figures stay up for it."""
        from ..project import METALS, fmt_mass
        show_result = (self.view_mode == "result" and self.results
                       and not getattr(self, "_results_in_place", False))
        meshes = [m for _, m in self.results] if show_result else \
            ([self.mesh] if self.mesh is not None else [])
        if not meshes:
            dpg.set_value("status_mass", "")
            dpg.set_value("status_mass_tip", "")
            return
        vol = sum(abs(float(m.volume)) for m in meshes) / 1000.0      # mm3 -> cm3
        closed = all(m.is_watertight for m in meshes)
        what = "Pattern" if show_result else "Part"
        approx = "" if closed else "~"
        al, cu = (vol * METALS[k] for k in ("aluminium", "copper"))
        dpg.set_value("status_mass", f"{what} {approx}{vol:,.1f} cm3   "
                                     f"Al {approx}{fmt_mass(al)}   Cu {approx}{fmt_mass(cu)}")
        dpg.configure_item("status_mass", color=theme.TEXT if closed else theme.WARN)
        tip = (f"{what} volume {vol:,.2f} cm3. Weight of a solid casting of it in "
               f"aluminium ({METALS['aluminium']} g/cm3) and copper ({METALS['copper']} g/cm3); "
               f"casting alloys are within a few % of these. Gates, runners and risers "
               f"are extra.")
        if not show_result and self.results and self._results_in_place:
            tip += "\nThe detail preview is only a piece, so this is the whole part."
        if not closed:
            tip += "\nThe mesh is not watertight, so the volume is only approximate."
        dpg.set_value("status_mass_tip", tip)

    # ======================================================================
    # scene
    # ======================================================================
    def oriented_mesh(self) -> trimesh.Trimesh | None:
        """The input mesh in the oriented frame (cached per transform)."""
        if self.mesh is None:
            return None
        T = self.project.transform()
        key = (id(self.mesh), self.project.mm_scale(), T.tobytes())
        if getattr(self, "_om_key", None) != key:
            m = self.mesh.copy()
            m.apply_transform(T)
            self._om, self._om_key = m, key
        return self._om

    def set_plane(self, point, normal) -> None:
        """Set the parting/base plane (input-mesh coordinates) and refresh everything."""
        if point is None or normal is None:
            self.project.plane_point = self.project.plane_normal = None
        else:
            n = np.asarray(normal, dtype=float)
            self.project.plane_normal = (n / np.linalg.norm(n)).tolist()
            self.project.plane_point = np.asarray(point, dtype=float).tolist()
        self.refresh_scene()

    def oriented_bounds(self) -> np.ndarray | None:
        if self.mesh is None:
            return None
        T = self.project.transform()
        key = (id(self.mesh), self.project.mm_scale(), T.tobytes())
        if getattr(self, "_ob_key", None) != key:
            v = self.mesh.vertices @ T[:3, :3].T + T[:3, 3]
            self._ob, self._ob_key = np.array([v.min(axis=0), v.max(axis=0)]), key
        return self._ob.copy()

    def _sync_size(self) -> None:
        """Show the current resize and the part's oriented size in the Pattern section."""
        dpg.set_value("mesh_scale_pct", 100.0 * (self.project.user_scale or 1.0))
        b = self.oriented_bounds()
        for i, ax in enumerate("xyz"):
            dpg.set_value(f"mesh_size_{ax}", float(b[1][i] - b[0][i]) if b is not None else 0.0)

    def refresh_scene(self, fit: bool = False) -> None:
        r = self.viewport.renderer
        show_input = self.view_mode == "input" or not self.results
        # Input / Result is only a choice once there is a result
        for tag in ("view_mode", "view_mode_gap"):
            dpg.configure_item(tag, show=bool(self.results))
        if INPUT in r.layers:
            layer = r.layers[INPUT]
            layer.model = self.project.transform().astype(np.float32)
            layer.visible = show_input
            layer.heatmap = self.heatmap
        for i, (name, _) in enumerate(self.results):
            if name in r.layers:
                r.layers[name].visible = not show_input
        for tool in self.tools:
            tool.on_orientation_changed()
        self._sync_size()
        self.update_status()
        for name in ("plane","plane_edge", "outline", "pins_ok", "pins_bad",
                     "screws_ok", "screws_bad",
                     "detail_grid", "detail_sel", "detail_sel_edge"):
            if name in r.overlays:
                r.overlays[name].visible = show_input
        for name in ("pins_body_ok", "pins_body_bad", "screws_body_ok", "screws_body_bad"):
            if name in r.layers:
                r.layers[name].visible = show_input
        b = self.oriented_bounds() if show_input else self._results_bounds()
        if b is not None:
            r.heat_z_floor = float(b[0][2])
            r.heat_split = bool(show_input and self.settings["split.enabled"])
            r.heat_sin_draft = float(np.sin(np.radians(self.settings["voxel.draft_angle_deg"])))
            self._update_grid(b)
            if fit:
                self.viewport.fit(b)
        self.viewport.dirty = True

    def _results_bounds(self) -> np.ndarray | None:
        r = self.viewport.renderer
        bs = [r.layers[n].bounds for n, _ in self.results if n in r.layers]
        if not bs:
            return None
        return np.array([np.min([b[0] for b in bs], axis=0), np.max([b[1] for b in bs], axis=0)])

    def _update_grid(self, b: np.ndarray) -> None:
        lo, hi = b
        size = float(max(hi[0] - lo[0], hi[1] - lo[1]))
        step = 10.0 ** np.floor(np.log10(max(size, 1e-3) / 4))
        half = np.ceil(size * 0.9 / step) * step
        cx = np.round((lo[0] + hi[0]) / 2 / step) * step
        cy = np.round((lo[1] + hi[1]) / 2 / step) * step
        z = lo[2] - 1e-3 * size
        ticks = np.arange(-half, half + step / 2, step)
        segs = []
        for t in ticks:
            segs += [[cx + t, cy - half, z], [cx + t, cy + half, z],
                     [cx - half, cy + t, z], [cx + half, cy + t, z]]
        self.viewport.renderer.set_overlay("grid", np.array(segs), "lines", (0.42, 0.44, 0.48, 1.0))
        axes = np.array([[cx - half, cy - half, z], [cx - half + step, cy - half, z],
                         [cx - half, cy - half, z], [cx - half, cy - half + step, z]])
        self.viewport.renderer.set_overlay("axis_x", axes[:2], "lines", (0.9, 0.3, 0.3, 1.0))
        self.viewport.renderer.set_overlay("axis_y", axes[2:], "lines", (0.3, 0.85, 0.4, 1.0))

    def set_heatmap(self, on: bool) -> None:
        self.heatmap = on
        dpg.set_value("menu_heatmap", on)
        for t in self.tools:
            if hasattr(t, "sync_heatmap"):
                t.sync_heatmap()
        self.refresh_scene()

    def set_view_mode(self, mode: str, fit: bool | None = None) -> None:
        """Input / Result. In-place results (detail previews) keep the camera, so the
        two views compare the same spot."""
        self.view_mode = mode
        dpg.set_value("view_mode", mode.capitalize())
        self._update_mass()
        if fit is None:
            fit = not getattr(self, "_results_in_place", False)
        self.refresh_scene(fit=fit)

    def set_ortho(self, on: bool) -> None:
        """Orthographic or perspective view. The object keeps its size at the orbit
        centre, so the switch doesn't jump."""
        cam = self.viewport.camera
        cam.ortho = bool(on)
        dpg.configure_item("proj_btn", label="Orthographic" if cam.ortho else "Perspective")
        dpg.set_value("menu_ortho", cam.ortho)
        self.viewport.dirty = True

    def fit_view(self) -> None:
        b = self.oriented_bounds() if self.view_mode == "input" or not self.results \
            else self._results_bounds()
        if b is not None:
            self.viewport.fit(b)

    def update_face_flags(self) -> None:
        """Highlight faces on the input mesh: every tool with face_flags(flags) ORs its
        own in (recess selections, holes to fill, ...)."""
        if self.mesh is None:
            return
        flags = np.zeros(len(self.mesh.faces), dtype=np.uint8)
        for t in self.tools:
            if hasattr(t, "face_flags"):
                t.face_flags(flags)
        self.viewport.renderer.set_flags(INPUT, flags if flags.any() else None)
        self.viewport.dirty = True

    def set_active_tool(self, tool) -> None:
        if self.active_tool is tool:
            return
        if self.active_tool is not None:
            self.active_tool.deactivate()
        self.active_tool = tool
        self.viewport.tool = tool
        if tool is not None:
            tool.activate()
            if self.view_mode != "input":
                self.set_view_mode("input")
        self.update_status()

    # ======================================================================
    # commands
    # ======================================================================
    def cmd_open_mesh(self, *_):
        p = ask_open(MESH_TYPES, "Open mesh")
        if p:
            self.project = Project(mesh_path=p)
            self.project_path = None
            self.settings = self.baseline.copy()
            self.binder.refresh()
            self.load_mesh(p)
            self.on_setting_changed("*")

    def load_mesh(self, path: str) -> bool:
        import trimesh                # waits for the background preload if still running
        t = time.perf_counter()
        try:
            m = trimesh.load(path, force="mesh")
        except Exception as e:
            self.log(f"ERROR: could not load {path}: {e}")
            return False
        if not isinstance(m, trimesh.Trimesh) or len(m.faces) == 0:
            self.log(f"ERROR: {path} has no triangles")
            return False
        self.mesh_raw = m
        if self.project.scale is None:
            from ..project import guess_scale
            self.project.scale, why = guess_scale(m.extents)
            if why:
                self.log(f"WARNING: {why}. Change Mesh units (Prepare > Pattern) if that's wrong.")
        self.mesh = self._scaled(m, self.project.mm_scale())
        self._sync_units()
        self.project.mesh_path = str(Path(path).absolute())
        if self.project.mesh_face_count and self.project.mesh_face_count != len(m.faces):
            self.log("WARNING: mesh face count differs from the project - recess and hole "
                     "selections cleared")
            self.project.recesses.clear()
            self.project.holes.clear()
        self.project.mesh_face_count = len(m.faces)
        if not self.project.output_path:
            p = Path(path)
            self.project.output_path = str(p.with_name(p.stem + "_pattern.stl"))
        dpg.set_value("output_path", self.project.output_path)
        dpg.set_value("mesh_label", str(Path(path).absolute()))
        r = self.viewport.renderer
        for name, _ in self.results:
            r.remove(name)
        self.results = []
        self._results_in_place = False
        # the scaled (mm) mesh: the plane, pins and camera all work in mm
        r.set_mesh(INPUT, self.mesh.vertices, self.mesh.faces, heatmap=self.heatmap)
        self.log(f"Loaded {path}: {len(m.faces):,} faces in {time.perf_counter() - t:.2f}s"
                 + ("" if m.is_watertight else "  WARNING: mesh is not watertight"))
        for tool in self.tools:
            tool.on_mesh_loaded()
        self.view_mode = "input"
        dpg.set_value("view_mode", "Input")
        self.refresh_scene(fit=True)
        self.update_status()
        return True

    @staticmethod
    def _scaled(m, scale: float):
        if scale == 1.0:
            return m
        m = m.copy()
        m.apply_scale(scale)
        return m

    def _sync_units(self) -> None:
        sc = self.project.scale or 1.0
        label = next((k for k, v in UNITS.items() if abs(v - sc) < 1e-9), None)
        if label is None:                       # a custom factor from a hand-edited project
            label = f"x{sc:g}"
            dpg.configure_item("mesh_units", items=list(UNITS) + [label])
        dpg.set_value("mesh_units", label)

    def set_units(self, label: str) -> None:
        """Change the mesh file's units. The plane and pins are in mm coordinates of the
        scaled mesh, so they are scaled along with it and stay on the same features."""
        if label not in UNITS or self.mesh is None:
            self._sync_units()
            return
        self._rescale(units=UNITS[label], why=f"Mesh units: {label} (x{UNITS[label]:g})")

    def set_user_scale(self, factor: float) -> None:
        """Resize the part (1.0 = as modelled)."""
        if self.mesh is None or not np.isfinite(factor) or factor <= 0:
            self._sync_size()
            return
        # the input fields are float32: round off their noise (1.99999998 -> 2)
        factor = float(f"{float(np.clip(factor, 1e-3, 1e4)):.6g}")
        self._rescale(user=factor, why=f"Scale: {factor * 100:g}%")

    def set_size(self, axis: int, size: float) -> None:
        """Scale the part uniformly so its oriented size along `axis` is `size` mm."""
        b = self.oriented_bounds()
        if b is None:
            return
        cur = float(b[1][axis] - b[0][axis])
        if cur <= 1e-9 or not np.isfinite(size) or size <= 0:
            self._sync_size()
            return
        self.set_user_scale((self.project.user_scale or 1.0) * size / cur)

    def _rescale(self, units: float | None = None, user: float | None = None,
                 why: str = "") -> None:
        """Change the units and/or the resize. The plane and pins are in mm coordinates
        of the scaled mesh, so they are scaled along with it and stay on the same
        features. Old results no longer match the part, so they are dropped."""
        p = self.project
        old = p.mm_scale()
        if units is not None:
            p.scale = units
        if user is not None:
            p.user_scale = user
        r = p.mm_scale() / old
        if abs(r - 1.0) < 1e-12:
            self._sync_size()
            return
        if p.plane_point is not None:
            p.plane_point = [float(v) * r for v in p.plane_point]
        for pin in p.pins + p.screws:
            pin.x, pin.y = pin.x * r, pin.y * r
        self.mesh = self._scaled(self.mesh_raw, p.mm_scale())
        r_ = self.viewport.renderer
        for name, _ in self.results:
            r_.remove(name)
        self.results = []
        self._results_in_place = False
        r_.set_mesh(INPUT, self.mesh.vertices, self.mesh.faces, heatmap=self.heatmap)
        b = self.oriented_bounds()
        e = b[1] - b[0]
        self.log(f"{why} - part is now {e[0]:.1f} x {e[1]:.1f} x {e[2]:.1f} mm (as oriented)")
        for tool in self.tools:
            tool.on_mesh_loaded()
        self.view_mode = "input"
        dpg.set_value("view_mode", "Input")
        self.refresh_scene(fit=True)
        self.update_status()

    def cmd_open_project(self, *_):
        p = ask_open(PROJECT_TYPES, "Open project")
        if p:
            self.open_project(p)

    def open_project(self, path: str) -> None:
        try:
            proj = Project.load(path)
        except Exception as e:
            self.log(f"ERROR: could not open project {path}: {e}")
            return
        self.project = proj
        self.project_path = Path(path)
        self.settings = proj.make_settings(self.baseline)
        self.binder.refresh()
        if proj.mesh_path:
            self.load_mesh(proj.mesh_path)
        self.on_setting_changed("*")
        self.log(f"Opened project {path}")

    def cmd_save_project(self, *_, as_new: bool = False):
        if self.mesh is None:
            self.log("Nothing to save - open a mesh first")
            return
        path = self.project_path
        if path is None or as_new:
            stem = Path(self.project.mesh_path).stem if self.project.mesh_path else "project"
            p = ask_save(PROJECT_SAVE_TYPES, "Save project", PROJECT_EXT, stem + PROJECT_EXT)
            if not p:
                return
            path = Path(p)
        if path.suffix.lower() != PROJECT_EXT:
            # an old-name (.dmsproj) project is saved under the current extension
            path = path.with_suffix(PROJECT_EXT)
            if path.exists() and path != self.project_path:
                self.log(f"WARNING: {path.name} already exists - not overwriting it; "
                         f"use Save project as")
                return
        old_dir = self.project_path.parent.absolute() if self.project_path else None
        if path.parent.absolute() != old_dir:
            # A project keeps its outputs beside it: saving it somewhere new moves them.
            out = Path(self.project.output_path or Path(self.project.mesh_path).stem
                       + "_pattern.stl")
            new_out = str(path.parent.absolute() / out.name)
            if new_out != self.project.output_path:
                self._set_output(new_out)
                dpg.set_value("output_path", new_out)
                self.log(f"Output now goes next to the project: {new_out}")
        self.project.settings = self.settings.diff(self.baseline)
        self.project.save(path)
        self.project_path = path
        self.log(f"Saved project {path}")

    def cmd_save_user_defaults(self, *_):
        p = self.settings.save_user_defaults()
        self.baseline = Settings.load(warn=self.log)
        self.binder.refresh()
        self.log(f"Saved your default settings to {p}")

    def cmd_choose_output(self, *_):
        p = ask_save(MESH_TYPES, "Output mesh", ".stl", Path(self.project.output_path or "pattern.stl").name)
        if p:
            self._set_output(p)
            dpg.set_value("output_path", p)

    def _set_output(self, p: str) -> None:
        self.project.output_path = p

    def _pattern_label(self) -> str:
        split = bool(self.settings["split.enabled"])
        return next(k for k, v in PATTERN_TYPES.items() if v == split)

    def _run_label(self) -> str:
        return "Generate split pattern" if self.settings["split.enabled"] else "Generate pattern"

    def apply_pattern_type(self) -> None:
        """Show only the panels that apply to the current pattern type."""
        split = bool(self.settings["split.enabled"])
        dpg.set_value("pattern_type", self._pattern_label())
        dpg.set_value("pattern_help", PATTERN_HELP[split])
        for tool in self.tools:
            if tool.header is not None:
                dpg.configure_item(tool.header, show=("split" if split else "single") in tool.modes)
        if self.job is None or self.job.state != "running":
            dpg.configure_item("run_btn", label=self._run_label())

    def _update_preview_tip(self) -> None:
        s = self.settings
        dpg.set_value("preview_tip",
                      f"Quick coarse run to check the setup: {s['preview.voxel_size']:g} mm voxels, "
                      f"{s['preview.tile_size']:g} mm tiles (Settings > Preview). Saved as "
                      f"<output>_preview, so the final pattern is never overwritten.")

    def on_setting_changed(self, key: str) -> None:
        if key.startswith("preview.") or key == "*":
            self._update_preview_tip()
        if key in ("split.enabled", "*"):
            self.apply_pattern_type()
        for tool in self.tools:
            tool.on_settings_changed(key)
        if key in ("voxel.draft_angle_deg", "split.enabled", "*"):
            self.refresh_scene()

    # -- run -------------------------------------------------------------------
    @staticmethod
    def preview_path(out: str | Path) -> Path:
        out = Path(out)
        return out.with_name(f"{out.stem}_preview{out.suffix or '.stl'}")

    def make_job(self, preview: bool = False, detail: bool = False) -> Job | None:
        """The job for the current setup. A preview uses the coarse preview voxel and
        tile sizes and writes <stem>_preview (own work folder), so it never touches the
        final pattern's files. A detail preview uses the final settings over the cells
        picked in the Detail preview panel and writes <stem>_detail."""
        if self.mesh is None:
            self.log("Open a mesh first")
            return None
        if not self.project.output_path:
            self.log("Choose an output file first")
            return None
        s = self.settings.copy()
        out = Path(self.project.output_path)
        work = None
        if preview:
            s["voxel.voxel_size"] = s["preview.voxel_size"]
            s["tiling.tile_size"] = s["preview.tile_size"]
            out = self.preview_path(out)
            if s["paths.work_dir"]:
                work = Path(s["paths.work_dir"]) / "preview"
        elif detail:
            out = out.with_name(f"{out.stem}_detail{out.suffix or '.stl'}")
            if s["paths.work_dir"]:
                work = Path(s["paths.work_dir"]) / "detail"
        s["mesh.input_file"] = self.project.mesh_path
        s["mesh.output_file"] = str(out)
        from ..core.pipeline import Job
        job = Job(s, Path(self.project.mesh_path), out, work_dir=work)
        job.extras["preview"] = preview
        job.extras["detail"] = detail and not preview
        job.extras["transform"] = self.project.full_transform()
        for tool in self.tools:
            if hasattr(tool, "contribute_job"):
                if tool.contribute_job(job) is False:
                    return None
        return job

    def cmd_run(self, *_, preview: bool = False, detail: bool = False):
        if self.job is not None and self.job.state == "running":
            return
        if dpg.does_item_exist("preflight_win"):
            return
        job = self.make_job(preview, detail)
        if job is None:
            return
        if detail:
            # a look at the surface: the pin checks are for the whole pattern
            self._start_job(job)
            return
        if preview and self.settings["preview.voxel_size"] <= self.settings["voxel.voxel_size"]:
            self.log(f"Note: the preview voxel ({self.settings['preview.voxel_size']:g} mm) is not "
                     f"coarser than the final one ({self.settings['voxel.voxel_size']:g} mm), so "
                     f"the preview is no faster")
        problems = []
        for tool in self.tools:
            if hasattr(tool, "preflight"):
                problems += tool.preflight(job)
        if problems:
            for p in problems:
                self.log("WARNING: " + p)
            self._confirm_run(job, problems)
            return
        self._start_job(job)

    def _confirm_run(self, job, problems: list[str]) -> None:
        """Modal warning before a run that would produce a flawed pattern."""
        def close():
            if dpg.does_item_exist("preflight_win"):
                dpg.delete_item("preflight_win")

        def go():
            close()
            self._start_job(job)

        vw, vh = dpg.get_viewport_client_width(), dpg.get_viewport_client_height()
        w = 520
        with dpg.window(tag="preflight_win", label="Check before generating", modal=True,
                        no_collapse=True, no_resize=True, width=w, pos=(max((vw - w) // 2, 0),
                                                                        max(vh // 3, 0)),
                        on_close=close):
            dpg.add_text("Problems with the locating pins or screw holes:", color=theme.ERR)
            dpg.add_spacer(height=4)
            for p in problems:
                dpg.add_text("- " + p, wrap=w - 30)
            dpg.add_spacer(height=6)
            dpg.add_text("Move them to a thicker spot (Locating pins / Screw holes panels), "
                         "make the holes shallower, or generate anyway.",
                         color=theme.TEXT_DIM, wrap=w - 30)
            dpg.add_spacer(height=6)
            with dpg.group(horizontal=True):
                dpg.add_button(label="Cancel", width=120, callback=lambda *_: close())
                dpg.add_button(label="Generate anyway", width=160, callback=lambda *_: go())

    def _start_job(self, job) -> None:
        self.clear_log()
        s = job.settings
        kind = "PREVIEW" if job.extras.get("preview") else \
            "DETAIL PREVIEW" if job.extras.get("detail") else "FINAL"
        self.log(f"{kind}: {s['voxel.voxel_size']:g} mm voxels, {s['tiling.tile_size']:g} mm "
                 f"tiles -> {job.output_path}")
        self.job = JobThread(job)
        self.job.start()
        dpg.configure_item("run_btn", enabled=False,
                           label="Previewing..." if job.extras.get("preview") or
                           job.extras.get("detail") else "Working...")
        dpg.configure_item("preview_btn", enabled=False)
        self._detail_tool().set_running(True)
        dpg.configure_item("cancel_btn", enabled=True)

    def cmd_cancel(self, *_):
        if self.job:
            self.job.cancel()

    def _poll_job(self) -> None:
        if self.job is None:
            return
        for kind, payload in self.job.drain():
            if kind == "log":
                self.log(payload)
            elif kind == "progress":
                stage, frac = payload
                dpg.set_value("progress", frac)
                dpg.configure_item("progress", overlay=f"{stage}  {frac * 100:.0f}%")
            elif kind == "finished":
                dpg.configure_item("run_btn", enabled=True, label=self._run_label())
                dpg.configure_item("preview_btn", enabled=True)
                dpg.configure_item("cancel_btn", enabled=False)
                self._detail_tool().set_running(False)
                dpg.configure_item("progress", overlay={"done": "Done", "failed": "Failed",
                                                        "cancelled": "Cancelled"}[payload])
                if payload == "done":
                    self.show_results(self.job.outputs,
                                      in_place=bool(self.job.pipeline.job.extras.get("detail")))

    def _detail_tool(self):
        return next(t for t in self.tools if t.key == "detail")

    def show_results(self, paths: list[Path], in_place: bool = False) -> None:
        """Show finished outputs. Split halves go side by side; with `in_place` (detail
        previews) every piece goes where it sits on the input in the oriented frame -
        the bottom half turned back over - so Input / Result compare the same spot."""
        r = self.viewport.renderer
        for name, _ in self.results:
            r.remove(name)
        self.results = []
        x_off = 0.0
        import trimesh
        for i, p in enumerate(paths):
            try:
                m = trimesh.load(p, force="mesh")
            except Exception as e:
                self.log(f"ERROR: could not load result {p}: {e}")
                continue
            name = f"result{i}"
            bottom = Path(p).stem.endswith("_bottom")
            layer = r.set_mesh(name, m.vertices, m.faces,
                               color=RESULT_COLORS[1 if bottom else 0] if in_place
                               else RESULT_COLORS[i % 2])
            model = np.eye(4, dtype=np.float32)
            if in_place:
                if bottom:                  # its own frame is (x, -y, -z)
                    model[1, 1] = model[2, 2] = -1.0
                    b = layer.bounds * np.array([1.0, -1.0, -1.0])
                    layer.bounds = np.array([b.min(axis=0), b.max(axis=0)])
            elif i > 0:
                # Lay multiple results (split halves) side by side.
                model[0, 3] = x_off - layer.bounds[0][0]
                layer.bounds = layer.bounds + np.array([model[0, 3], 0, 0])
            x_off = layer.bounds[1][0] + 0.1 * (layer.bounds[1][0] - layer.bounds[0][0])
            layer.model = model
            self.results.append((name, m))
        self._results_in_place = in_place and bool(self.results)
        if self.results:
            self.set_view_mode("result", fit=True)
        else:                       # nothing loaded: back to the input, toggle hidden
            self.set_view_mode("input")

    # ======================================================================
    # loop
    # ======================================================================
    def _on_key_up(self, sender, key) -> None:
        self._held_keys.discard(key)

    def _on_key(self, sender, key) -> None:
        # One action per physical press: DPG sends repeat presses while a key is held
        # (or stuck, see keys.py), and those must not repeat Ctrl+O, ortho toggle, ...
        if key in self._held_keys:
            return
        self._held_keys.add(key)
        if not keys.is_down(key):              # a phantom press of a key that is up
            return
        if keys.is_down(dpg.mvKey_ModCtrl):
            if key == dpg.mvKey_O:
                self.cmd_open_mesh()
            elif key == dpg.mvKey_S:
                self.cmd_save_project()
            return
        if self._typing():
            return
        if key == dpg.mvKey_F and self.viewport.hovered():
            self.fit_view()
        elif key == dpg.mvKey_O and self.viewport.hovered():
            self.set_ortho(not self.viewport.camera.ortho)
        elif key == dpg.mvKey_Escape:
            self.set_active_tool(None)
        elif self.active_tool is not None and hasattr(self.active_tool, "on_key"):
            self.active_tool.on_key(key)

    @staticmethod
    def _typing() -> bool:
        """True while a text/number input has keyboard focus (keys belong to it)."""
        try:
            item = dpg.get_focused_item()
            if not item or not dpg.does_item_exist(item):
                return False
            kind = dpg.get_item_info(item).get("type", "")
            return "Input" in kind and dpg.is_item_active(item)
        except Exception:
            return False

    def _show_help(self, *_):
        with dpg.window(label="Controls", modal=True, width=460, height=260, pos=(500, 300)):
            for line in ["Right-drag: orbit", "Middle-drag or Shift+Right-drag: pan",
                         "Wheel: zoom", "F: zoom to fit (mouse over viewport)",
                         "O: perspective / orthographic (mouse over viewport)",
                         "Left button: active tool (orbit when no tool)",
                         "Esc: leave the active tool", "Ctrl+O: open mesh    Ctrl+S: save project"]:
                dpg.add_text(line)

    def _load_autotest(self):
        """SPLITMOLD_AUTOTEST=script.py: script defines steps(app) - a generator that
        yields the number of frames to wait between UI actions (used for UI testing)."""
        import os
        p = os.environ.get("SPLITMOLD_AUTOTEST")
        if not p:
            return None
        ns: dict = {}
        exec(compile(Path(p).read_text(encoding="utf-8"), p, "exec"), ns)
        return ns["steps"](self)

    def screenshot(self, path: str) -> None:
        dpg.output_frame_buffer(file=path)

    def _on_exit(self, *_) -> None:
        if self.job is not None:
            self.job.cancel()

    def _vp_height(self) -> int:
        # negative = "fill the window except this many pixels" (log, handle, status bar)
        return -int(self.log_h + STATUS_H + SPLITTER_H + 14)

    def _update_splitter(self) -> None:
        """Resize the log while its drag handle is held."""
        if dpg.is_item_active("log_splitter"):
            y = dpg.get_mouse_pos(local=False)[1]
            if self._split_drag is None:
                self._split_drag = (y, self.log_h)
            y0, h0 = self._split_drag
            avail = dpg.get_viewport_client_height() - STATUS_H - 80
            h = min(max(h0 - (y - y0), LOG_MIN_H), max(avail - VP_MIN_H, LOG_MIN_H))
            if h != self.log_h:
                self.log_h = h
                dpg.configure_item("vp_area", height=self._vp_height())
        else:
            self._split_drag = None

    def _guarded(self, step) -> None:
        """Run one per-frame step; a bug in it is logged (once per message), not fatal."""
        try:
            step()
        except Exception as e:
            import traceback
            msg = f"ERROR in {getattr(step, '__name__', step)}: {type(e).__name__}: {e}"
            if msg not in self._reported_errors:
                self._reported_errors.add(msg)
                traceback.print_exc()
                self.log(msg + "  (see the console for details)")

    def _tick_tools(self) -> None:
        """Per-frame work of tools with background tasks (e.g. the parting plane search)."""
        for t in self.tools:
            if hasattr(t, "tick"):
                t.tick()

    def _releases_only(self, jobs) -> None:
        for job in jobs or []:
            if job and job[0] == self._on_key_up:
                self._on_key_up(*job[1:3])

    def _run_callbacks(self) -> None:
        """Run queued DPG callbacks; one failing callback is logged, never fatal."""
        jobs = dpg.get_callback_queue()
        if self._mute_frames > 0:
            # input that queued up while a dialog was open: stale, drop it (key releases
            # still count, so held keys are forgotten)
            self._mute_frames -= 1
            self._releases_only(jobs)
            return
        if not jobs:
            return
        import inspect
        import traceback
        for i, job in enumerate(jobs):
            if dialogs.generation[0] != self._dialog_gen:
                # a dialog just closed: drop the rest of this batch and the next few frames
                self._dialog_gen = dialogs.generation[0]
                self._mute_frames = DIALOG_MUTE_FRAMES
                self._releases_only(jobs[i:])
                break
            cb = job[0]
            if cb is None:
                continue
            args = job[1:4]
            try:
                try:
                    ps = inspect.signature(cb).parameters.values()
                    n = 3 if any(p.kind == p.VAR_POSITIONAL for p in ps) else len(ps)
                except (TypeError, ValueError):
                    n = 3
                cb(*args[:n])
            except Exception as e:
                traceback.print_exc()
                self.log(f"ERROR: {type(e).__name__}: {e}")
        if dialogs.generation[0] != self._dialog_gen:
            self._dialog_gen = dialogs.generation[0]
            self._mute_frames = DIALOG_MUTE_FRAMES

    def run(self, path: str | None = None) -> int:
        self.build()
        preload.start()
        dpg.set_value("status_hint", "Loading libraries...")
        startup_path = path
        autotest = self._load_autotest()
        wait = 0
        while dpg.is_dearpygui_running():
            if not self._preload_reported and preload.ready():
                self._preload_reported = True
                self.update_status()
                for err in preload.errors():
                    self.log(f"ERROR: could not import {err}")
                if startup_path:          # opened from the command line: load it now
                    p, startup_path = startup_path, None
                    if is_project_file(p):
                        self.open_project(p)
                    else:
                        self.project = Project(mesh_path=p)
                        self.load_mesh(p)
                        self.on_setting_changed("*")
            if autotest is not None:
                if wait > 0:
                    wait -= 1
                else:
                    try:
                        wait = next(autotest) or 0
                    except StopIteration:
                        autotest = None
            self._guarded(keys.unstick)        # keys released inside a native dialog
            self._run_callbacks()
            for step in (self._update_splitter, self._poll_job, self.viewport.tick,
                         self._update_grab_hint, self._tick_tools):
                self._guarded(step)
            self._flush_log()
            dpg.render_dearpygui_frame()
            if self._log_scroll:
                # the scroll range updates a frame after the text grows, so pin for 2 frames
                dpg.set_y_scroll("log", dpg.get_y_scroll_max("log"))
                self._log_scroll -= 1
        self._on_exit()          # queued exit callbacks don't run once the loop has ended
        dpg.destroy_context()
        return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    return App().run(argv[0] if argv else None)
