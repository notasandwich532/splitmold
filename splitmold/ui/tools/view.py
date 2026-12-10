"""View options: overhang heatmap and legend."""
from __future__ import annotations

import dearpygui.dearpygui as dpg

from .. import theme
from .base import Tool


class ViewTool(Tool):
    key = "view"
    label = "View"

    def build(self, parent):
        with theme.section("View", parent, default_open=True) as (self.header, _):
            self.cb = dpg.add_checkbox(label="Overhang heatmap", default_value=self.app.heatmap,
                                       callback=lambda s, a: self.app.set_heatmap(a))
            with dpg.group(horizontal=True, indent=24):
                dpg.add_text("■", color=(230, 40, 40))
                dpg.add_text("undercut (will be filled)", color=theme.TEXT_DIM)
            with dpg.group(horizontal=True, indent=24):
                dpg.add_text("■", color=(242, 204, 64))
                dpg.add_text("wall steeper than draft angle", color=theme.TEXT_DIM)

    def sync_heatmap(self):
        dpg.set_value(self.cb, self.app.heatmap)
