from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from srtspeak.core.speech_profiles import CueSpeechProfile
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt
from srtspeak.i18n import get_locale, set_locale


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    return widgets.QApplication.instance() or widgets.QApplication([])


@pytest.fixture(autouse=True)
def english_locale() -> Iterator[None]:
    previous = get_locale()
    set_locale("en")
    yield
    set_locale(previous)


class Boxes:
    """Record message boxes and answer questions without showing them."""

    def __init__(self) -> None:
        self.answer: Any = None
        self.questions: list[str] = []
        self.warnings: list[str] = []


@pytest.fixture
def boxes(qapp, monkeypatch: pytest.MonkeyPatch) -> Boxes:
    from PySide6.QtWidgets import QMessageBox

    record = Boxes()
    record.answer = QMessageBox.StandardButton.Yes

    def question(_parent, _title, text, *_args):  # type: ignore[no-untyped-def]
        record.questions.append(text)
        return record.answer

    def warn(_parent, _title, text, *_args):  # type: ignore[no-untyped-def]
        record.warnings.append(text)

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning", warn)
    monkeypatch.setattr(QMessageBox, "critical", warn)
    return record


def _cues(count: int) -> list[Cue]:
    """Cues at 0-1s, 2-3s, 4-5s, ... with one free second after each."""
    return [
        Cue(i, (i - 1) * 2000, (i - 1) * 2000 + 1000, f"cue{i}")
        for i in range(1, count + 1)
    ]


def _editor(path: Path, cues: list[Cue], profiles=None, **kwargs):  # type: ignore[no-untyped-def]
    from srtspeak.gui.srt_editor import SrtEditorDialog

    if not path.exists():
        path.write_text(format_srt(cues), encoding="utf-8")
    return SrtEditorDialog(path, cues, profiles or {}, **kwargs)


def _texts(dialog) -> list[str]:  # type: ignore[no-untyped-def]
    return [str(row["text"]) for row in dialog._rows]


def test_editor_collects_caption_and_separate_grok_directions(
    qapp, tmp_path: Path
) -> None:
    from srtspeak.gui.srt_editor import SrtEditorDialog

    dialog = SrtEditorDialog(
        tmp_path / "source.srt",
        [Cue(index=1, start_ms=0, end_ms=1500, text="Hello")],
        {},
    )
    dialog.tts_text_edit.setPlainText("Hello [pause]")
    dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("whisper"))
    dialog.speed_override.setChecked(True)
    dialog.speed_spin.setValue(0.85)

    cues, profiles = dialog._collect()

    assert cues == [Cue(index=1, start_ms=0, end_ms=1500, text="Hello")]
    assert profiles == {
        1: CueSpeechProfile(tts_text="Hello [pause]", style="whisper", speed=0.85)
    }
    dialog.close()


def test_editor_applies_style_to_multiple_selected_cues(qapp, tmp_path: Path) -> None:
    from srtspeak.gui.srt_editor import SrtEditorDialog

    dialog = SrtEditorDialog(
        tmp_path / "source.srt",
        [
            Cue(index=1, start_ms=0, end_ms=1000, text="First"),
            Cue(index=2, start_ms=1000, end_ms=2000, text="Second"),
            Cue(index=3, start_ms=2000, end_ms=3000, text="Third"),
        ],
        {},
    )
    dialog.cue_list.item(1).setSelected(True)
    dialog.cue_list.item(2).setSelected(True)
    dialog.bulk_style_combo.setCurrentIndex(
        dialog.bulk_style_combo.findData("whisper")
    )

    dialog._apply_bulk()
    _cues, profiles = dialog._collect()

    assert {index: profile.style for index, profile in profiles.items()} == {
        1: "whisper",
        2: "whisper",
        3: "whisper",
    }
    dialog.close()


def test_editor_overwrite_saves_srt_and_sidecar(
    qapp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from srtspeak.core.speech_profiles import load_speech_profiles
    from srtspeak.gui.srt_editor import SrtEditorDialog

    source = tmp_path / "source.srt"
    source.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nOriginal\n", encoding="utf-8"
    )
    dialog = SrtEditorDialog(
        source,
        parse_srt(source.read_text(encoding="utf-8")),
        {},
    )
    dialog.caption_edit.setPlainText("Updated caption")
    dialog.style_combo.setCurrentIndex(dialog.style_combo.findData("soft"))
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )

    dialog._overwrite()

    saved_cues = parse_srt(source.read_text(encoding="utf-8"))
    assert saved_cues[0].text == "Updated caption"
    assert load_speech_profiles(source)[1].style == "soft"
    assert dialog.saved_path == source
    dialog.close()


