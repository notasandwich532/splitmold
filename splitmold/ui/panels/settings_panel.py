"""Settings widgets generated from config.schema."""
from __future__ import annotations

from typing import Callable

import dearpygui.dearpygui as dpg

from ...config import FIELDS, SECTIONS, Field, Settings
from .. import theme
from ..dialogs import ask_open, ask_save, ask_dir

LABEL_W = theme.LABEL_W


class SettingsBinder:
    """Creates widgets for settings keys and keeps every widget of a key in sync."""

    def __init__(self, get_settings: Callable[[], Settings],
                 get_baseline: Callable[[], Settings],
                 on_change: Callable[[str], None]):
        self.get_settings = get_settings
        self.get_baseline = get_baseline
        self.on_change = on_change
        self.widgets: dict[str, list[int]] = {}
        self.reset_btns: dict[str, list[int]] = {}
        # rows / section headers shown only while their show_if holds
        self.conditional: list[tuple[int, tuple]] = []

    # -- building ------------------------------------------------------------------
    def build_fields(self, parent: int | str, keys: list[str]) -> None:
        with dpg.table(parent=parent, header_row=False, borders_innerV=False,
                       policy=dpg.mvTable_SizingStretchProp, pad_outerX=False):
            dpg.add_table_column(width_fixed=True, init_width_or_weight=LABEL_W)
            dpg.add_table_column(width_stretch=True)
            dpg.add_table_column(width_fixed=True, init_width_or_weight=22)
            for key in keys:
                f = FIELDS[key]
                with dpg.table_row() as row:
                    lbl = dpg.add_text(f.label + (f" ({f.unit})" if f.unit else ""))
                    if f.tooltip:
                        with dpg.tooltip(lbl):
                            dpg.add_text(f.tooltip, wrap=320)
                    self._widget(f)
                    btn = dpg.add_button(label=theme.RESET_GLYPH, width=22,
                                         callback=lambda s, a, u: self.reset(u), user_data=key)
                    with dpg.tooltip(btn):
                        dpg.add_text("Reset to default")
                    if theme.RESET_THEME is not None:
                        dpg.bind_item_theme(btn, theme.RESET_THEME)
                    self.reset_btns.setdefault(key, []).append(btn)
                if f.show_if:
                    self.conditional.append((row, f.show_if))
        self.refresh(keys)

    def _widget(self, f: Field) -> None:
        cb = lambda s, a, u: self._changed(u, a)
        val = self.get_settings()[f.key]
        if f.type is bool:
            w = dpg.add_checkbox(default_value=val, callback=cb, user_data=f.key)
        elif f.choices:
            w = dpg.add_combo(list(f.choices), default_value=val, callback=cb,
                              user_data=f.key, width=-1)
        elif f.type is float:
            decimals = max(0, len(repr(f.step).split(".")[1]) if f.step and f.step < 1 else 1)
            w = dpg.add_input_float(default_value=val, step=f.step or 0, step_fast=0,
                                    format=f"%.{min(decimals, 4)}f", width=-1,
                                    min_value=f.min or 0.0, max_value=f.max or 0.0,
                                    min_clamped=f.min is not None, max_clamped=f.max is not None,
                                    callback=cb, user_data=f.key, on_enter=False)
        elif f.type is int:
            w = dpg.add_input_int(default_value=val, step=int(f.step or 1), width=-1,
                                  min_value=int(f.min or 0), max_value=int(f.max or 0),
                                  min_clamped=f.min is not None, max_clamped=f.max is not None,
                                  callback=cb, user_data=f.key)
        elif f.kind:
            with dpg.group(horizontal=True):
                w = dpg.add_input_text(default_value=val, width=-34, callback=cb, user_data=f.key)
                dpg.add_button(label="...", width=28, user_data=(f, w),
                               callback=lambda s, a, u: self._browse(*u))
        else:
            w = dpg.add_input_text(default_value=val, width=-1, callback=cb, user_data=f.key)
        self.widgets.setdefault(f.key, []).append(w)

    def _browse(self, f: Field, widget: int) -> None:
        if f.kind == "dir":
            p = ask_dir()
        elif f.kind == "path_save":
            p = ask_save([("Mesh", "*.stl")])
        else:
            p = ask_open([("All files", "*.*")])
        if p:
            dpg.set_value(widget, p)
            self._changed(f.key, p)

    # -- sync ----------------------------------------------------------------------------
    def _changed(self, key: str, value) -> None:
        s = self.get_settings()
        try:
            s[key] = value
        except ValueError:
            pass
        self.refresh([key])
        self.on_change(key)

    def set(self, key: str, value) -> None:
        """Change a setting from code, exactly as if its widget had been edited."""
        self._changed(key, value)

    def reset(self, key: str) -> None:
        self.get_settings()[key] = self.get_baseline()[key]
        self.refresh([key])
        self.on_change(key)

    def reset_all(self) -> None:
        base = self.get_baseline()
        s = self.get_settings()
        for key in FIELDS:
            if FIELDS[key].section != "mesh":
                s[key] = base[key]
        self.refresh()
        self.on_change("*")

    def refresh(self, keys: list[str] | None = None) -> None:
        s, base = self.get_settings(), self.get_baseline()
        for key in keys or list(self.widgets):
            for w in self.widgets.get(key, []):
                if dpg.does_item_exist(w) and dpg.get_value(w) != s[key]:
                    dpg.set_value(w, s[key])
            modified = s[key] != base[key]
            for b in self.reset_btns.get(key, []):
                if dpg.does_item_exist(b):
                    dpg.configure_item(b, enabled=modified, label=theme.RESET_GLYPH if modified else " ")

        self._update_visibility()

    def add_conditional(self, item: int, show_if: tuple) -> None:
        if show_if:
            self.conditional.append((item, show_if))
            self._update_visibility()

    def _update_visibility(self) -> None:
        """Hide settings that do nothing in the current setup (see Field.show_if)."""
        s = self.get_settings()
        for item, cond in self.conditional:
            if dpg.does_item_exist(item):
                dpg.configure_item(item, show=all(s[k] == v for k, v in cond))


def build_settings_tab(parent: int | str, binder: SettingsBinder,
                       exclude_sections: tuple[str, ...] = ()) -> None:
    with dpg.group(parent=parent):
        for sec in SECTIONS:
            if sec.hidden or sec.name in exclude_sections:
                continue
            with theme.section(sec.label, default_open=sec.name in ("voxel", "tiling")) as (hdr, body):
                binder.build_fields(body, [f.key for f in sec.fields])
            binder.add_conditional(hdr, sec.show_if)
