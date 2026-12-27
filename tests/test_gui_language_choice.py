"""The language chosen in the main window must survive a visit to the SRT field."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import srtspeak

# The main window is created inside main(), so run it in its own process.
_SCRIPT = """
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as gui

def check(*_args):
    app = QApplication.instance()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))
    for edit, combo, changed in (
        (window.srt_edit, window.lang_combo, window._on_srt_path_changed),
        (window.tr_srt_edit, window.tr_source_combo, window._on_tr_srt_changed),
    ):
        edit.setText("talk_ja.srt")
        window._select_language_code(combo, "en")
        edit.editingFinished.emit()  # the field only lost the focus
        kept = combo.currentData()
        edit.setModified(True)  # as after typing
        edit.editingFinished.emit()
        print(kept, combo.currentData())
    return 0

QApplication.exec = staticmethod(check)
gui.main()
"""


def test_language_is_guessed_only_for_a_new_path(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "XAI_API_KEY": "k",
        "PYTHONPATH": os.pathsep.join(
            [str(Path(srtspeak.__file__).parents[1]), os.environ.get("PYTHONPATH", "")]
        ),
    }
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["en", "ja", "en", "ja"]
