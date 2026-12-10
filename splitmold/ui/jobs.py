"""Run the pipeline on a background thread; the UI drains messages each frame."""
from __future__ import annotations

import queue
import threading
import traceback
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.procs import Cancelled

if TYPE_CHECKING:
    from ..core.pipeline import Job


class JobThread:
    def __init__(self, job: "Job"):
        from ..core.pipeline import Pipeline       # heavy (trimesh): imported on first run
        self.messages: queue.Queue[tuple[str, object]] = queue.Queue()
        self.pipeline = Pipeline(job, log=lambda m: self.messages.put(("log", m)),
                                 progress=lambda s, f: self.messages.put(("progress", (s, f))))
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.outputs: list[Path] = []
        self.state = "idle"        # running | done | failed | cancelled

    def start(self) -> None:
        self.state = "running"
        self.thread.start()

    def cancel(self) -> None:
        if self.state == "running":
            self.pipeline.cancel()

    def _run(self) -> None:
        from ..core.pipeline import PipelineError
        try:
            self.outputs = self.pipeline.run()
            self.state = "done"
        except Cancelled:
            self.state = "cancelled"
            self.messages.put(("log", "Cancelled."))
        except PipelineError as e:
            self.state = "failed"
            self.messages.put(("log", f"ERROR: {e}"))
        except Exception:
            self.state = "failed"
            self.messages.put(("log", "ERROR:\n" + traceback.format_exc()))
        self.messages.put(("finished", self.state))

    def drain(self, limit: int = 500):
        for _ in range(limit):
            try:
                yield self.messages.get_nowait()
            except queue.Empty:
                return
