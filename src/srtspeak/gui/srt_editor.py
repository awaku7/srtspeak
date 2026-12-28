"""Small SRT editor with per-cue speech settings."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from srtspeak.core.speech_profiles import (
    MAX_TTS_SPEED,
    MIN_TTS_SPEED,
    CueSpeechProfile,
    save_srt_with_profiles,
    speech_profile_path,
)
from srtspeak.core.speech_tags import has_removable_tags, strip_tags
from srtspeak.core.srt_parser import (
    Cue,
    SrtParseError,
    format_srt,
    format_timestamp_ms,
    parse_srt,
    parse_timestamp_ms,
)
from srtspeak.core.cue_preview import SpeechEstimate
from srtspeak.core.fish_audio import registered_voices, voice_name
from srtspeak.core.voices import list_builtin_voices, voice_label
from srtspeak.gui.cue_preview import CuePreviewButton, PreviewJob
from srtspeak.gui.tooltips import explain, explain_rows
from srtspeak.i18n import _

NEW_CUE_MS = 2_000
FAST_COLOR = QColor(200, 90, 0)  # readable on light and dark backgrounds
KEEP = "__keep__"  # bulk choice: leave the setting of each cue as it is
_UTF8_NAMES = {"utf-8", "utf-8-sig"}
_BLANK_LINE_RE = re.compile(r"\n[ \t\u3000]*\n")


def N_(message: str) -> str:
    """Mark message for gettext extraction (no runtime translation)."""
    return message


STYLE_OPTIONS = (
    (N_("Normal"), ""),
    (N_("Soft <soft>"), "soft"),
    (N_("Whisper <whisper>"), "whisper"),
    (N_("Loud <loud>"), "loud"),
    (N_("Build intensity <build-intensity>"), "build-intensity"),
    (N_("Decrease intensity <decrease-intensity>"), "decrease-intensity"),
    (N_("Higher pitch <higher-pitch>"), "higher-pitch"),
    (N_("Lower pitch <lower-pitch>"), "lower-pitch"),
    (N_("Slow <slow>"), "slow"),
    (N_("Fast <fast>"), "fast"),
    (N_("Sing-song <sing-song>"), "sing-song"),
    (N_("Singing <singing>"), "singing"),
    (N_("Emphasis <emphasis>"), "emphasis"),
)


def _read_file_state(srt_path: Path) -> list[bytes | None]:
    """Return the SRT and its speech settings, to notice changes by other apps."""
    state: list[bytes | None] = []
    for path in (srt_path, speech_profile_path(srt_path)):
        try:
            state.append(path.read_bytes())
        except OSError:
            state.append(None)
    return state


INLINE_TAG_OPTIONS = (
    (N_("Pause"), "pause"),
    (N_("Long pause"), "long-pause"),
    (N_("Breath"), "breath"),
    (N_("Breathing in"), "inhale"),
    (N_("Breathing out"), "exhale"),
    (N_("Sigh"), "sigh"),
    (N_("Laugh"), "laugh"),
    (N_("Chuckle"), "chuckle"),
    (N_("Giggle"), "giggle"),
    (N_("Crying"), "cry"),
    (N_("Humming a tune"), "hum-tune"),
    (N_("Tsk (disapproval)"), "tsk"),
    (N_("Tongue click"), "tongue-click"),
    (N_("Lip smack"), "lip-smack"),
)


class CueInputError(ValueError):
    """Invalid input in one row; ``row`` lets the editor jump to it."""

    def __init__(self, row: int, detail: str) -> None:
        super().__init__(
            _("Cue {number}: {detail}").format(number=row + 1, detail=detail)
        )
        self.row = row


class SrtEditorDialog(QDialog):
    """Edit subtitle text/timing and separate TTS-only speech directions."""

    def __init__(
        self,
        srt_path: Path,
        cues: list[Cue],
        profiles: dict[int, CueSpeechProfile],
        parent: QWidget | None = None,
        *,
        encoding: str = "utf-8",
        formatting_dropped: bool = False,
        profiles_unsaved: bool = False,
        make_preview: Callable[[Cue, CueSpeechProfile], PreviewJob] | None = None,
        estimate: Callable[
            [list[tuple[Cue, CueSpeechProfile]]], list[SpeechEstimate]
        ]
        | None = None,
    ) -> None:
        """
        *make_preview*: returns the job that speaks one cue, or raises ValueError.
        *estimate*: returns how long cues take to speak, without any request.
        *formatting_dropped*: the file has tags or positions that *cues* lack.
        *profiles_unsaved*: *profiles* do not match the stored ones, so a build
        fails until the SRT is saved here.
        """
        super().__init__(parent)
        self.srt_path = Path(srt_path)
        self.saved_path: Path | None = None
        self._file_state = _read_file_state(self.srt_path)
        self._encoding = encoding
        self._formatting_dropped = formatting_dropped
        self._profiles_unsaved = profiles_unsaved
        self._make_preview = make_preview
        self._estimate = estimate
        self._estimates: list[SpeechEstimate | None] = []
        self._rows: list[dict[str, object]] = []
        for cue in sorted(cues, key=lambda c: (c.start_ms, c.index)):
            profile = profiles.get(cue.index, CueSpeechProfile())
            self._rows.append(
                {
                    "index": cue.index,
                    "start": format_timestamp_ms(cue.start_ms),
                    "end": format_timestamp_ms(cue.end_ms),
                    "text": cue.text,
                    "tts_text": (profile.tts_text or "").strip(),
                    "style": profile.style or "",
                    "speed": profile.speed,
                    "voice_id": profile.voice_id or "",
                }
            )
        self._voice_names = {v.voice_id: v.name for v in registered_voices()}
        self._saved_rows = self._snapshot()
        self._active_row: int | None = None
        self._match_choices: list[tuple[str, tuple[str, str] | None]] = []
        self._refresh_title()
        self.setMinimumSize(900, 650)

        root = QVBoxLayout(self)
        help_label = QLabel(
            _(
                "Edit subtitle text and timing. The speech settings below are "
                "not shown in subtitles; they are saved in a .srtspeak.json file next "
                "to the SRT.\nTTS text accepts tags such as [pause] and [laugh]."
            )
        )
        help_label.setWordWrap(True)
        root.addWidget(help_label)

        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        self.cue_list = QListWidget()
        self.cue_list.setMinimumWidth(250)
        self.cue_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        explain(_("Use Ctrl / Shift to select several cues."), self.cue_list)
        self.cue_list.currentRowChanged.connect(self._select_row)
        self.match_combo = QComboBox()
        explain(
            _("Selects every cue that uses the chosen voice or style."),
            self.match_combo,
        )
        self.match_combo.activated.connect(self._select_matching)
        list_side = QWidget()
        list_column = QVBoxLayout(list_side)
        list_column.setContentsMargins(0, 0, 4, 0)
        list_column.addWidget(self.match_combo)
        list_column.addWidget(self.cue_list, 1)
        body.addWidget(list_side)

        form_side = QWidget()
        form = QFormLayout(form_side)
        form.setContentsMargins(4, 0, 0, 0)
        self.start_edit = QLineEdit()
        self.start_edit.setPlaceholderText("HH:MM:SS,mmm")
        self.end_edit = QLineEdit()
        self.end_edit.setPlaceholderText("HH:MM:SS,mmm")
        form.addRow(_("Start time"), self.start_edit)
        form.addRow(_("End time"), self.end_edit)

        self.caption_edit = QPlainTextEdit()
        self.caption_edit.setPlaceholderText(_("Text shown as the subtitle"))
        self.caption_edit.setMinimumHeight(90)
        form.addRow(_("Subtitle text"), self.caption_edit)

        self.tts_text_edit = QPlainTextEdit()
        self.tts_text_edit.setPlaceholderText(
            _(
                "Leave empty to use the subtitle text. "
                "Example: <whisper>It is a secret.</whisper> [pause]"
            )
        )
        self.tts_text_edit.setMinimumHeight(80)
        form.addRow(_("TTS text (optional)"), self.tts_text_edit)

        # A menu, not a combo box: the mouse wheel or an arrow key must not insert.
        self.tag_button = QPushButton(_("Insert a pause or sound into the TTS text…"))
        self.tag_button.setAutoDefault(False)
        self.tag_menu = QMenu(self.tag_button)
        for label, tag in INLINE_TAG_OPTIONS:
            action = self.tag_menu.addAction(f"{_(label)} [{tag}]")
            action.setData(tag)
        self.tag_menu.triggered.connect(self._insert_tag)
        self.tag_button.setMenu(self.tag_menu)
        form.addRow("", self.tag_button)

        self.style_combo = self._create_style_combo()
        form.addRow(_("Delivery style"), self.style_combo)

        self.voice_combo = self._create_voice_combo()
        form.addRow(_("Voice"), self.voice_combo)
        # Keep the list and the selection choices up to date while editing.
        for combo in (self.style_combo, self.voice_combo):
            combo.activated.connect(lambda *_args: self._store_current())

        speed_row = QHBoxLayout()
        speed_row.setContentsMargins(0, 0, 0, 0)
        self.speed_override = QCheckBox(_("Override speed for this cue only"))
        self.speed_spin = self._create_speed_spin()
        self.speed_override.toggled.connect(self.speed_spin.setEnabled)
        speed_row.addWidget(self.speed_override)
        speed_row.addWidget(self.speed_spin)
        speed_row.addStretch(1)
        speed_widget = QWidget()
        speed_widget.setLayout(speed_row)
        form.addRow(_("Speed"), speed_widget)

        self.listen_btn = CuePreviewButton(self._preview_job, self)
        self.listen_btn.setVisible(make_preview is not None)
        self.listen_btn.made.connect(self._store_current)
        self.pace_label = QLabel("")
        explain(
            _(
                "An estimate from the text. After listening or a build it is the real "
                "length of the speech."
            ),
            self.pace_label,
        )
        listen_row = QHBoxLayout()
        listen_row.setContentsMargins(0, 0, 0, 0)
        self.pace_label.setWordWrap(True)
        listen_row.addWidget(self.listen_btn)
        listen_row.addWidget(self.pace_label, 1)
        listen_widget = QWidget()
        listen_widget.setLayout(listen_row)
        form.addRow("", listen_widget)
        # Update the pace shortly after typing stops.
        self._typing_timer = QTimer(self)
        self._typing_timer.setSingleShot(True)
        self._typing_timer.setInterval(400)
        self._typing_timer.timeout.connect(self._store_current)
        for changed in (
            self.start_edit.textEdited,
            self.end_edit.textEdited,
            self.caption_edit.textChanged,
            self.tts_text_edit.textChanged,
            self.speed_override.toggled,
            self.speed_spin.valueChanged,
        ):
            changed.connect(lambda *_args: self._typing_timer.start())

        time_help = _("Hours:minutes:seconds,milliseconds, such as 00:01:23,456")
        explain_rows(
            form,
            (self.start_edit, time_help),
            (self.end_edit, time_help),
            (self.caption_edit, _("The text that is shown as the subtitle")),
            (
                self.tts_text_edit,
                _(
                    "Only for speaking. Write here what is to be said instead of the "
                    "subtitle, such as a shorter text or a reading in hiragana."
                ),
            ),
            (
                self.tag_button,
                _("Puts a pause, a laugh or the like where the cursor is in the text above"),
            ),
            (self.style_combo, _("How this cue is spoken, such as in a whisper")),
            (self.voice_combo, _("Another voice for this cue only")),
            (
                self.speed_override,
                _("Normally off: the cue then has the speed of the Build tab."),
            ),
        )
        body.addWidget(form_side)
        body.setStretchFactor(0, 2)
        body.setStretchFactor(1, 3)
        body.setSizes([380, 560])
        root.addWidget(body, 1)

        bulk_box = QGroupBox(_("Change selected cues together"))
        bulk_row = QHBoxLayout(bulk_box)
        self.bulk_style_combo = self._create_style_combo(keep_option=True)
        self.bulk_voice_combo = self._create_voice_combo(keep_option=True)
        self.bulk_speed_combo = QComboBox()
        self.bulk_speed_combo.addItem(_("No change"), KEEP)
        self.bulk_speed_combo.addItem(_("Overall speed"), "default")
        self.bulk_speed_combo.addItem(_("Set to"), "set")
        self.bulk_speed_spin = self._create_speed_spin()
        self.bulk_speed_combo.currentIndexChanged.connect(
            lambda *_args: self.bulk_speed_spin.setEnabled(
                self.bulk_speed_combo.currentData() == "set"
            )
        )
        self.bulk_apply_btn = self._create_button(
            _("Apply to selected cues"), self._apply_bulk
        )
        for label, combo, stretch in (
            (_("Style"), self.bulk_style_combo, 1),
            (_("Voice"), self.bulk_voice_combo, 1),
            (_("Speed"), self.bulk_speed_combo, 0),
        ):
            bulk_row.addWidget(QLabel(label))
            bulk_row.addWidget(combo, stretch)
        bulk_row.addWidget(self.bulk_speed_spin)
        bulk_row.addWidget(self.bulk_apply_btn)
        explain(
            _(
                "Changes all cues that are selected in the list at once. What is set "
                "to “No change” stays as it is in each cue."
            ),
            bulk_box,
        )
        root.addWidget(bulk_box)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)
        self.listen_btn.message.connect(self.status_label.setText)

        actions = QHBoxLayout()
        actions.addWidget(
            self._create_button(_("Add cue after current"), self._add_cue)
        )
        self.delete_btn = self._create_button(
            _("Delete selected cues"), self._delete_cues
        )
        actions.addWidget(self.delete_btn)
        actions.addStretch(1)
        overwrite_btn = self._create_button(_("Overwrite"), self._overwrite)
        save_as_btn = self._create_button(_("Save SRT as…"), self._save_as)
        actions.addWidget(overwrite_btn)
        actions.addWidget(save_as_btn)
        explain(
            _("Deletes the cues selected in the list. This cannot be undone."),
            self.delete_btn,
        )
        explain(_("Saves the changes to the SRT that is open"), overwrite_btn)
        explain(
            _("Saves under a new name. You then continue with the new file."),
            save_as_btn,
        )
        actions.addWidget(self._create_button(_("Close"), self.reject))
        root.addLayout(actions)

        self._refresh_cue_list(0)
        overlaps = self._overlapping_rows()
        if overlaps:
            self.status_label.setText(self._overlap_message(overlaps))

    # ----- widget helpers ---------------------------------------------------

    def _create_button(self, text: str, handler) -> QPushButton:
        button = QPushButton(text)
        # Otherwise Enter in a time field clicks the first button of the dialog.
        button.setAutoDefault(False)
        button.clicked.connect(lambda *_args: handler())
        return button

    def _create_speed_spin(self) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(MIN_TTS_SPEED, MAX_TTS_SPEED)
        spin.setDecimals(2)
        spin.setSingleStep(0.05)
        spin.setValue(1.0)
        spin.setSuffix("×")
        spin.setEnabled(False)
        return spin

    def _create_voice_combo(self, *, keep_option: bool = False) -> QComboBox:
        combo = QComboBox()
        # Long descriptions must not widen the dialog.
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(12)
        if keep_option:
            combo.addItem(_("No change"), KEEP)
        combo.addItem(_("Voice chosen for the build"), "")
        for voice in [*registered_voices(), *list_builtin_voices()]:
            combo.addItem(voice_label(voice), voice.voice_id)
        return combo

    def _create_style_combo(self, *, keep_option: bool = False) -> QComboBox:
        combo = QComboBox()
        if keep_option:
            combo.addItem(_("No change"), KEEP)
        for label, tag in STYLE_OPTIONS:
            combo.addItem(_(label), tag)
        return combo

    def _refresh_title(self) -> None:
        self.setWindowTitle(
            _("SRT editor / speech — {name}").format(name=self.srt_path.name)
        )

    def _set_fields_enabled(self, enabled: bool) -> None:
        for widget in (
            self.start_edit,
            self.end_edit,
            self.caption_edit,
            self.tts_text_edit,
            self.tag_button,
            self.style_combo,
            self.voice_combo,
            self.speed_override,
            self.listen_btn,
            self.delete_btn,
        ):
            widget.setEnabled(enabled)
        self.speed_spin.setEnabled(enabled and self.speed_override.isChecked())

    # ----- row state --------------------------------------------------------

    def _snapshot(self) -> list[dict[str, object]]:
        return [dict(row) for row in self._rows]

    def _has_unsaved_changes(self) -> bool:
        self._store_current()
        return self._profiles_unsaved or self._rows != self._saved_rows

    def _store_current(self) -> None:
        row = self._active_row
        if row is None or not 0 <= row < len(self._rows):
            return
        data = self._rows[row]
        speed = self.speed_spin.value() if self.speed_override.isChecked() else None
        previous = data["speed"]
        if speed is not None and previous is not None:
            # The spin box shows two decimals; do not round an untouched value.
            if round(float(previous), 2) == round(speed, 2):
                speed = previous
        times = (data["start"], data["end"])
        data.update(
            start=self.start_edit.text().strip(),
            end=self.end_edit.text().strip(),
            text=self.caption_edit.toPlainText().strip(),
            tts_text=self.tts_text_edit.toPlainText().strip(),
            style=str(self.style_combo.currentData() or ""),
            speed=speed,
            voice_id=str(self.voice_combo.currentData() or ""),
        )
        if times != (data["start"], data["end"]):
            self._refresh_estimates()  # it may overlap the cues after it
        else:
            self._refresh_estimates([row])
        self._show_pace()
        self._refresh_match_combo()

    def _select_row(self, row: int) -> None:
        self.listen_btn.stop()  # it would no longer match the shown cue
        self._store_current()
        if row < 0 or row >= len(self._rows):
            self._active_row = None
            self._set_fields_enabled(False)
            return
        self._active_row = row
        self._load_fields(row)
        self._typing_timer.stop()  # loading is not typing
        self._set_fields_enabled(True)
        self._show_pace()
        self.status_label.setText(
            _("Cue {number} of {total}").format(number=row + 1, total=len(self._rows))
        )

    def _load_fields(self, row: int) -> None:
        data = self._rows[row]
        self.start_edit.setText(str(data["start"]))
        self.end_edit.setText(str(data["end"]))
        self.caption_edit.setPlainText(str(data["text"]))
        self.tts_text_edit.setPlainText(str(data["tts_text"]))
        style_index = self.style_combo.findData(str(data["style"]))
        self.style_combo.setCurrentIndex(max(0, style_index))
        voice_id = str(data["voice_id"])
        if self.voice_combo.findData(voice_id) < 0:
            # A custom voice; keep it instead of falling back silently.
            self.voice_combo.addItem(voice_name(voice_id), voice_id)
        self.voice_combo.setCurrentIndex(self.voice_combo.findData(voice_id))
        speed = data["speed"]
        self.speed_override.setChecked(speed is not None)
        self.speed_spin.setValue(float(speed) if speed is not None else 1.0)

    def _refresh_cue_list(self, select: int) -> None:
        """Rebuild the list from ``_rows`` and select one row.

        Callers store the fields first: ``_active_row`` is stale after a change.
        """
        self._active_row = None
        self.cue_list.blockSignals(True)
        self.cue_list.clear()
        for _row in range(len(self._rows)):
            self.cue_list.addItem(QListWidgetItem(""))
        self._refresh_estimates()
        self.cue_list.blockSignals(False)
        self._refresh_match_combo()
        if self._rows:
            self.cue_list.setCurrentRow(min(max(select, 0), len(self._rows) - 1))
            return
        for edit in (self.start_edit, self.end_edit):
            edit.setText("")
        for edit in (self.caption_edit, self.tts_text_edit):
            edit.setPlainText("")
        self._set_fields_enabled(False)

    def _update_list_item(self, row: int) -> None:
        if not 0 <= row < self.cue_list.count() or row >= len(self._rows):
            return
        data = self._rows[row]
        preview = " ".join(str(data["text"]).split())
        if len(preview) > 42:
            preview = preview[:39] + "..."
        voice_id = str(data["voice_id"])
        name = self._voice_names.get(voice_id, voice_id)
        voice = f"[{name}] " if name else ""
        estimate = self._estimates[row] if row < len(self._estimates) else None
        fast = estimate is not None and estimate.too_fast
        pace = f"⚠{estimate.ratio:.1f}× " if fast else ""
        item = self.cue_list.item(row)
        item.setText(
            f"{row + 1:04d}  {data['start']}  {pace}{voice}{preview or _('(no text)')}"
        )
        item.setData(
            Qt.ItemDataRole.ForegroundRole, QBrush(FAST_COLOR) if fast else None
        )

    # ----- pace of the speech -----------------------------------------------

    def _refresh_estimates(self, rows: list[int] | None = None) -> None:
        """Estimate all or some rows again and update them in the list."""
        if rows is None or len(self._estimates) != len(self._rows):
            rows = list(range(len(self._rows)))
            self._estimates = [None] * len(rows)
        items: list[tuple[Cue, CueSpeechProfile]] = []
        valid: list[int] = []
        all_rows = len(rows) == len(self._rows)
        free_from = 0
        for row in rows:
            self._estimates[row] = None
            if self._estimate is None:
                continue
            if not all_rows:
                free_from = self._free_from(row)
            try:
                cue, profile = self._cue_as_built(row, free_from)
            except ValueError:
                continue  # unfinished input; explained when saving
            free_from = max(free_from, cue.end_ms)
            items.append((cue, profile))
            valid.append(row)
        if items and self._estimate is not None:
            for row, estimate in zip(valid, self._estimate(items)):
                self._estimates[row] = estimate
        for row in rows:
            self._update_list_item(row)

    def _show_pace(self) -> None:
        row = self._active_row
        estimate = (
            self._estimates[row]
            if row is not None and row < len(self._estimates)
            else None
        )
        text = ""
        if estimate is not None:
            values = {
                "speech": f"{estimate.seconds:.1f}",
                "window": f"{estimate.window_ms / 1000:.1f}",
            }
            if estimate.measured:
                text = _("Speech {speech} s / cue {window} s").format(**values)
            else:
                text = _("Speech about {speech} s / cue {window} s").format(**values)
            if estimate.too_fast:
                text = "⚠ " + _("{text} — too fast ({ratio}×)").format(
                    text=text, ratio=f"{estimate.ratio:.1f}"
                )
        self.pace_label.setText(text)

    def _fast_rows(self) -> list[int]:
        return [row for row, e in enumerate(self._estimates) if e and e.too_fast]

    def _selected_rows(self) -> list[int]:
        return sorted(self.cue_list.row(item) for item in self.cue_list.selectedItems())

    def _refresh_match_combo(self) -> None:
        """List only the voices and styles that this SRT really uses."""
        choices: list[tuple[str, tuple[str, str] | None]] = [
            (_("Select cues by voice or style…"), None)
        ]
        fast = len(self._fast_rows())
        if fast:
            choices.append((_("Likely too fast ({n})").format(n=fast), ("fast", "")))
        voices = Counter(str(data["voice_id"]) for data in self._rows)
        for voice_id, count in sorted(voices.items()):
            name = self._voice_names.get(voice_id, voice_id) or _(
                "Voice chosen for the build"
            )
            choices.append(
                (
                    _("Voice: {name} ({n})").format(name=name, n=count),
                    ("voice_id", voice_id),
                )
            )
        styles = Counter(str(data["style"]) for data in self._rows)
        for label, tag in STYLE_OPTIONS:
            if styles[tag]:
                choices.append(
                    (
                        _("Style: {name} ({n})").format(name=_(label), n=styles[tag]),
                        ("style", tag),
                    )
                )
        if choices == self._match_choices:
            return
        self._match_choices = choices
        self.match_combo.clear()
        self.match_combo.addItems([text for text, _match in choices])

    def _select_matching(self, choice: int) -> None:
        match = self._match_choices[choice][1]
        self.match_combo.setCurrentIndex(0)
        if match is None:
            return
        field, value = match
        self._store_current()
        if field == "fast":
            rows = self._fast_rows()
        else:
            rows = [row for row, data in enumerate(self._rows) if data[field] == value]
        if not rows:
            return
        self.cue_list.setCurrentRow(rows[0])
        self.cue_list.clearSelection()
        for row in rows:
            self.cue_list.item(row).setSelected(True)
        self.cue_list.scrollToItem(self.cue_list.item(rows[0]))
        self.status_label.setText(_("Selected {n} cues.").format(n=len(rows)))

    # ----- editing actions --------------------------------------------------

    def _apply_bulk(self) -> None:
        selected_rows = self._selected_rows()
        if not selected_rows:
            self.status_label.setText(_("Select the cues to change."))
            return
        changes: dict[str, object] = {}
        for field, combo in (
            ("style", self.bulk_style_combo),
            ("voice_id", self.bulk_voice_combo),
        ):
            if combo.currentData() != KEEP:
                changes[field] = str(combo.currentData() or "")
        speed_choice = self.bulk_speed_combo.currentData()
        if speed_choice != KEEP:
            changes["speed"] = (
                self.bulk_speed_spin.value() if speed_choice == "set" else None
            )
        if not changes:
            self.status_label.setText(_("Choose a style, voice or speed to apply."))
            return
        self._store_current()
        for row in selected_rows:
            self._rows[row].update(changes)
        self._refresh_estimates(selected_rows)
        if self._active_row is not None:
            self._load_fields(self._active_row)
        self._show_pace()
        self._refresh_match_combo()
        self.status_label.setText(
            _("Changed {n} cues.").format(n=len(selected_rows))
        )

    def _insert_tag(self, action: QAction) -> None:
        if not self.tts_text_edit.toPlainText().strip():
            # TTS text replaces the subtitle, so a tag alone would silence the cue.
            self.tts_text_edit.setPlainText(self.caption_edit.toPlainText().strip())
            self.tts_text_edit.moveCursor(QTextCursor.MoveOperation.End)
        self.tts_text_edit.insertPlainText(f"[{action.data()}]")
        self.tts_text_edit.setFocus()

    def _add_cue(self) -> None:
        """Insert after the current cue, using the free time before the next one."""
        self._store_current()
        row = self._active_row
        position = len(self._rows) if row is None else row + 1
        start_ms = 0
        next_start_ms: int | None = None
        try:
            if position > 0:
                start_ms = self._time_ms(position - 1, "end")
            if position < len(self._rows):
                next_start_ms = self._time_ms(position, "start")
        except CueInputError as exc:
            self._show_input_error(_("Cannot add a cue"), exc)
            return
        end_ms = start_ms + NEW_CUE_MS
        has_room = next_start_ms is None or next_start_ms > start_ms
        if next_start_ms is not None and has_room:
            end_ms = min(end_ms, next_start_ms)
        self._rows.insert(
            position,
            {
                "index": None,
                "start": format_timestamp_ms(start_ms),
                "end": format_timestamp_ms(end_ms),
                "text": "",
                "tts_text": "",
                "style": "",
                "speed": None,
                "voice_id": "",
            },
        )
        self._refresh_cue_list(position)
        self.caption_edit.setFocus()
        if not has_room:
            self.status_label.setText(
                _(
                    "Added cue {number}, but there is no free time before the next "
                    "cue. Adjust the times."
                ).format(number=position + 1)
            )

    def _delete_cues(self) -> None:
        selected_rows = self._selected_rows()
        if not selected_rows:
            self.status_label.setText(_("Select the cues to delete."))
            return
        if len(selected_rows) > 1:
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(
                self,
                _("Delete cues"),
                _("Delete the {n} selected cues?").format(n=len(selected_rows)),
                buttons.Yes | buttons.No,
                buttons.No,
            )
            if answer != buttons.Yes:
                return
        self._store_current()
        for row in reversed(selected_rows):
            del self._rows[row]
        self._refresh_cue_list(selected_rows[0])

    # ----- validation -------------------------------------------------------

    def _time_ms(self, row: int, field: str) -> int:
        value = str(self._rows[row][field])
        try:
            return parse_timestamp_ms(value)
        except SrtParseError as exc:
            detail = (
                _("the start time is not valid ({detail})")
                if field == "start"
                else _("the end time is not valid ({detail})")
            )
            raise CueInputError(row, detail.format(detail=exc.issues[0])) from exc

    def _overlapping_rows(self) -> list[int]:
        """Return rows that start before an earlier cue ends."""
        overlaps: list[int] = []
        latest_end = -1
        for row in range(len(self._rows)):
            if self._time_ms(row, "start") < latest_end:
                overlaps.append(row)
            latest_end = max(latest_end, self._time_ms(row, "end"))
        return overlaps

    def _overlap_message(self, rows: list[int]) -> str:
        numbers = ", ".join(str(row + 1) for row in rows[:10])
        if len(rows) > 10:
            numbers += ", …"
        return _(
            "{n} cues start before an earlier cue ends (cue {numbers}). A build "
            "delays their start, or fails if a cue lies entirely within an earlier one."
        ).format(n=len(rows), numbers=numbers)

    def _checked_row(self, row: int) -> tuple[Cue, CueSpeechProfile]:
        """Return one row as it would be saved, or raise CueInputError."""
        data = self._rows[row]
        start_ms = self._time_ms(row, "start")
        end_ms = self._time_ms(row, "end")
        # Formatting is removed when an SRT is opened; do the same when saving.
        text = strip_tags(str(data["text"]), keep_speech_tags=True).strip()
        if end_ms <= start_ms:
            raise CueInputError(row, _("the end time must be after the start time."))
        if not strip_tags(text, keep_speech_tags=False).strip():
            raise CueInputError(row, _("the subtitle text is empty."))
        if _BLANK_LINE_RE.search(text):
            raise CueInputError(
                row, _("the subtitle text cannot contain a blank line.")
            )
        profile = CueSpeechProfile(
            tts_text=str(data["tts_text"]).strip() or None,
            style=str(data["style"]) or None,
            speed=float(data["speed"]) if data["speed"] is not None else None,
            voice_id=str(data["voice_id"]) or None,
        )
        try:
            profile.validate()
        except ValueError as exc:
            raise CueInputError(row, str(exc)) from exc
        return Cue(index=row + 1, start_ms=start_ms, end_ms=end_ms, text=text), profile

    def _free_from(self, row: int) -> int:
        """Return when the cues before *row* have ended."""
        try:
            return max(
                (self._time_ms(earlier, "end") for earlier in range(row)), default=0
            )
        except CueInputError:
            return 0  # that row is reported when saving

    def _cue_as_built(self, row: int, free_from: int) -> tuple[Cue, CueSpeechProfile]:
        """Return one row as a build of the saved file would use it."""
        cue, profile = self._checked_row(row)
        # The text as a build reads it back from the saved file.
        cue = parse_srt(format_srt([cue]), fix_overlap=False)[0]
        # A build delays the start until the earlier cues have ended.
        if cue.start_ms < free_from < cue.end_ms:
            cue = replace(cue, start_ms=free_from)
        return cue, profile

    def _preview_job(self) -> PreviewJob:
        self._store_current()
        row = self._active_row
        if row is None or self._make_preview is None:
            raise ValueError(_("Select a cue to listen to."))
        return self._make_preview(*self._cue_as_built(row, self._free_from(row)))

    def _collect(self) -> tuple[list[Cue], dict[int, CueSpeechProfile]]:
        self._store_current()
        if not self._rows:
            raise ValueError(_("An SRT needs at least one cue."))
        cues: list[Cue] = []
        profiles: dict[int, CueSpeechProfile] = {}
        previous_start = -1
        latest_end = -1
        for row in range(len(self._rows)):
            cue, profile = self._checked_row(row)
            if cue.start_ms < previous_start:
                raise CueInputError(row, _("it starts before the previous cue starts."))
            if cue.end_ms <= latest_end:
                # A partial overlap can be shifted by the build; this one cannot.
                raise CueInputError(row, _("it lies entirely within an earlier cue."))
            previous_start = cue.start_ms
            latest_end = cue.end_ms
            cues.append(cue)
            if not profile.is_empty:
                profiles[cue.index] = profile

        # Run the same validation as normal builds without shifting edited timings.
        parse_srt(format_srt(cues), fix_overlap=False)
        return cues, profiles

    # ----- saving -----------------------------------------------------------

    def _show_input_error(self, title: str, exc: Exception) -> None:
        row = getattr(exc, "row", None)
        if row is not None:
            self.cue_list.setCurrentRow(row)
        self.status_label.setText(str(exc))
        QMessageBox.warning(self, title, str(exc))

    def _collect_or_warn(
        self,
    ) -> tuple[list[Cue], dict[int, CueSpeechProfile]] | None:
        try:
            return self._collect()
        except ValueError as exc:
            self._show_input_error(_("Cannot save the SRT"), exc)
            return None

    def _save_notes(self) -> list[str]:
        """Side effects of saving that the user should know in advance."""
        notes: list[str] = []
        overlaps = self._overlapping_rows()
        if overlaps:
            notes.append(self._overlap_message(overlaps))
        if any(
            data["index"] not in (None, row + 1) for row, data in enumerate(self._rows)
        ):
            notes.append(
                _(
                    "Cue numbers will be renumbered from 1. Speech styles can no "
                    "longer be copied to translated SRTs that keep the old numbers."
                )
            )
        if self._formatting_dropped or any(
            has_removable_tags(str(data["text"])) for data in self._rows
        ):
            notes.append(
                _(
                    "Formatting tags such as <i> and positions written after the "
                    "times will be removed."
                )
            )
        if self._encoding not in _UTF8_NAMES:
            notes.append(
                _("The character encoding changes from {encoding} to UTF-8.").format(
                    encoding=self._encoding
                )
            )
        return notes

    def _confirm(self, title: str, parts: list[str]) -> bool:
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self,
            title,
            "\n\n".join([*parts, _("Continue?")]),
            buttons.Yes | buttons.No,
            buttons.No,
        )
        return answer == buttons.Yes

    def _write_output(
        self,
        target: Path,
        cues: list[Cue],
        profiles: dict[int, CueSpeechProfile],
    ) -> bool:
        try:
            save_srt_with_profiles(target, format_srt(cues), profiles)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, _("SRT save error"), str(exc))
            return False
        self.srt_path = target
        self.saved_path = target
        self._file_state = _read_file_state(target)
        self._encoding = "utf-8"
        self._formatting_dropped = False
        self._profiles_unsaved = False
        for row, data in enumerate(self._rows):
            data["index"] = row + 1
            data["text"] = cues[row].text
        if self._active_row is not None:
            self._load_fields(self._active_row)
        self._saved_rows = self._snapshot()
        self._refresh_title()
        self.status_label.setText(_("Saved: {path}").format(path=target))
        return True

    def _overwrite(self) -> bool:
        collected = self._collect_or_warn()
        if collected is None:
            return False
        if not self.srt_path.is_file():
            QMessageBox.warning(
                self,
                _("Cannot overwrite"),
                _("The original SRT was not found. Use “Save SRT as…” instead."),
            )
            return False
        message = _("This overwrites the SRT and its speech settings.\n{path}").format(
            path=self.srt_path
        )
        parts = [message, *self._save_notes()]
        if _read_file_state(self.srt_path) != self._file_state:
            parts.insert(
                1,
                _(
                    "The file was changed by another app after it was opened here. "
                    "Those changes will be lost."
                ),
            )
        if not self._confirm(_("Overwrite SRT"), parts):
            return False
        return self._write_output(self.srt_path, *collected)

    def _save_as(self) -> bool:
        collected = self._collect_or_warn()
        if collected is None:
            return False
        notes = self._save_notes()
        if notes and not self._confirm(_("Save SRT as"), notes):
            return False

        default_path = self.srt_path.with_name(f"{self.srt_path.stem}_edited.srt")
        output, _selected_filter = QFileDialog.getSaveFileName(
            self,
            _("Save edited SRT"),
            str(default_path),
            "SRT files (*.srt)",
        )
        if not output:
            return False
        target = Path(output).expanduser().resolve()
        if target.suffix.lower() != ".srt":
            # Append, so "movie.ja" does not become an existing "movie.srt".
            target = target.with_name(target.name + ".srt")
            if target.exists():
                message = _("This file already exists and will be replaced.\n{path}")
                if not self._confirm(
                    _("Save SRT as"), [message.format(path=target)]
                ):
                    return False
        return self._write_output(target, *collected)

    def reject(self) -> None:
        """Close, Esc and the window button all arrive here."""
        if self._has_unsaved_changes():
            buttons = QMessageBox.StandardButton
            message = _("Save the changes before closing?")
            if self._profiles_unsaved:
                message = (
                    _(
                        "The speech settings do not match this SRT yet. "
                        "Builds fail until you save here."
                    )
                    + "\n\n"
                    + message
                )
            answer = QMessageBox.question(
                self,
                _("Unsaved changes"),
                message,
                buttons.Save | buttons.Discard | buttons.Cancel,
                buttons.Save,
            )
            if answer == buttons.Save:
                if not self._overwrite():
                    return
            elif answer != buttons.Discard:
                return
        self.listen_btn.stop()
        super().reject()
