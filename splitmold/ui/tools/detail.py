"""Detail preview: run the full-resolution pipeline over a few cells of the tile grid.

The cells are exactly the tiles a full run makes there (the grid sits on multiples of
the tile size, see core.tiling.grid_lines), so the detail is what the final pattern
will have; the region job only skips the other tiles.
"""
from __future__ import annotations

import numpy as np
import dearpygui.dearpygui as dpg

from .. import theme
from .base import Tool

OVERLAYS = ("detail_grid", "detail_sel", "detail_sel_edge")


class DetailTool(Tool):
    key = "detail"
    label = "Detail preview"
    hint = ("Drag across the grid: select the detail area  |  Right-drag orbit  |  "
            "Esc: done")

    def __init__(self, app):
        super().__init__(app)
        self.cells: tuple[int, int, int, int] | None = None
        self._anchor: tuple[int, int] | None = None

    # ------------------------------------------------------------------ panel
    def build(self, parent):
        with theme.section("Detail preview", parent, default_open=False) as (h, body):
            self.header = h
            dpg.add_text("Run the final settings over a small area to see how its details "
                         "turn out. The area is made of whole tiles, so it matches the "
                         "final pattern exactly.", color=theme.TEXT_DIM, wrap=360)
            with dpg.group(horizontal=True):
                self.btn = dpg.add_button(label="Select area", width=110,
                                          callback=lambda: self.app.set_active_tool(
                                              None if self.active else self))
                dpg.add_button(label="Clear", width=70, callback=self.cmd_clear)
                self.run_btn = dpg.add_button(label="Generate detail", width=-1,
                                              callback=lambda: self.app.cmd_run(detail=True))
            self.info = dpg.add_text("", wrap=360)
        self.update_info()

    # ------------------------------------------------------------------ geometry
    def tile_size(self) -> float:
        return float(self.app.settings["tiling.tile_size"])

    def plane_z(self) -> float:
        """Where the grid is drawn: the parting plane, or the base of a one-piece part."""
        if self.app.settings["split.enabled"]:
            return 0.0
        b = self.app.oriented_bounds()
        return float(b[0][2]) if b is not None else 0.0

    def _plane_point(self, vp, x, y):
        o, d = vp.ray(x, y)
        if abs(d[2]) < 1e-9:
            return None
        t = (self.plane_z() - o[2]) / d[2]
        return o + t * d if t > 0 else None

    def _cell(self, p) -> tuple[int, int]:
        ts = self.tile_size()
        return int(np.floor(p[0] / ts)), int(np.floor(p[1] / ts))

    def _grid_range(self):
        b = self.app.oriented_bounds()
        if b is None:
            return None
        ts = self.tile_size()
        return (int(np.floor(b[0][0] / ts)), int(np.ceil(b[1][0] / ts)) - 1,
                int(np.floor(b[0][1] / ts)), int(np.ceil(b[1][1] / ts)) - 1)

    def occupied_cells(self) -> set[tuple[int, int]]:
        """Grid cells the part reaches (each becomes a tile). Cached per orientation."""
        m = self.app.oriented_mesh()
        if m is None:
            return set()
        ts = self.tile_size()
        key = (getattr(self.app, "_om_key", None), ts)
        if getattr(self, "_occ_key", None) == key:
            return self._occ
        self._occ_key, self._occ = key, self._occupied(m, ts)
        return self._occ

    @staticmethod
    def _occupied(m, ts: float) -> set[tuple[int, int]]:
        tri = m.triangles[:, :, :2]
        lo = np.floor(tri.min(axis=1) / ts).astype(int)
        hi = np.floor(tri.max(axis=1) / ts).astype(int)
        cells = set(map(tuple, np.unique(lo, axis=0)))
        big = np.flatnonzero((hi != lo).any(axis=1))       # triangles spanning cells
        for i in big:
            for kx in range(lo[i, 0], hi[i, 0] + 1):
                for ky in range(lo[i, 1], hi[i, 1] + 1):
                    cells.add((kx, ky))
        return cells

    # ------------------------------------------------------------------ commands
    def cmd_clear(self, *_):
        self.cells = None
        self.update_info()
        self.update_overlays()

    def contribute_job(self, job):
        if job.extras.get("detail"):
            if self.cells is None:
                self.app.log("Detail preview: select an area first (Select area, then drag "
                             "across the grid)")
                return False
            job.extras["region"] = self.cells
        return True

    # ------------------------------------------------------------------ viewport
    def activate(self):
        super().activate()
        dpg.bind_item_theme(self.btn, self.app.themes["active_tool"])
        dpg.configure_item(self.btn, label="Done")
        self.update_overlays()

    def deactivate(self):
        super().deactivate()
        dpg.bind_item_theme(self.btn, 0)
        dpg.configure_item(self.btn, label="Select area")
        self.update_overlays()

    def on_press(self, vp, x, y, mods):
        p = self._plane_point(vp, x, y)
        if p is None or self.app.mesh is None:
            return False
        self._anchor = self._cell(p)
        self._set(self._anchor, self._anchor)
        return True

    def on_drag(self, vp, x, y, mods):
        if self._anchor is None:
            return
        p = self._plane_point(vp, x, y)
        if p is not None:
            self._set(self._anchor, self._cell(p))

    def on_release(self, vp, x, y, mods):
        self._anchor = None

    def _set(self, a, b):
        cells = (min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]))
        if cells != self.cells:
            self.cells = cells
            self.update_info()
            self.update_overlays()

    # ------------------------------------------------------------------ display
    def update_info(self):
        if not dpg.does_item_exist(self.info):
            return
        s = self.app.settings
        if self.cells is None:
            dpg.set_value(self.info, "No area selected.")
            dpg.configure_item(self.info, color=theme.TEXT_DIM)
            return
        kx0, kx1, ky0, ky1 = self.cells
        ts = self.tile_size()
        occ = self.occupied_cells()
        n = sum(1 for c in occ if kx0 <= c[0] <= kx1 and ky0 <= c[1] <= ky1)
        nx, ny = kx1 - kx0 + 1, ky1 - ky0 + 1
        halves = " per half" if s["split.enabled"] else ""
        txt = (f"{nx} x {ny} cells = {nx * ts:g} x {ny * ts:g} mm: {n} of the part's "
               f"{len(occ)} tiles{halves}, at {s['voxel.voxel_size']:g} mm voxels.")
        if n == 0:
            txt += "  The area misses the part."
        elif len(occ) and n >= 0.5 * len(occ):
            txt += "  That is most of the part - a full run costs little more."
        dpg.set_value(self.info, txt)
        dpg.configure_item(self.info, color=theme.ERR if n == 0 else theme.TEXT)

    def update_overlays(self):
        app = self.app
        r = app.viewport.renderer
        rng = self._grid_range()
        if app.mesh is None or rng is None or not (self.active or self.cells):
            for name in OVERLAYS:
                r.remove(name)
            app.viewport.dirty = True
            return
        ts, z = self.tile_size(), self.plane_z() + 0.02
        if self.active:
            kx0, kx1, ky0, ky1 = rng
            kx0, kx1, ky0, ky1 = kx0 - 1, kx1 + 1, ky0 - 1, ky1 + 1
            segs = []
            for kx in range(kx0, kx1 + 2):
                segs += [[kx * ts, ky0 * ts, z], [kx * ts, (ky1 + 1) * ts, z]]
            for ky in range(ky0, ky1 + 2):
                segs += [[kx0 * ts, ky * ts, z], [(kx1 + 1) * ts, ky * ts, z]]
            r.set_overlay("detail_grid", np.array(segs), "lines", (0.45, 0.70, 1.0, 1.0),
                          depth_test=True)
        else:
            r.remove("detail_grid")
        if self.cells:
            kx0, kx1, ky0, ky1 = self.cells
            x0, x1, y0, y1 = kx0 * ts, (kx1 + 1) * ts, ky0 * ts, (ky1 + 1) * ts
            quad = np.array([[x0, y0, z], [x1, y0, z], [x1, y1, z],
                             [x0, y0, z], [x1, y1, z], [x0, y1, z]])
            r.set_overlay("detail_sel", quad, "tris", (0.35, 0.65, 1.0, 0.22))
            ring = np.array([[x0, y0, z], [x1, y0, z], [x1, y0, z], [x1, y1, z],
                             [x1, y1, z], [x0, y1, z], [x0, y1, z], [x0, y0, z]])
            r.set_overlay("detail_sel_edge", ring, "lines", (0.35, 0.75, 1.0, 1.0),
                          depth_test=False)
        else:
            r.remove("detail_sel")
            r.remove("detail_sel_edge")
        show = app.view_mode == "input" or not app.results
        for name in OVERLAYS:
            if name in r.overlays:
                r.overlays[name].visible = show
        app.viewport.dirty = True

    def set_running(self, running: bool):
        if dpg.does_item_exist(self.run_btn):
            dpg.configure_item(self.run_btn, enabled=not running)

    # ------------------------------------------------------------------ hooks
    def on_mesh_loaded(self):
        self.cells = None
        self.update_info()
        self.update_overlays()

    def on_orientation_changed(self):
        self.update_overlays()

    def on_settings_changed(self, key):
        if key in ("tiling.tile_size", "*"):
            # a different grid: the old cells are different areas now
            if key == "tiling.tile_size":
                self.cells = None
            self.update_overlays()
        if key in ("tiling.tile_size", "voxel.voxel_size", "split.enabled", "*"):
            self.update_info()
