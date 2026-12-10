"""Base class for left-panel tools that may also take over the viewport mouse."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..app import App
    from ..viewport.widget import Viewport


class Tool:
    key = "tool"
    label = "Tool"
    hint = ""                     # status-bar help while the tool is active
    modes = ("single", "split")   # pattern types this tool's panel is shown for

    def __init__(self, app: "App"):
        self.app = app
        self.active = False
        self.header = None        # the tool's collapsing header (shown/hidden per pattern type)

    # -- panel ---------------------------------------------------------------
    def build(self, parent: int | str) -> None:
        """Create this tool's widgets in the Prepare tab."""

    # -- lifecycle -------------------------------------------------------------
    def activate(self) -> None:
        self.active = True

    def deactivate(self) -> None:
        self.active = False

    def on_mesh_loaded(self) -> None:
        """A new input mesh (or project) was loaded."""

    def on_settings_changed(self, key: str) -> None:
        pass

    def on_orientation_changed(self) -> None:
        pass

    # -- viewport (only while active) ------------------------------------------
    def on_press(self, vp: "Viewport", x: float, y: float, mods: dict) -> bool:
        return False

    def on_drag(self, vp: "Viewport", x: float, y: float, mods: dict) -> None:
        pass

    def on_release(self, vp: "Viewport", x: float, y: float, mods: dict) -> None:
        pass

    def on_hover(self, vp: "Viewport", x: float, y: float, mods: dict) -> None:
        pass
