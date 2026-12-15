"""Dear PyGui widget showing the offscreen renderer, with slicer-style navigation.

Mouse: right-drag orbit, middle-drag (or shift+right) pan, wheel zoom.
Left button goes to the active tool. With no tool, a left press first goes to the
grabbers (things that can be dragged any time, such as pins); otherwise left-drag orbits.
"""
from __future__ import annotations

from typing import Protocol

import dearpygui.dearpygui as dpg
import numpy as np

from .camera import OrbitCamera
from .renderer import Renderer


class ViewportTool(Protocol):
    def on_press(self, vp: "Viewport", x: float, y: float, mods: dict) -> bool: ...
    def on_drag(self, vp: "Viewport", x: float, y: float, mods: dict) -> None: ...
    def on_release(self, vp: "Viewport", x: float, y: float, mods: dict) -> None: ...
    def on_hover(self, vp: "Viewport", x: float, y: float, mods: dict) -> None: ...


class Viewport:
    def __init__(self, parent: int | str):
        self.parent = parent
        self.renderer = Renderer(640, 480)
        self.camera = OrbitCamera()
        self.tool: ViewportTool | None = None
        # Asked, in order, while no tool is active: grab(vp, x, y, mods) -> bool takes the
        # press (then on_drag / on_release follow); hover(vp, x, y, mods) -> bool says
        # whether something grabbable is under the mouse.
        self.grabbers: list = []
        self.dirty = True
        self._drag: str | None = None     # "orbit" | "pan" | "tool" | "consumed"
        self._drag_tool = None            # the tool that started a "tool" drag
        self._last = (0.0, 0.0)
        self._registry = dpg.add_texture_registry()
        # Create the image now so overlay widgets added later draw on top of it.
        self._tex = dpg.add_raw_texture(16, 16, np.zeros(16 * 16 * 4, dtype=np.float32),
                                        format=dpg.mvFormat_Float_rgba, parent=self._registry)
        self._img = dpg.add_image(self._tex, parent=self.parent, width=16, height=16, pos=(0, 0))
        self._tex_size = (16, 16)
        self.mouse_px: tuple[float, float] | None = None
        self.grab_hover = False           # a grabber has something under the mouse
        with dpg.handler_registry():
            dpg.add_mouse_wheel_handler(callback=self._on_wheel)

    # -- texture management ------------------------------------------------------
    def _ensure_size(self) -> None:
        w, h = dpg.get_item_rect_size(self.parent)
        w, h = int(w), int(h)
        if w < 16 or h < 16:
            return
        if (w, h) == self._tex_size:
            return
        self.renderer.resize(w, h)
        old_tex = self._tex
        self._tex = dpg.add_raw_texture(w, h, np.zeros(w * h * 4, dtype=np.float32),
                                        format=dpg.mvFormat_Float_rgba, parent=self._registry)
        dpg.configure_item(self._img, texture_tag=self._tex, width=w, height=h)
        dpg.delete_item(old_tex)
        self._tex_size = (w, h)
        self.dirty = True

    # -- per-frame -----------------------------------------------------------------
    def tick(self) -> None:
        self._ensure_size()
        if self._img is None:
            return
        self._handle_mouse()
        if self.dirty:
            self.dirty = False
            dpg.set_value(self._tex, self.renderer.render(self.camera))

    def _local_mouse(self) -> tuple[float, float]:
        mx, my = dpg.get_mouse_pos(local=False)
        ix, iy = dpg.get_item_rect_min(self._img)
        return mx - ix, my - iy

    @staticmethod
    def mods() -> dict:
        from .. import keys               # stuck-key safe (see ui/keys.py)
        return keys.mods()

    def hovered(self) -> bool:
        return self._img is not None and dpg.is_item_hovered(self._img)

    def _handle_mouse(self) -> None:
        x, y = self._local_mouse()
        mods = self.mods()
        L = dpg.is_mouse_button_down(dpg.mvMouseButton_Left)
        R = dpg.is_mouse_button_down(dpg.mvMouseButton_Right)
        M = dpg.is_mouse_button_down(dpg.mvMouseButton_Middle)
        hovered = self.hovered()
        self.mouse_px = (x, y) if hovered else None

        if self._drag is None:
            if not hovered:
                return
            if R:
                self._drag = "pan" if mods["shift"] else "orbit"
            elif M:
                self._drag = "pan"
            elif L:
                tool = self.tool
                if tool is not None and tool.on_press(self, x, y, mods):
                    # A tool may finish on the click itself and switch itself off
                    # (e.g. "pick face"); the rest of the drag then belongs to nobody.
                    self._drag = "tool" if self.tool is tool else "consumed"
                    self._drag_tool = tool
                elif tool is None and (g := self._grabber_at(x, y, mods)) is not None:
                    self._drag = "grab"
                    self._drag_tool = g
                else:
                    self._drag = "orbit"
            elif self.tool is not None:
                self.tool.on_hover(self, x, y, mods)
            else:
                self.grab_hover = any(g.hover(self, x, y, mods) for g in self.grabbers)
            self._last = (x, y)
            return

        dx, dy = x - self._last[0], y - self._last[1]
        self._last = (x, y)
        if self._drag == "grab":
            if L:
                self._drag_tool.on_drag(self, x, y, mods)
            else:
                self._drag_tool.on_release(self, x, y, mods)
                self._drag = None
                self._drag_tool = None
            return
        if self._drag in ("tool", "consumed"):
            tool = self._drag_tool if self._drag == "tool" else None
            if tool is not None and tool is not self.tool:
                tool = None                  # switched off mid-drag: stop sending it events
            if L:
                if tool is not None:
                    tool.on_drag(self, x, y, mods)
            else:
                if tool is not None:
                    tool.on_release(self, x, y, mods)
                self._drag = None
                self._drag_tool = None
            return
        still = R or M or L
        if not still:
            self._drag = None
            return
        if dx or dy:
            if self._drag == "orbit":
                self.camera.orbit(dx, dy)
            else:
                self.camera.pan(dx, dy, self.renderer.h)
            self.dirty = True

    def _grabber_at(self, x, y, mods):
        for g in self.grabbers:
            if g.grab(self, x, y, mods):
                return g
        return None

    def dragging_grab(self) -> bool:
        return self._drag == "grab"

    def _on_wheel(self, sender, delta) -> None:
        if self.hovered():
            self.camera.zoom(float(delta))
            self.dirty = True

    # -- helpers for tools -------------------------------------------------------------
    def pick(self, layer: str, x: float, y: float, radius: float = 0.0):
        return self.renderer.pick(self.camera, layer, x, y, radius)

    def ray(self, x: float, y: float):
        return self.camera.ray(x, y, self.renderer.w, self.renderer.h)

    def fit(self, bounds) -> None:
        self.camera.fit(bounds)
        self.dirty = True

    def preset(self, name: str) -> None:
        self.camera.preset(name)
        self.dirty = True
