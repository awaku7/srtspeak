"""Every setting explains itself when the mouse rests on it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_PYTHONPATH = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)

_SCRIPT = """
import json, os, sys
from pathlib import Path
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit,
    QMainWindow, QPlainTextEdit,
)
import srtspeak.gui.app as app_module
from srtspeak.core.srt_parser import Cue
from srtspeak.gui.fish_dialog import FishVoicesDialog
from srtspeak.gui.srt_editor import SrtEditorDialog

KINDS = (QAbstractSpinBox, QCheckBox, QComboBox, QLineEdit, QPlainTextEdit)

def silent(window):
    found = []
    for form in window.findChildren(QFormLayout):
        for row in range(form.rowCount()):
            field = form.itemAt(row, QFormLayout.ItemRole.FieldRole).widget()
            parts = [x for kind in KINDS for x in [field, *field.findChildren(kind)]
                     if isinstance(x, kind) and x.objectName() != "qt_spinbox_lineedit"]
            # Qt asks the parent when a widget has no tooltip.
            parts = [x for x in parts if not (x is not field and field.toolTip())]
            label = form.labelForField(field)
            if isinstance(label, QLabel) and label.text():
                parts.append(label)
            found += [f"{type(x).__name__} in row {row}" for x in parts if not x.toolTip()]
    return found

def run():
    w = next(x for x in QApplication.instance().topLevelWidgets() if isinstance(x, QMainWindow))
    editor = SrtEditorDialog(Path("a.srt"), [Cue(1, 0, 1000, "a")], {}, w)
    fish = FishVoicesDialog([], "s3-pro", None, path=Path("voices.json"))
    tips = {x.toolTip() for x in w.findChildren(QLabel) if x.toolTip()}
    print(json.dumps({
        "main": silent(w), "editor": silent(editor), "fish": silent(fish),
        "plain": [t for t in tips if not t.startswith("<p>")],
    }))
    sys.stdout.flush()
    os._exit(0)

QApplication.exec = staticmethod(run)
app_module.main()
"""


def test_every_setting_has_an_explanation(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=tmp_path,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": _PYTHONPATH},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout, result.stderr
    assert json.loads(result.stdout.splitlines()[-1]) == {
        "main": [],
        "editor": [],
        "fish": [],
        "plain": [],
    }


def test_text_is_shown_as_text() -> None:
    pytest.importorskip("PySide6.QtWidgets")
    from srtspeak.gui.tooltips import tip_html

    assert tip_html("<a>\nb") == "<p>&lt;a&gt;<br>b</p>"
