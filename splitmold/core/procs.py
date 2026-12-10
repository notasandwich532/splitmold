"""Cross-platform child-process helpers with log streaming and cancellation."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

FROZEN = bool(getattr(sys, "frozen", False))      # running as the packaged app
# folder containing splitmold/ (packaged: the app's folder)
PKG_ROOT = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parents[2]
# The packaged app's console executable runs the workers (`-m module`, see __main__.py).
WORKER_EXE = PKG_ROOT / ("splitmold-cli.exe" if sys.platform == "win32" else "splitmold-cli")


def _key_label(key) -> str:
    """("top", 12) -> "top 12"; anything else as str()."""
    if isinstance(key, tuple):
        return " ".join(str(k) for k in key if k != "")
    return str(key)


class Cancelled(Exception):
    pass


@dataclass
class ProcResult:
    key: object
    returncode: int
    tail: str          # last lines of output, for error reports


def child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PKG_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def module_cmd(module: str, *args: object, python: str | None = None) -> list[str]:
    """Command line for `python -m module args...`.

    An option's value is joined to it as `--opt=value`. Otherwise argparse reads a
    value that starts with '-' (e.g. a z offset of -0.0 or -14.3) as another option.
    """
    out: list[str] = []
    for a in args:
        s = str(a)
        if out and out[-1].startswith("--") and "=" not in out[-1] and not s.startswith("--"):
            out[-1] = f"{out[-1]}={s}"
        else:
            out.append(s)
    if python is None:
        python = str(WORKER_EXE) if FROZEN else sys.executable
    return [python, "-m", module, *out]


class ProcRunner:
    """Runs commands, streams their output to `log`, kills them all on cancel."""

    def __init__(self, log: Callable[[str], None], cancel: threading.Event | None = None):
        self.log = log
        self.cancel = cancel or threading.Event()
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def run(self, cmd: Sequence[str], key: object = None, prefix: str = "",
            echo: bool = True) -> ProcResult:
        if self.cancel.is_set():
            raise Cancelled()
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             env=child_env(), cwd=str(PKG_ROOT), text=True,
                             encoding="utf-8", errors="replace", creationflags=flags)
        with self._lock:
            self._procs.add(p)
        tail: list[str] = []
        try:
            assert p.stdout is not None
            for line in p.stdout:
                line = line.rstrip()
                tail.append(line)
                del tail[:-40]
                if line and (echo or line.lstrip().startswith(("WARNING", "PROGRESS"))):
                    self.log(prefix + line)
            p.wait()
        finally:
            with self._lock:
                self._procs.discard(p)
        if self.cancel.is_set():
            raise Cancelled()
        return ProcResult(key, p.returncode, "\n".join(tail))

    def run_many(self, jobs: Sequence[tuple[object, Sequence[str]]], max_workers: int,
                 on_done: Callable[[ProcResult, int, int], None] | None = None,
                 echo: bool = False) -> list[ProcResult]:
        results: list[ProcResult] = []
        with ThreadPoolExecutor(max_workers=max(1, max_workers)) as ex:
            futs = [ex.submit(self.run, cmd, key, f"[{_key_label(key)}] ", echo)
                    for key, cmd in jobs]
            try:
                for i, f in enumerate(as_completed(futs), 1):
                    r = f.result()
                    results.append(r)
                    if on_done:
                        on_done(r, i, len(jobs))
            except Cancelled:
                self.kill_all()
                for f in futs:
                    f.cancel()
                raise
        return results

    def kill_all(self) -> None:
        self.cancel.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            try:
                p.kill()
            except OSError:
                pass
