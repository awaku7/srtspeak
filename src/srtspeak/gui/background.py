"""Run one slow call at a time without touching widgets from its thread."""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QTimer


class BackgroundCall(QObject):
    """Hands the result to a callback in the GUI thread.

    The worker only fills a queue that a timer reads: Qt signals across threads
    can run slots in the wrong thread.
    """

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._results: queue.SimpleQueue[tuple[int, Any]] = queue.SimpleQueue()
        self._run = 0
        self._done: Callable[[Any], None] | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._poll)

    def start(self, call: Callable[[], Any], done: Callable[[Any], None]) -> None:
        """Call *done* with the result or the exception; forget an earlier call."""
        self._run += 1
        self._done = done
        run, results = self._run, self._results

        def work() -> None:
            try:
                results.put((run, call()))
            except Exception as exc:  # noqa: BLE001 - shown to the user
                results.put((run, exc))

        self._timer.start()
        # Daemon: a pending request must not keep the app from exiting.
        threading.Thread(target=work, name="background-call", daemon=True).start()

    def cancel(self) -> None:
        self._run += 1
        self._timer.stop()

    def _poll(self) -> None:
        while not self._results.empty():
            run, result = self._results.get()
            if run != self._run or self._done is None:
                continue  # cancelled or replaced
            self._timer.stop()
            self._done(result)
            return
