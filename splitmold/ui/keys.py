"""Keyboard state that survives native dialogs.

A key pressed in the app and released while a native file dialog has focus never
sends its key-up event to the app window, so Dear PyGui keeps the key "down" and keeps
firing key-repeat press events. Ctrl+O then reopened the dialog over and over, and a
stuck O toggled orthographic every frame while the cursor was over the viewer.

- `unstick()` runs every frame. On Windows it asks the OS which keys are really down
  and posts the missing WM_KEYUP to the app window for any key DPG wrongly thinks is
  held. That fixes DPG's own state, for every reader.
- `is_down()` is a key test that, on Windows, also requires the OS to agree.
Elsewhere both fall back to plain DPG state. (On Linux, GLFW releases keys when the
window loses focus.)
"""
from __future__ import annotations

import sys

import dearpygui.dearpygui as dpg

_WIN = sys.platform == "win32"
_VK: dict[int, int] = {}          # DPG key -> Windows virtual-key code
_hwnd = [0]


def _vk_map() -> dict[int, int]:
    if not _VK:
        for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            k = getattr(dpg, f"mvKey_{c}", None)
            if k is not None:
                _VK[k] = ord(c)
        for name, vk in (("mvKey_Escape", 0x1B), ("mvKey_Return", 0x0D), ("mvKey_Enter", 0x0D),
                         ("mvKey_Spacebar", 0x20), ("mvKey_Space", 0x20), ("mvKey_Tab", 0x09),
                         ("mvKey_Delete", 0x2E), ("mvKey_Back", 0x08),
                         ("mvKey_ModCtrl", 0x11), ("mvKey_ModShift", 0x10),
                         ("mvKey_ModAlt", 0x12)):
            k = getattr(dpg, name, None)
            if k is not None:
                _VK.setdefault(k, vk)
    return _VK


def _os_down(vk: int) -> bool:
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


def is_down(key: int) -> bool:
    """DPG says the key is down and, where the OS can be asked, it really is."""
    if not dpg.is_key_down(key):
        return False
    if _WIN:
        vk = _vk_map().get(key)
        if vk is not None:
            return _os_down(vk)
    return True


def mods() -> dict[str, bool]:
    return {"ctrl": is_down(dpg.mvKey_ModCtrl), "shift": is_down(dpg.mvKey_ModShift),
            "alt": is_down(dpg.mvKey_ModAlt)}


def _window() -> int:
    import ctypes
    import os
    u32 = ctypes.windll.user32
    h = _hwnd[0]
    if h and u32.IsWindow(h):
        return h
    h = u32.FindWindowW(None, dpg.get_viewport_title())
    pid = ctypes.c_ulong()
    if h:
        u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value != os.getpid():          # same title, another process
            h = 0
    _hwnd[0] = h
    return h


def unstick() -> list[int]:
    """Release keys DPG thinks are down but the OS says are up (Windows). Returns the
    DPG keys released."""
    if not _WIN:
        return []
    released = []
    for key, vk in _vk_map().items():
        if vk in (0x10, 0x11, 0x12):          # modifiers: DPG re-reads them each frame
            continue
        try:
            stuck = dpg.is_key_down(key) and not _os_down(vk)
        except Exception:
            continue
        if stuck:
            h = _window()
            if not h:
                return released
            import ctypes
            u32 = ctypes.windll.user32
            scan = u32.MapVirtualKeyW(vk, 0)
            lparam = 1 | (scan << 16) | (1 << 30) | (1 << 31)   # key-up transition
            u32.PostMessageW(h, 0x0101, vk, lparam)             # WM_KEYUP
            released.append(key)
    return released
