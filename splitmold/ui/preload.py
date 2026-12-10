"""Import the heavy libraries (trimesh, scipy, skimage, ...) on a background thread.

They take seconds to import, much longer when the venv is on a network drive. The UI
imports them lazily, so the window can show at once. This thread warms them up
meanwhile. Code that needs one simply imports it: Python's import lock makes it wait
until the background import finishes.
"""
from __future__ import annotations

import threading
import time

MODULES = [
    "trimesh",
    "scipy.ndimage",
    "scipy.sparse.csgraph",
    "splitmold.core.recess",
    "splitmold.core.features",
    "splitmold.core.pipeline",
]

_done = threading.Event()
_seconds = [0.0]
_error: list[str] = []


def _run() -> None:
    import importlib
    t = time.perf_counter()
    for name in MODULES:
        try:
            importlib.import_module(name)
        except Exception as e:           # reported; the real import later raises properly
            _error.append(f"{name}: {e}")
    _seconds[0] = time.perf_counter() - t
    _done.set()


def start() -> None:
    threading.Thread(target=_run, name="preload", daemon=True).start()


def ready() -> bool:
    return _done.is_set()


def seconds() -> float:
    return _seconds[0]


def errors() -> list[str]:
    return list(_error)
