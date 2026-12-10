"""Native file dialogs via tkinter (stdlib on Windows; python3-tk on Linux).

If tkinter is unavailable the functions return None and log a hint once.
"""
from __future__ import annotations

_warned = [False]
_busy = [False]
# Bumped whenever a dialog closes. Clicks made while a dialog was open (e.g. the second
# click of a double-click) reach the app window afterwards; the app discards callbacks
# for a few frames after this changes so they can't reopen the dialog.
generation = [0]


def _modal(fn):
    def wrapper(*a, **k):
        if _busy[0]:
            return None
        _busy[0] = True
        try:
            return fn(*a, **k)
        finally:
            _busy[0] = False
            generation[0] += 1
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper

MESH_TYPES = [("Meshes", "*.stl *.obj *.3mf *.ply"), ("All files", "*.*")]
PROJECT_TYPES = [("SplitMold project", "*.splitmold *.dmsproj"), ("All files", "*.*")]
PROJECT_SAVE_TYPES = [("SplitMold project", "*.splitmold")]


def _tk():
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        if not _warned[0]:
            _warned[0] = True
            print("File dialogs need tkinter (Linux: install python3-tk). "
                  "You can still type paths into the path fields.")
        return None, None
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    return root, filedialog


@_modal
def ask_open(types=None, title: str = "Open") -> str | None:
    root, fd = _tk()
    if root is None:
        return None
    try:
        p = fd.askopenfilename(parent=root, title=title, filetypes=types or MESH_TYPES)
    finally:
        root.destroy()
    return p or None


@_modal
def ask_save(types=None, title: str = "Save as", default_ext: str = ".stl",
             initial: str = "") -> str | None:
    root, fd = _tk()
    if root is None:
        return None
    try:
        p = fd.asksaveasfilename(parent=root, title=title, filetypes=types or MESH_TYPES,
                                 defaultextension=default_ext, initialfile=initial)
    finally:
        root.destroy()
    return p or None


@_modal
def ask_dir(title: str = "Choose folder") -> str | None:
    root, fd = _tk()
    if root is None:
        return None
    try:
        p = fd.askdirectory(parent=root, title=title)
    finally:
        root.destroy()
    return p or None
