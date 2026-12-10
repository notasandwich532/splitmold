"""Break-through pre-check for pins, and the viewport surviving a tool that turns
itself off on click (the "lay face on bed" crash)."""
import trimesh

from splitmold.core.features import make_feature
from splitmold.core.features.placement import break_through, half_thickness


def _slab(top, bottom):
    """A 40x20 box spanning z = -bottom .. top (parting plane at z = 0)."""
    m = trimesh.creation.box(extents=[40, 20, top + bottom])
    m.apply_translation([0, 0, (top - bottom) / 2])
    return m


def _pins_cfg(depth):
    return {"type": "blind_hole", "diameter": 5.0, "depth": depth, "clearance": 0.2,
            "chamfer": 0.5}


def test_thickness_of_each_half():
    th = half_thickness(_slab(12, 4), [(0, 0)], radius=2.0)
    assert abs(th[0]["top"] - 12) < 1e-6 and abs(th[0]["bottom"] - 4) < 1e-6


def test_break_through_flags_only_the_thin_half():
    f = make_feature(_pins_cfg(8.0))
    bad = break_through(_slab(12, 4), [(0, 0), (10, 0)], f)
    assert sorted(bad) == [(0, "bottom", 4.0), (1, "bottom", 4.0)]
    assert break_through(_slab(12, 12), [(0, 0)], f) == []


def test_pin_hanging_over_the_edge_counts_as_zero_thickness():
    f = make_feature(_pins_cfg(3.0))
    bad = break_through(_slab(10, 10), [(19.5, 0)], f)   # ring pokes past x = 20
    assert {h for _, h, _ in bad} == {"top", "bottom"}


class _Tool:
    """Mimics "pick a face to lay on the bed": finishes and deactivates on press."""
    def __init__(self, vp):
        self.vp, self.events = vp, []

    def on_press(self, vp, x, y, mods):
        self.events.append("press")
        vp.tool = None
        return True

    def on_drag(self, *a):
        self.events.append("drag")

    def on_release(self, *a):
        self.events.append("release")


def test_viewport_survives_tool_that_switches_itself_off(monkeypatch):
    from splitmold.ui.viewport import widget

    vp = widget.Viewport.__new__(widget.Viewport)
    vp._img, vp._drag, vp._drag_tool, vp._last, vp.mouse_px = 1, None, None, (0, 0), None
    vp.tool = _Tool(vp)
    tool = vp.tool
    buttons = {"L": True}
    monkeypatch.setattr(vp, "_local_mouse", lambda: (10.0, 10.0))
    monkeypatch.setattr(vp, "hovered", lambda: True)
    monkeypatch.setattr(widget.Viewport, "mods", staticmethod(lambda: {}))
    monkeypatch.setattr(widget.dpg, "is_mouse_button_down",
                        lambda b: buttons["L"] and b == widget.dpg.mvMouseButton_Left)
    vp._handle_mouse()          # press: tool turns itself off
    vp._handle_mouse()          # still held: used to call None.on_drag
    buttons["L"] = False
    vp._handle_mouse()          # release
    assert tool.events == ["press"] and vp._drag is None
