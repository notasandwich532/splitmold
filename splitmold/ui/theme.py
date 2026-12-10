"""Dark slicer-style theme and fonts for Dear PyGui."""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path

import dearpygui.dearpygui as dpg

ACCENT = (255, 138, 31)          # molten orange
ACCENT_HOVER = (255, 163, 77)
ACCENT_DIM = (160, 88, 24)
BG = (24, 25, 28)
PANEL = (32, 34, 38)
FRAME = (44, 46, 52)
FRAME_HOVER = (56, 59, 66)
BORDER = (58, 61, 68)
SECTION_BG = (39, 41, 47)        # body of an expanded section: between PANEL and FRAME
TEXT = (222, 224, 228)
TEXT_DIM = (140, 144, 152)
OK = (90, 200, 120)
WARN = (240, 190, 70)
ERR = (235, 90, 80)

HEADER = FRAME                   # collapsing section headers
MENU_BG = (30, 31, 35)
LOG_BG = (20, 21, 24)
VIEWPORT_BG = (17, 18, 20)
VP_TEXT: tuple | None = None        # overlay on the 3D view; None = TEXT / FRAME / BORDER
VP_FRAME: tuple | None = None
VP_BORDER: tuple | None = None
HEADER_TEXT: tuple | None = None   # None = TEXT
FONT_SIZE = 17
BODY_FONT: str | None = None       # None = the platform default (Segoe UI on Windows)
BOLD_HEADERS = False
FRAME_BORDER = 0
FRAME_PADDING = (8, 5)
ITEM_SPACING = (8, 7)
LEFT_W = 400                       # left panel width
LABEL_W = 150                      # settings label column

RESET_GLYPH = "R"        # replaced with an arrow once a font with that glyph is loaded

# Look presets (readability trials). Each overrides the module values above.
_CONTRAST = dict(TEXT=(240, 242, 245), TEXT_DIM=(172, 177, 186), FRAME=(52, 55, 62),
                 FRAME_HOVER=(66, 70, 79), BORDER=(80, 84, 94), SECTION_BG=(37, 39, 44),
                 HEADER=(50, 53, 60), FRAME_BORDER=1, BOLD_HEADERS=True)
PRESETS: dict[str, dict] = {
    "current": {},
    "contrast": _CONTRAST,
    "semibold": {**_CONTRAST, "BODY_FONT": "C:/Windows/Fonts/seguisb.ttf"},
    "large": {**_CONTRAST, "FONT_SIZE": 19, "LEFT_W": 460, "LABEL_W": 175,
              "FRAME_PADDING": (9, 6), "ITEM_SPACING": (8, 8)},
    "slate": dict(BG=(35, 39, 47), PANEL=(44, 49, 58), FRAME=(61, 67, 79),
                  FRAME_HOVER=(75, 82, 96), BORDER=(90, 98, 112), SECTION_BG=(52, 57, 67),
                  HEADER=(62, 68, 80), MENU_BG=(40, 44, 53), LOG_BG=(30, 34, 41),
                  TEXT=(234, 237, 242), TEXT_DIM=(165, 172, 184), HEADER_TEXT=ACCENT_HOVER,
                  BOLD_HEADERS=True, FRAME_BORDER=1),
    "light": dict(BG=(226, 228, 232), PANEL=(241, 242, 245), FRAME=(255, 255, 255),
                  FRAME_HOVER=(232, 235, 240), BORDER=(190, 194, 202),
                  SECTION_BG=(233, 235, 239), HEADER=(222, 225, 231), MENU_BG=(234, 236, 240),
                  LOG_BG=(250, 250, 252), TEXT=(28, 30, 34), TEXT_DIM=(96, 101, 110),
                  ACCENT=(232, 112, 10), ACCENT_DIM=(250, 196, 150), WARN=(176, 112, 0),
                  ERR=(200, 45, 35), OK=(30, 140, 70), HEADER_TEXT=(150, 70, 0), VP_TEXT=(222, 224, 228),
                  VP_FRAME=(44, 46, 52), VP_BORDER=(70, 74, 82),
                  BOLD_HEADERS=True, FRAME_BORDER=1),
}
PRESET = "current"


def use_preset(name: str) -> None:
    """Apply a look preset (before the UI is built)."""
    global PRESET
    if name not in PRESETS:
        return
    globals().update(PRESETS[name])
    PRESET = name


def _preset_from_env() -> None:
    import os
    # "contrast" is the house look; SPLITMOLD_THEME picks another preset to compare.
    use_preset(os.environ.get("SPLITMOLD_THEME", "").strip().lower() or "contrast")


_preset_from_env()
_FONTS: dict = {}

_FONT_CANDIDATES = {
    "win32": ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"],
    "linux": ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/TTF/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
              "/usr/share/fonts/noto/NotoSans-Regular.ttf",
              "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf"],
    "darwin": ["/System/Library/Fonts/Supplemental/Arial.ttf"],
}
_BOLD = {
    "win32": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "linux": ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"],
}


