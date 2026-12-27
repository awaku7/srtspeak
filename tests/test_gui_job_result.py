"""Every job ends with a result window, and only the main thread uses widgets."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import srtspeak

# The main window is created inside main(), so run it in its own process.
_SCRIPT = """
import threading
import time
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as gui

def check(*_args):
    app = QApplication.instance()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))

    def boxes(wait):
        end = time.monotonic() + wait
        while time.monotonic() < end and (window._job_running() or not window._result_boxes):
            app.processEvents()
        found = [box.windowTitle() for box in window._result_boxes]
        for box in list(window._result_boxes):
            box.close()
        window._result_boxes.clear()
        return found

    # Progress and results must be shown by the thread that owns the window.
    threads = set()
    def watch(name):
        original = getattr(window, name)
        def wrapped(*args):
            threads.add(threading.current_thread() is threading.main_thread())
            return original(*args)
        setattr(window, name, wrapped)
    watch("_flush_progress")
    watch("_on_job_finished")

    # Real jobs of the estimate, which need no API.
    window.srt_edit.setText("a_en.srt")
    window._select_language_code(window.lang_combo, "en")
    window.dry_run_cb.setChecked(True)
    for _ in range(10):
        window._start_build()
        print(boxes(20))
    print(threads, window.bar.value(), window.start_btn.isEnabled())
    window.srt_edit.setText("broken_en.srt")
    window._start_build()
    print(boxes(20))
    return 0

QApplication.exec = staticmethod(check)
gui.main(locale="en")
"""


def test_every_job_shows_its_result(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    (tmp_path / "a_en.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8"
    )
    (tmp_path / "broken_en.srt").write_text("nothing", encoding="utf-8")
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "PYTHONPATH": os.pathsep.join(
            [str(Path(srtspeak.__file__).parents[1]), os.environ.get("PYTHONPATH", "")]
        ),
    }
    done = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        *["['Dry-run result']"] * 10,
        "{True} 1000 True",
        "['Error']",
    ]
