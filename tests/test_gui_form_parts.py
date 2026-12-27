"""The main window: rarely used settings, scrolling and the API key line."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_PYTHONPATH = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)

_SCRIPT = """
import json, os, sys
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as app_module

def wheel(widget):
    at = QPointF(widget.rect().center())
    event = QWheelEvent(
        at, QPointF(widget.mapToGlobal(at.toPoint())), QPoint(0, 0), QPoint(0, -120),
        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event.isAccepted()

def run():
    app = QApplication.instance()
    w = next(x for x in app.topLevelWidgets() if isinstance(x, QMainWindow))
    out = {}
    details = w.build_details
    out["open"] = [details.is_open(), w.tr_details.is_open()]
    out["changed"] = details.changed_names()
    out["shown"] = w.limit_spin.isVisible()
    out["key"] = [w.key_entry.isVisible(), w.change_key_btn.isVisible()]
    w.change_key_btn.click()
    out["key changed"] = [w.key_entry.isVisible(), w.save_key_btn.isVisible()]
    w.resize(w.minimumSizeHint().width(), 420)
    details.set_open(True)
    app.processEvents()
    app.processEvents()
    page = w._build_tab
    out["fits"] = page.body.width() <= page.viewport().width()
    out["scrolls"] = page.verticalScrollBar().maximum() > 0
    page.verticalScrollBar().setValue(0)
    before = w.voice_combo.currentIndex(), w.tts_speed_spin.value()
    # Ignored events go on to the scroll area.
    out["wheel used"] = wheel(w.voice_combo) or wheel(w.tts_speed_spin)
    out["wheel kept"] = before == (w.voice_combo.currentIndex(), w.tts_speed_spin.value())
    w.limit_spin.setValue(3)
    w.base_wav_edit.setText("a.wav")
    w.strip_emoticons_cb.setChecked(False)
    details.set_open(False)
    out["heading"] = details._changed.text()
    details.set_open(True)
    w._save_current_settings()
    print(json.dumps(out))
    sys.stdout.flush()
    os._exit(0)

QApplication.exec = staticmethod(run)
app_module.main()
"""


def _run(folder: Path, **env: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=folder,
        env={
            **{k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")},
            "QT_QPA_PLATFORM": "offscreen",
            "SRTSPEAK_LOCALE": "en",
            "PYTHONPATH": _PYTHONPATH,
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


def test_window_hides_rarely_used_settings(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    first = _run(tmp_path, XAI_API_KEY="x")
    assert first["open"] == [False, False]
    assert first["changed"] == []
    assert not first["shown"]
    assert first["key"] == [False, True]
    assert first["key changed"] == [True, True]
    assert first["fits"] and first["scrolls"]
    assert first["wheel kept"] and not first["wheel used"]
    assert first["heading"] == "Changed: Base WAV, Max cues, Kaomoji"
    # Remembered, and settings from the file count as changed.
    again = _run(tmp_path, XAI_API_KEY="x")
    assert again["open"] == [True, False]
    assert again["changed"] == ["Base WAV", "Max cues", "Kaomoji"]