def test_close_asks_only_when_there_are_unsaved_changes(boxes, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QMessageBox

    path = tmp_path / "a.srt"
    # 0.875 is shown rounded; viewing it must not count as a change.
    dialog = _editor(path, _cues(2), {1: CueSpeechProfile(speed=0.875)})
    dialog.show()
    dialog.cue_list.setCurrentRow(1)
    dialog.close()
    assert not dialog.isVisible()
    assert boxes.questions == []

    dialog = _editor(path, _cues(2))
    dialog.show()
    dialog.caption_edit.setPlainText("changed")
    boxes.answer = QMessageBox.StandardButton.Cancel
    dialog.close()
    assert dialog.isVisible()
    assert len(boxes.questions) == 1

    boxes.answer = QMessageBox.StandardButton.Discard
    dialog.close()
    assert not dialog.isVisible()
    assert parse_srt(path.read_text(encoding="utf-8"))[0].text == "cue1"


def test_delete_removes_every_selected_cue(boxes, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QMessageBox

    dialog = _editor(tmp_path / "a.srt", _cues(5))
    dialog.cue_list.setCurrentRow(3)
    for row in (1, 2):
        dialog.cue_list.item(row).setSelected(True)

    boxes.answer = QMessageBox.StandardButton.No
    dialog._delete_cues()
    assert len(_texts(dialog)) == 5

    boxes.answer = QMessageBox.StandardButton.Yes
    dialog._delete_cues()
    assert _texts(dialog) == ["cue1", "cue5"]
    assert dialog.caption_edit.toPlainText() == "cue5"


def test_delete_ignores_current_cue_when_it_is_not_selected(
    boxes, tmp_path: Path
) -> None:
    dialog = _editor(tmp_path / "a.srt", _cues(4))
    dialog.cue_list.setCurrentRow(3)
    dialog.cue_list.item(3).setSelected(False)
    dialog._delete_cues()
    assert len(_texts(dialog)) == 4

    dialog.cue_list.item(1).setSelected(True)
    dialog._delete_cues()
    assert _texts(dialog) == ["cue1", "cue3", "cue4"]


def test_deleting_all_cues_clears_the_form(boxes, tmp_path: Path) -> None:
    dialog = _editor(tmp_path / "a.srt", _cues(1))
    dialog._delete_cues()
    assert dialog.caption_edit.toPlainText() == ""
    assert not dialog.caption_edit.isEnabled()
    dialog._add_cue()
    assert dialog.start_edit.text() == "00:00:00,000"
    assert dialog.caption_edit.isEnabled()


def test_add_inserts_into_the_gap_after_the_current_cue(boxes, tmp_path: Path) -> None:
    dialog = _editor(tmp_path / "a.srt", _cues(3))
    dialog._add_cue()
    dialog.caption_edit.setPlainText("new")

    cues, _profiles = dialog._collect()

    assert [cue.text for cue in cues] == ["cue1", "new", "cue2", "cue3"]
    assert (cues[1].start_ms, cues[1].end_ms) == (1000, 2000)


def test_enter_in_time_field_does_not_press_a_button(boxes, tmp_path: Path) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    dialog = _editor(tmp_path / "a.srt", _cues(2), {1: CueSpeechProfile(style="soft")})
    dialog.show()
    dialog.start_edit.setFocus()
    QApplication.processEvents()
    for kind in (QKeyEvent.Type.KeyPress, QKeyEvent.Type.KeyRelease):
        QApplication.sendEvent(
            dialog.start_edit,
            QKeyEvent(kind, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
        )
    assert dialog.isVisible()
    assert dialog._collect()[1][1].style == "soft"
    dialog.close()


def test_save_as_appends_suffix_and_confirms_replacement(
    boxes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    other = tmp_path / "movie.srt"
    other.write_text("ORIGINAL", encoding="utf-8")
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_a: (str(tmp_path / "movie.ja"), "")
    )
    target = (tmp_path / "movie.ja.srt").resolve()
    dialog = _editor(tmp_path / "a.srt", _cues(1))

    assert dialog._save_as() is True
    assert dialog.saved_path == target
    assert other.read_text(encoding="utf-8") == "ORIGINAL"
    assert boxes.questions == []

    boxes.answer = QMessageBox.StandardButton.No
    dialog.caption_edit.setPlainText("changed")
    assert dialog._save_as() is False
    assert "already exists" in boxes.questions[0]
    assert parse_srt(target.read_text(encoding="utf-8"))[0].text == "cue1"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("start_edit", "00:00:4,000", "start time is not valid"),
        ("end_edit", "oops", "end time is not valid"),
        ("end_edit", "00:00:04,000", "after the start time"),
        ("start_edit", "00:00:01,000", "before the previous cue starts"),
        ("caption_edit", "", "text is empty"),
        ("caption_edit", "<i></i>", "text is empty"),
        ("caption_edit", "line1\n\nline2", "blank line"),
    ],
)
def test_input_error_names_and_selects_the_cue(
    boxes, tmp_path: Path, field: str, value: str, message: str
) -> None:
    dialog = _editor(tmp_path / "a.srt", _cues(5))
    dialog.cue_list.setCurrentRow(2)
    widget = getattr(dialog, field)
    getattr(widget, "setPlainText", getattr(widget, "setText", None))(value)
    dialog.cue_list.setCurrentRow(0)

    assert dialog._overwrite() is False
    assert boxes.warnings[0].startswith("Cue 3: ")
    assert message in boxes.warnings[0]
    assert dialog.cue_list.currentRow() == 2


def test_overlaps_keep_their_times_and_are_reported(boxes, tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    dialog = _editor(path, [Cue(1, 1000, 3000, "a"), Cue(2, 2500, 4000, "b")])
    assert "(cue 2)" in dialog.status_label.text()

    assert dialog._overwrite() is True
    assert "(cue 2)" in boxes.questions[0]
    saved = parse_srt(path.read_text(encoding="utf-8"), fix_overlap=False)
    assert saved[1].start_ms == 2500

    # The build rejects a fully contained cue, so the editor must not save one.
    dialog = _editor(path, [Cue(1, 1000, 3000, "a"), Cue(2, 2000, 2500, "b")])
    assert dialog._overwrite() is False
    assert boxes.warnings[-1].startswith("Cue 2: it lies entirely")


def test_dialog_stays_open_after_saving(boxes, tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    dialog = _editor(path, _cues(3))
    dialog.show()
    dialog.cue_list.setCurrentRow(1)
    dialog.caption_edit.setPlainText("first save")
    assert dialog._overwrite() is True
    assert dialog.isVisible()
    assert dialog.cue_list.currentRow() == 1

    dialog.caption_edit.setPlainText("second save")
    assert dialog._overwrite() is True
    assert parse_srt(path.read_text(encoding="utf-8"))[1].text == "second save"
    boxes.questions.clear()
    dialog.close()
    assert not dialog.isVisible()
    assert boxes.questions == []


def test_save_announces_encoding_and_renumbering_once(boxes, tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    cues = [Cue(10, 0, 1000, "a"), Cue(20, 1000, 2000, "b")]
    dialog = _editor(path, cues, {20: CueSpeechProfile(style="soft")}, encoding="cp932")
    assert dialog._overwrite() is True
    assert "cp932" in boxes.questions[0]
    assert "renumbered" in boxes.questions[0]
    assert dialog._collect()[1] == {2: CueSpeechProfile(style="soft")}

    assert dialog._overwrite() is True
    assert "cp932" not in boxes.questions[1]
    assert "renumbered" not in boxes.questions[1]


def test_editor_is_translated(qapp, tmp_path: Path) -> None:
    assert _editor(tmp_path / "a.srt", _cues(1)).delete_btn.text() == (
        "Delete selected cues"
    )
    set_locale("ja")
    dialog = _editor(tmp_path / "a.srt", _cues(1))
    assert dialog.delete_btn.text() == "選択字幕を削除"
    assert dialog.style_combo.itemText(0) == "通常"


def test_dropped_formatting_is_announced_once(boxes, tmp_path: Path) -> None:
    dialog = _editor(tmp_path / "a.srt", _cues(1), formatting_dropped=True)
    assert dialog._overwrite() is True
    assert "Formatting tags" in boxes.questions[0]
    assert dialog._overwrite() is True
    assert "Formatting tags" not in boxes.questions[1]


def test_unsaved_profiles_are_offered_for_saving_on_close(
    boxes, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QMessageBox

    from srtspeak.core.speech_profiles import (
        load_speech_profiles,
        save_speech_profiles,
    )

    path = tmp_path / "a.srt"
    profiles = {1: CueSpeechProfile(style="soft")}
    path.write_text("old", encoding="utf-8")
    save_speech_profiles(path, profiles)
    path.write_text(format_srt(_cues(1)), encoding="utf-8")

    dialog = _editor(path, _cues(1), profiles, profiles_unsaved=True)
    dialog.show()
    boxes.answer = QMessageBox.StandardButton.Cancel
    dialog.close()
    assert dialog.isVisible()
    assert "do not match" in boxes.questions[0]

    boxes.answer = QMessageBox.StandardButton.Yes
    assert dialog._overwrite() is True
    assert load_speech_profiles(path) == profiles
    boxes.questions.clear()
    dialog.close()
    assert boxes.questions == []


def _choose(combo, data: str) -> None:  # type: ignore[no-untyped-def]
    index = combo.findData(data)
    assert index >= 0
    combo.setCurrentIndex(index)


def test_bulk_changes_only_chosen_settings_of_scattered_cues(
    boxes, tmp_path: Path
) -> None:
    before = {1: CueSpeechProfile(style="soft", speed=0.8), 2: CueSpeechProfile(speed=1.1)}
    dialog = _editor(tmp_path / "a.srt", _cues(5), before)
    dialog.cue_list.setCurrentRow(0)
    for row in (2, 4):
        dialog.cue_list.item(row).setSelected(True)

    dialog._apply_bulk()  # everything is "No change"
    assert dialog._collect()[1] == before

    _choose(dialog.bulk_voice_combo, "eve")
    dialog._apply_bulk()
    assert dialog.voice_combo.currentData() == "eve"
    assert "[eve]" in dialog.cue_list.item(4).text()
    assert "[eve]" not in dialog.cue_list.item(3).text()
    assert dialog._collect()[1] == {
        1: CueSpeechProfile(style="soft", speed=0.8, voice_id="eve"),
        2: CueSpeechProfile(speed=1.1),
        3: CueSpeechProfile(voice_id="eve"),
        5: CueSpeechProfile(voice_id="eve"),
    }

    _choose(dialog.bulk_voice_combo, "")
    _choose(dialog.bulk_speed_combo, "set")
    assert dialog.bulk_speed_spin.isEnabled()
    dialog.bulk_speed_spin.setValue(1.2)
    dialog._apply_bulk()
    assert dialog._collect()[1][5] == CueSpeechProfile(speed=1.2)

    _choose(dialog.bulk_speed_combo, "default")
    dialog._apply_bulk()
    assert dialog._collect()[1] == {
        1: CueSpeechProfile(style="soft"),
        2: CueSpeechProfile(speed=1.1),
    }


def test_custom_voice_is_kept_when_viewed(boxes, tmp_path: Path) -> None:
    profiles = {1: CueSpeechProfile(voice_id="nlbqfwie")}
    dialog = _editor(tmp_path / "a.srt", _cues(2), profiles)
    dialog.cue_list.setCurrentRow(1)
    assert dialog.voice_combo.currentData() == ""
    dialog.cue_list.setCurrentRow(0)
    assert dialog.voice_combo.currentData() == "nlbqfwie"
    assert not dialog._has_unsaved_changes()
    assert dialog._collect()[1] == profiles


def _pick_match(dialog, text: str) -> None:  # type: ignore[no-untyped-def]
    index = dialog.match_combo.findText(text)
    assert index > 0, [
        dialog.match_combo.itemText(i) for i in range(dialog.match_combo.count())
    ]
    dialog.match_combo.activated.emit(index)


def test_cues_can_be_selected_by_voice_or_style(boxes, tmp_path: Path) -> None:
    profiles = {
        2: CueSpeechProfile(voice_id="eve"),
        3: CueSpeechProfile(voice_id="custom1", style="soft"),
        5: CueSpeechProfile(voice_id="eve", style="soft"),
    }
    dialog = _editor(tmp_path / "a.srt", _cues(5), profiles)
    dialog.cue_list.setCurrentRow(3)
    dialog.caption_edit.setPlainText("typed")  # must survive the selection

    _pick_match(dialog, "Voice: eve (2)")
    assert dialog._selected_rows() == [1, 4]
    assert dialog.cue_list.currentRow() == 1
    assert dialog.match_combo.currentIndex() == 0
    assert "2 cues" in dialog.status_label.text()
    assert _texts(dialog)[3] == "typed"

    # The selection feeds the bulk change, and the choices follow the result.
    _choose(dialog.bulk_voice_combo, "ara")
    dialog._apply_bulk()
    assert dialog.match_combo.findText("Voice: eve (2)") == -1
    _pick_match(dialog, "Voice: ara (2)")
    _pick_match(dialog, "Voice: custom1 (1)")
    assert dialog._selected_rows() == [2]
    _pick_match(dialog, "Style: Soft <soft> (2)")
    assert dialog._selected_rows() == [2, 4]
    _pick_match(dialog, "Voice: Voice chosen for the build (2)")
    assert dialog._selected_rows() == [0, 3]

    # Changing one cue updates the choices without leaving it.
    _choose(dialog.voice_combo, "ara")
    dialog.voice_combo.activated.emit(dialog.voice_combo.currentIndex())
    assert "[ara]" in dialog.cue_list.item(0).text()
    _pick_match(dialog, "Voice: ara (3)")
    dialog._delete_cues()
    assert _texts(dialog) == ["cue3", "typed"]


def test_overwrite_announces_changes_by_another_app(boxes, tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    dialog = _editor(path, _cues(2))
    path.write_text(format_srt(_cues(1)), encoding="utf-8")
    assert dialog._overwrite() is True
    assert "changed by another app" in boxes.questions[0]
    assert dialog._overwrite() is True
    assert "changed by another app" not in boxes.questions[1]


def test_typed_formatting_is_removed_and_announced(boxes, tmp_path: Path) -> None:
    path = tmp_path / "a.srt"
    dialog = _editor(path, _cues(2))
    dialog.caption_edit.setPlainText(r"{\an8}<i>Hello</i> 1 < 2 [pause]")
    assert dialog._overwrite() is True
    assert "Formatting tags" in boxes.questions[0]
    assert dialog.caption_edit.toPlainText() == "Hello 1 < 2 [pause]"
    assert not dialog._has_unsaved_changes()
    assert "Hello 1 < 2 [pause]" in path.read_text(encoding="utf-8")
    assert dialog._overwrite() is True
    assert "Formatting tags" not in boxes.questions[1]


def _insert_tag(dialog, tag: str) -> None:  # type: ignore[no-untyped-def]
    (action,) = [a for a in dialog.tag_menu.actions() if a.data() == tag]
    action.trigger()


def test_sounds_are_inserted_at_the_cursor(boxes, tmp_path: Path) -> None:
    from PySide6.QtGui import QTextCursor

    from srtspeak.core.speech_profiles import load_speech_profiles
    from srtspeak.core.speech_tags import INLINE_SPEECH_TAGS

    dialog = _editor(tmp_path / "a.srt", _cues(2))
    caption = dialog.caption_edit.toPlainText()
    assert [a.data() for a in dialog.tag_menu.actions()] == list(INLINE_SPEECH_TAGS)

    # Empty TTS text: the subtitle must still be spoken.
    _insert_tag(dialog, "sigh")
    assert dialog.tts_text_edit.toPlainText() == f"{caption}[sigh]"

    dialog.tts_text_edit.moveCursor(QTextCursor.MoveOperation.Start)
    _insert_tag(dialog, "breath")
    assert dialog.tts_text_edit.toPlainText() == f"[breath]{caption}[sigh]"
    assert dialog.caption_edit.toPlainText() == caption
    assert dialog._overwrite() is True
    profile = load_speech_profiles(tmp_path / "a.srt")[1]
    assert profile.tts_text == f"[breath]{caption}[sigh]"


def test_wheel_and_arrow_keys_do_not_insert_sounds(boxes, tmp_path: Path) -> None:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QWheelEvent
    from PySide6.QtWidgets import QApplication

    dialog = _editor(tmp_path / "a.srt", _cues(2))
    at = QPointF(5, 5)
    wheel = QWheelEvent(
        at,
        at,
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(dialog.tag_button, wheel)
    key = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier
    )
    QApplication.sendEvent(dialog.tag_button, key)
    assert dialog.tts_text_edit.toPlainText() == ""
