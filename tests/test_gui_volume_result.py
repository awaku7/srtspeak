"""Results of the Volume tab, the window size and the language after "Save as"."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

import pytest

_PYTHONPATH = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)

_HEAD = """
import json, os, sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as app_module

def finish(window):
    app = QApplication.instance()
    end = time.monotonic() + 30
    while (window._job_running() or not window._result_boxes) and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    box = window._result_boxes.pop()
    return [box.icon().name, box.windowTitle(), box.text()]

def run():
    w = next(x for x in QApplication.instance().topLevelWidgets() if isinstance(x, QMainWindow))
    out = {}
    check(w, out)
    print(json.dumps(out))
    sys.stdout.flush()
    os._exit(0)

QApplication.exec = staticmethod(run)
"""


def _run(folder: Path, check: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-c", f"{_HEAD}\n{check}\napp_module.main()"],
        cwd=folder,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "SRTSPEAK_LOCALE": "en",
            "PYTHONPATH": _PYTHONPATH,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


def test_volume_results(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    for name in ("a.wav", "b.wav", "gone.wav"):
        with wave.open(str(tmp_path / name), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(48_000)
            out.writeframes(b"\x00\x08\x00\xf8" * 24_000)
    out = _run(
        tmp_path,
        """
def check(w, out):
    w._append_volume_paths(["a.wav", "gone.wav"])
    os.remove("gone.wav")
    w._start_volume_action("normalize")
    out["partial"] = finish(w)
    w.volume_files.clear()
    w._append_volume_paths(["a.wav", "b.wav"])
    import srtspeak.core.pipeline as pipeline
    original = pipeline._normalize_loudness
    def cancelling(*args, **options):
        w._token.cancel()
        return original(*args, **options)
    pipeline._normalize_loudness = cancelling
    w._start_volume_action("normalize")
    out["cancelled"] = finish(w)
""",
    )
    icon, _title, text = out["partial"]
    assert icon == "Warning"
    assert "Files: 2  OK: 1  Errors: 1" in text
    assert "gone.wav: File not found." in text
    assert "a_lufs_-14.wav</a>" in text and "Open folder" in text
    icon, title, text = out["cancelled"]
    assert (icon, title) == ("Warning", "Cancelled")
    assert "a_lufs_-14_2.wav</a>" in text and "b_lufs" not in text


def test_window_fits_the_screen_and_save_as_sets_the_language(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    (tmp_path / "talk_ja.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8"
    )
    out = _run(
        tmp_path,
        """
def check(w, out):
    from PySide6.QtWidgets import QDialog
    area = w.screen().availableGeometry()
    out["height"] = [w.height(), min(760, area.height() - 40)]
    w._select_language_code(w.lang_combo, "ja")
    w.srt_edit.setText("talk_ja.srt")
    def save_as(dialog):
        dialog.saved_path = Path("talk_en.srt")
    QDialog.exec = save_as
    w._edit_srt()
    out["language"] = w._current_code(w.lang_combo)
""",
    )
    assert out["height"][0] == out["height"][1]
    assert out["language"] == "en"
