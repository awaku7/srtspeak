"""Dialog to choose the Fish Audio key, model and voices."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from srtspeak.core.fish_audio import (
    DEFAULT_FISH_VOICES_FILE,
    FISH_MODELS,
    fetch_my_voices,
    fetch_voice,
    find_voice_id,
    save_fish_voices,
)
from srtspeak.core.secrets import (
    FISH_ENV_NAME,
    clear_api_key_keyring,
    fish_api_key_status,
    keyring_available,
    load_api_key_keyring,
    normalize_api_key,
    resolve_fish_api_key,
    save_api_key_keyring,
)
from srtspeak.core.voices import FISH_PREFIX, VoiceOption, voice_gender
from srtspeak.gui.background import BackgroundCall
from srtspeak.gui.fish_search_dialog import FishSearchDialog
from srtspeak.gui.tooltips import explain, explain_rows
from srtspeak.i18n import N_, _

MODEL_LABELS = {
    "s3-pro": N_("s3-pro — paid ($15 per 1M bytes, about 330,000 Japanese characters)"),
    "s3-pro-free": N_("s3-pro-free — free, for trials"),
}
MODEL_NOTES = {
    "s3-pro": N_("Audio may be used commercially if you have the rights in the voice."),
    "s3-pro-free": N_(
        "For tests and trials only. Use s3-pro for audio that earns money or is for work."
    ),
}


class FishVoicesDialog(QDialog):
    """Edit the registered voices; ``model`` and ``session_key`` hold the rest."""

    def __init__(
        self,
        voices: list[VoiceOption],
        model: str,
        session_key: str | None,
        parent: QWidget | None = None,
        *,
        path: Path = DEFAULT_FISH_VOICES_FILE,
        language_code: str = "",
    ) -> None:
        super().__init__(parent)
        self._path = path
        self.model = model
        self.session_key = session_key
        self._language_code = language_code
        self._call = BackgroundCall(self)
        self.setWindowTitle(_("Fish Audio voices"))
        self.resize(680, 520)

        root = QVBoxLayout(self)
        note = QLabel(
            _(
                "Read subtitles with voices from Fish Audio, also with a copy of your "
                "own voice. Make the voice and the API key on the Fish Audio website "
                "first, then register the voice here."
            )
        )
        note.setWordWrap(True)
        root.addWidget(note)

        form = QFormLayout()
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.save_key_btn = self._button(_("Save on this PC"), self._save_key)
        self.save_key_btn.setEnabled(keyring_available())
        self.clear_key_btn = self._button(_("Clear saved"), self._clear_key)
        form.addRow(
            _("API key (FISH_API_KEY)"),
            _row(self.key_edit, self.save_key_btn, self.clear_key_btn),
        )
        self.key_status = QLabel()
        form.addRow("", self.key_status)
        self.model_combo = QComboBox()
        for name in FISH_MODELS:
            self.model_combo.addItem(_(MODEL_LABELS[name]), name)
        self.model_combo.setCurrentIndex(max(0, self.model_combo.findData(model)))
        form.addRow(_("Model"), self.model_combo)
        self.model_note = QLabel()
        self.model_note.setWordWrap(True)
        form.addRow("", self.model_note)
        self.model_combo.currentIndexChanged.connect(self._show_model_note)
        self._show_model_note()
        self.add_edit = QLineEdit()
        self.add_edit.setPlaceholderText(_("Address or ID of a voice page"))
        self.add_btn = self._button(_("Add"), self._add)
        self.load_btn = self._button(_("Load my voices"), self._load)
        self.find_btn = self._button(_("Find voices…"), self._find)
        form.addRow(_("Add a voice"), _row(self.add_edit, self.add_btn))
        form.addRow("", _row(self.find_btn, self.load_btn))
        explain(
            _("Adds the voices that you made on Fish Audio to the list below"),
            self.load_btn,
        )
        explain(
            _("Searches the public voices of Fish Audio. Listening is free of charge."),
            self.find_btn,
        )
        explain(
            _("Keeps the key on this PC, so that you need not enter it again"),
            self.save_key_btn,
        )
        explain_rows(
            form,
            (
                self.key_edit,
                _(
                    "The key that you made on the Fish Audio website. It is not the key "
                    "of xAI."
                ),
            ),
            (
                self.model_combo,
                _("Both speak with the same quality. They differ in price and in use."),
            ),
            (
                self.add_edit,
                _("Open a voice on the Fish Audio website and paste its address here"),
            ),
        )
        root.addLayout(form)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("Name"), _("Gender"), "ID"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        buttons = QHBoxLayout()
        delete_btn = self._button(_("Delete selected"), self._delete)
        explain(
            _("Removes the voices from this list. They stay on Fish Audio."), delete_btn
        )
        buttons.addWidget(delete_btn)
        buttons.addStretch(1)
        buttons.addWidget(self._button(_("Save"), self._save))
        buttons.addWidget(self._button(_("Close"), self.reject))
        root.addLayout(buttons)

        for voice in voices:
            self._append(voice)
        self._refresh_key_status()
        self._saved = self._state()

    def _show_model_note(self, *_args: object) -> None:
        self.model_note.setText(_(MODEL_NOTES[self.model_combo.currentData()]))

    def _button(self, text: str, handler: Callable[[], object]) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)  # Enter must not press one of them
        button.clicked.connect(lambda *_args: handler())
        return button

    # ----- key -----
    def _refresh_key_status(self) -> None:
        status = fish_api_key_status()
        if self.session_key:
            text = _("API key ready (this session)")
        elif status == "set (env)":
            text = _("API key ready (from environment)")
        elif status == "set (keyring)":
            text = _("API key ready (from keyring)")
        else:
            text = _("No API key yet — paste above")
        self.key_status.setText(text)
        self.clear_key_btn.setEnabled(
            load_api_key_keyring(username=FISH_ENV_NAME) is not None
        )

    def _key(self) -> str:
        typed = normalize_api_key(self.key_edit.text())
        if typed:
            self.session_key = typed
            self.key_edit.clear()
            self._refresh_key_status()
        key = resolve_fish_api_key(session_key=self.session_key)
        if not key:
            QMessageBox.warning(
                self, _("Fish Audio voices"), _("Enter the Fish Audio API key first.")
            )
        return key or ""

    def _save_key(self) -> None:
        key = self._key()
        if not key:
            return
        try:
            save_api_key_keyring(key, username=FISH_ENV_NAME)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, _("Error"), _("Could not save key: ") + str(exc))
            return
        # Keep the session key only while another source would win without it.
        self.session_key = None if resolve_fish_api_key() == key else key
        self._refresh_key_status()

    def _clear_key(self) -> None:
        clear_api_key_keyring(username=FISH_ENV_NAME)
        self._refresh_key_status()

    # ----- voices -----
    def _append(self, voice: VoiceOption) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(voice.name))
        gender = QComboBox()
        for label, value in (("—", None), (_("Male"), "male"), (_("Female"), "female")):
            gender.addItem(label, value)
        gender.setCurrentIndex(max(0, gender.findData(voice_gender(voice))))
        self.table.setCellWidget(row, 1, gender)
        item = QTableWidgetItem(voice.voice_id.removeprefix(FISH_PREFIX))
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(row, 2, item)

    def voices(self) -> list[VoiceOption]:
        """Return the rows, including the name that is being edited."""
        for editor in self.table.viewport().findChildren(QLineEdit):
            self.table.commitData(editor)
        voices = []
        for row in range(self.table.rowCount()):
            voice_id = FISH_PREFIX + self.table.item(row, 2).text()
            gender = self.table.cellWidget(row, 1).currentData()
            voices.append(
                VoiceOption(
                    voice_id=voice_id,
                    name=" ".join(self.table.item(row, 0).text().split()) or voice_id,
                    description="",
                    tags=(gender,) if gender else (),
                )
            )
        return voices

    def _state(self) -> tuple[list[VoiceOption], str]:
        return self.voices(), str(self.model_combo.currentData())

    def _delete(self) -> None:
        rows = {index.row() for index in self.table.selectedIndexes()}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)

    def _add(self) -> None:
        voice_id = find_voice_id(self.add_edit.text())
        if voice_id is None:
            self.status_label.setText(
                _(
                    "Paste the address of a voice page on Fish Audio, or its ID "
                    "(32 letters and digits)."
                )
            )
            return
        self._request(lambda key: [fetch_voice(voice_id, api_key=key)])

    def _load(self) -> None:
        self._request(lambda key: fetch_my_voices(api_key=key))

    def _request(self, fetch: Callable[[str], list[VoiceOption]]) -> None:
        key = self._key()
        if not key:
            return
        self._set_busy(True)
        self.status_label.setText(_("Asking Fish Audio…"))
        self._call.start(lambda: fetch(key), self._show)

    def _find(self) -> None:
        key = self._key()
        if key:
            dialog = FishSearchDialog(key, self._language_code, self._add_found, self)
            dialog.exec()
            dialog.deleteLater()

    def _add_found(self, voice: VoiceOption) -> bool:
        if any(known.voice_id == voice.voice_id for known in self.voices()):
            return False
        self._append(voice)
        return True

    def _set_busy(self, busy: bool) -> None:
        self.add_btn.setEnabled(not busy)
        self.load_btn.setEnabled(not busy)
        self.find_btn.setEnabled(not busy)

    def _show(self, result: list[VoiceOption] | Exception) -> None:
        self._set_busy(False)
        if isinstance(result, Exception):
            self.status_label.setText(str(result) or type(result).__name__)
            return
        known = {voice.voice_id for voice in self.voices()}
        new = [voice for voice in result if voice.voice_id not in known]
        for voice in new:
            self._append(voice)
        if new:
            self.add_edit.clear()
            text = _("{n} voices were added. Press Save to keep them.").format(
                n=len(new)
            )
        elif result:
            text = _("Already in the list.")
        else:
            text = _("This Fish Audio account has no voices of its own.")
        self.status_label.setText(text)

    # ----- closing -----
    def _keep_typed_key(self) -> None:
        typed = normalize_api_key(self.key_edit.text())
        if typed:
            self.session_key = typed

    def _save(self) -> None:
        state = self._state()
        try:
            save_fish_voices(state[0], self._path)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, _("Cannot save the voices"), str(exc))
            return
        self._saved = state
        self.model = state[1]
        self._keep_typed_key()
        self._call.cancel()
        self.accept()

    def reject(self) -> None:
        """Close, Esc and the window button all arrive here."""
        if self._state() != self._saved:
            buttons = QMessageBox.StandardButton
            answer = QMessageBox.question(
                self,
                _("Unsaved changes"),
                _("Save the changes before closing?"),
                buttons.Save | buttons.Discard | buttons.Cancel,
                buttons.Save,
            )
            if answer == buttons.Save:
                self._save()
                return
            if answer != buttons.Discard:
                return
        self._keep_typed_key()
        self._call.cancel()
        super().reject()


def _row(*widgets: QWidget) -> QWidget:
    wrap = QWidget()
    layout = QHBoxLayout(wrap)
    layout.setContentsMargins(0, 0, 0, 0)
    for number, widget in enumerate(widgets):
        layout.addWidget(widget, 0 if number else 1)
    return wrap