def _first(paths: list[str]) -> str | None:
    bundled = Path(__file__).with_name("fonts")
    for p in sorted(bundled.glob("*.ttf")) if bundled.exists() else []:
        return str(p)
    for p in paths:
        if Path(p).exists():
            return p
    return None


def load_fonts(size: int | None = None) -> dict[str, int | None]:
    size = size or FONT_SIZE
    plat = "linux" if sys.platform.startswith("linux") else sys.platform
    fonts: dict[str, int | None] = {"body": None, "bold": None, "big": None}
    with dpg.font_registry():
        reg = (BODY_FONT if BODY_FONT and Path(BODY_FONT).exists()
               else _first(_FONT_CANDIDATES.get(plat, [])))
        if reg:
            fonts["body"] = dpg.add_font(reg, size)   # glyph ranges are automatic in DPG 2
        bold = _first(_BOLD.get(plat, [])) or reg
        if bold:
            fonts["bold"] = dpg.add_font(bold, size)
            fonts["big"] = dpg.add_font(bold, size + 7)
    if fonts["body"]:
        global RESET_GLYPH
        dpg.bind_font(fonts["body"])
        RESET_GLYPH = "«"
    _FONTS.update(fonts)
    return fonts


def apply_theme() -> dict[str, int]:
    themes = {}
    with dpg.theme() as glob:
        with dpg.theme_component(dpg.mvAll):
            c = dpg.add_theme_color
            c(dpg.mvThemeCol_WindowBg, BG)
            c(dpg.mvThemeCol_ChildBg, PANEL)
            c(dpg.mvThemeCol_PopupBg, PANEL)
            c(dpg.mvThemeCol_MenuBarBg, MENU_BG)
            c(dpg.mvThemeCol_Border, BORDER)
            c(dpg.mvThemeCol_FrameBg, FRAME)
            c(dpg.mvThemeCol_FrameBgHovered, FRAME_HOVER)
            c(dpg.mvThemeCol_FrameBgActive, FRAME_HOVER)
            c(dpg.mvThemeCol_TitleBg, PANEL)
            c(dpg.mvThemeCol_TitleBgActive, PANEL)
            c(dpg.mvThemeCol_Text, TEXT)
            c(dpg.mvThemeCol_TextDisabled, TEXT_DIM)
            c(dpg.mvThemeCol_Button, FRAME)
            c(dpg.mvThemeCol_ButtonHovered, FRAME_HOVER)
            c(dpg.mvThemeCol_ButtonActive, ACCENT_DIM)
            c(dpg.mvThemeCol_Header, HEADER)
            c(dpg.mvThemeCol_HeaderHovered, FRAME_HOVER)
            c(dpg.mvThemeCol_HeaderActive, ACCENT_DIM)
            c(dpg.mvThemeCol_CheckMark, ACCENT)
            c(dpg.mvThemeCol_SliderGrab, ACCENT)
            c(dpg.mvThemeCol_SliderGrabActive, ACCENT_HOVER)
            c(dpg.mvThemeCol_Tab, PANEL)
            c(dpg.mvThemeCol_TabHovered, FRAME_HOVER)
            c(dpg.mvThemeCol_TabSelected, FRAME)
            c(dpg.mvThemeCol_TabSelectedOverline, ACCENT)
            c(dpg.mvThemeCol_PlotHistogram, ACCENT)
            c(dpg.mvThemeCol_Separator, BORDER)
            c(dpg.mvThemeCol_ScrollbarBg, PANEL)
            c(dpg.mvThemeCol_ScrollbarGrab, FRAME_HOVER)
            c(dpg.mvThemeCol_TextSelectedBg, (*ACCENT_DIM, 160))
            s = dpg.add_theme_style
            s(dpg.mvStyleVar_WindowRounding, 0)
            s(dpg.mvStyleVar_ChildRounding, 6)
            s(dpg.mvStyleVar_FrameRounding, 5)
            s(dpg.mvStyleVar_GrabRounding, 5)
            s(dpg.mvStyleVar_PopupRounding, 6)
            s(dpg.mvStyleVar_TabRounding, 5)
            s(dpg.mvStyleVar_ScrollbarRounding, 6)
            s(dpg.mvStyleVar_FramePadding, *FRAME_PADDING)
            s(dpg.mvStyleVar_ItemSpacing, *ITEM_SPACING)
            s(dpg.mvStyleVar_WindowPadding, 10, 10)
            s(dpg.mvStyleVar_WindowBorderSize, 0)
            s(dpg.mvStyleVar_ChildBorderSize, 0)
            s(dpg.mvStyleVar_FrameBorderSize, FRAME_BORDER)
    dpg.bind_theme(glob)
    themes["global"] = glob

    with dpg.theme() as primary:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button, ACCENT)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, ACCENT_HOVER)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, ACCENT_DIM)
            dpg.add_theme_color(dpg.mvThemeCol_Text, (20, 20, 22))
            dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 10, 9)
    themes["primary"] = primary

    with dpg.theme() as danger:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button, (150, 52, 46))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, ERR)
            dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 10, 9)
    themes["danger"] = danger

    with dpg.theme() as active_tool:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button, ACCENT_DIM)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, ACCENT)
    themes["active_tool"] = active_tool

    with dpg.theme() as viewport_child:
        with dpg.theme_component(dpg.mvAll):
            dpg.add_theme_color(dpg.mvThemeCol_ChildBg, VIEWPORT_BG)
            # the 3D view stays dark in every preset: its overlay buttons follow it
            dpg.add_theme_color(dpg.mvThemeCol_Text, VP_TEXT or TEXT)
            dpg.add_theme_color(dpg.mvThemeCol_Button, VP_FRAME or FRAME)
            dpg.add_theme_color(dpg.mvThemeCol_FrameBg, VP_FRAME or FRAME)
            dpg.add_theme_color(dpg.mvThemeCol_Border, VP_BORDER or BORDER)
            dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 0, 0)
            dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 0)
    themes["viewport"] = viewport_child

    with dpg.theme() as log_theme:
        with dpg.theme_component(dpg.mvAll):
            dpg.add_theme_color(dpg.mvThemeCol_ChildBg, LOG_BG)
            dpg.add_theme_style(dpg.mvStyleVar_ItemSpacing, 4, 1)
        with dpg.theme_component(dpg.mvInputText):
            # the read-only log text box blends into the panel
            dpg.add_theme_color(dpg.mvThemeCol_FrameBg, LOG_BG)
            dpg.add_theme_color(dpg.mvThemeCol_FrameBgHovered, LOG_BG)
            dpg.add_theme_color(dpg.mvThemeCol_FrameBgActive, LOG_BG)
            dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 0)
            dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 4, 2)
    themes["log"] = log_theme

    with dpg.theme() as splitter:
        with dpg.theme_component(dpg.mvButton):
            dpg.add_theme_color(dpg.mvThemeCol_Button, BORDER)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, ACCENT_DIM)
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, ACCENT)
            dpg.add_theme_style(dpg.mvStyleVar_FrameRounding, 2)
            dpg.add_theme_style(dpg.mvStyleVar_FramePadding, 0, 0)
    themes["splitter"] = splitter

    global _SECTION_THEME
    with dpg.theme() as section_body:
        with dpg.theme_component(dpg.mvChildWindow):
            dpg.add_theme_color(dpg.mvThemeCol_ChildBg, SECTION_BG)
            dpg.add_theme_style(dpg.mvStyleVar_WindowPadding, 8, 7)
            dpg.add_theme_style(dpg.mvStyleVar_ChildRounding, 5)
        with dpg.theme_component(dpg.mvAll):
            dpg.add_theme_color(dpg.mvThemeCol_Text, TEXT)   # not the header's colour
    themes["section"] = _SECTION_THEME = section_body

    # Reset buttons are blank and disabled while a setting is at its default: no box then.
    global RESET_THEME
    with dpg.theme() as reset_theme:
        with dpg.theme_component(dpg.mvButton, enabled_state=False):
            dpg.add_theme_color(dpg.mvThemeCol_Button, (0, 0, 0, 0))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonHovered, (0, 0, 0, 0))
            dpg.add_theme_color(dpg.mvThemeCol_ButtonActive, (0, 0, 0, 0))
            dpg.add_theme_style(dpg.mvStyleVar_FrameBorderSize, 0)
    themes["reset"] = RESET_THEME = reset_theme

    global _HEADER_THEME
    if HEADER_TEXT is not None:
        with dpg.theme() as header_theme:
            with dpg.theme_component(dpg.mvCollapsingHeader):
                dpg.add_theme_color(dpg.mvThemeCol_Text, HEADER_TEXT)
        themes["header"] = _HEADER_THEME = header_theme
    return themes


_SECTION_THEME: int | None = None
_HEADER_THEME: int | None = None
RESET_THEME: int | None = None


@contextmanager
def section(label: str, parent: int | str = 0, default_open: bool = False, **kw):
    """A collapsing header whose contents sit on a slightly lighter panel, so an expanded
    section stands out from the ones around it. Yields (header, body): add widgets to
    `body` (it is also the current container inside the `with`); show/hide `header`."""
    with dpg.collapsing_header(label=label, parent=parent, default_open=default_open,
                               **kw) as header:
        if _HEADER_THEME is not None:
            dpg.bind_item_theme(header, _HEADER_THEME)
        if BOLD_HEADERS and _FONTS.get("bold"):
            dpg.bind_item_font(header, _FONTS["bold"])
        with dpg.child_window(auto_resize_y=True, border=False, width=-1,
                              no_scrollbar=True) as body:
            if _SECTION_THEME is not None:
                dpg.bind_item_theme(body, _SECTION_THEME)
            if BOLD_HEADERS and _FONTS.get("body"):
                dpg.bind_item_font(body, _FONTS["body"])
            yield header, body
        dpg.add_spacer(height=2)
