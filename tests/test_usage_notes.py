"""Notes on publishing the audio."""

from __future__ import annotations

import os

import pytest


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    widgets = pytest.importorskip("PySide6.QtWidgets")
    monkeypatch.setitem(os.environ, "QT_QPA_PLATFORM", "offscreen")
    return widgets.QApplication.instance() or widgets.QApplication([])


def test_dialog_has_every_note_and_link(app) -> None:  # type: ignore[no-untyped-def]
    from srtspeak.gui.usage_notes import LINKS, UsageNotesDialog, usage_notes

    dialog = UsageNotesDialog()
    text = dialog.label.text()
    assert dialog.label.openExternalLinks()
    assert all(url in text for _name, url in LINKS)
    assert all(f"<b>{heading}</b>" in text for heading, _text in usage_notes())


def test_note_follows_the_fish_model(app, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from srtspeak.gui.fish_dialog import MODEL_NOTES, FishVoicesDialog
    from srtspeak.i18n import _

    dialog = FishVoicesDialog([], "s3-pro-free", None, path=tmp_path / "voices.json")
    assert dialog.model_note.text() == _(MODEL_NOTES["s3-pro-free"])
    dialog.model_combo.setCurrentIndex(dialog.model_combo.findData("s3-pro"))
    assert dialog.model_note.text() == _(MODEL_NOTES["s3-pro"])
