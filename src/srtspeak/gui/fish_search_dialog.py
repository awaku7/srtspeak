"""Dialog to find public Fish Audio voices, listen to them and add them."""

from __future__ import annotations

import html
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from srtspeak.core.fish_audio import FoundVoice, fetch_sample, search_voices
from srtspeak.core.languages import list_language_options
from srtspeak.core.voices import VoiceOption, voice_gender
from srtspeak.gui.background import BackgroundCall
from srtspeak.gui.tooltips import explain
from srtspeak.gui.voice_preview import SamplePlayer
from srtspeak.i18n import N_, _

SORTS = (
    ("score", N_("Recommended")),
    ("task_count", N_("Most used")),
    ("created_at", N_("Newest")),
)


class FishSearchDialog(QDialog):
    """Calls *add* for each chosen voice; it returns False for a known one."""

    def __init__(
        self,
        api_key: str,
        language_code: str,
        add: Callable[[VoiceOption], bool],
        parent: QWidget | None = None,
        *,
        player_factory: Callable[[QObject], SamplePlayer] = SamplePlayer,
    ) -> None:
        super().__init__(parent)
        self._api_key = api_key
        self._add_voice = add
        self._player_factory = player_factory
        self._player: SamplePlayer | None = None
        self._playing = False
        self._found: list[FoundVoice] = []
        self._page = 0
        self._query: dict[str, object] = {}
        self._search_call = BackgroundCall(self)
        self._sample_call = BackgroundCall(self)
        self.setWindowTitle(_("Find Fish Audio voices"))
        self.resize(860, 600)

        root = QVBoxLayout(self)
        note = QLabel(
            _(
                "Listening plays the public sample and is free of charge.\nSome voices "
                "imitate famous people or characters. Before you publish or earn money "
                "with a voice, check its terms and those of Fish Audio."
            )
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.text_edit = QLineEdit()
        self.text_edit.setPlaceholderText(_("Name or description (optional)"))
        self.text_edit.returnPressed.connect(self._search)
        self.search_btn = self._button(_("Search"), self._search)
        first = QHBoxLayout()
        first.addWidget(self.text_edit, 1)
        first.addWidget(self.search_btn)
        root.addLayout(first)

        self.language_combo = QComboBox()
        self.language_combo.addItem(_("All languages"), "")
        codes: set[str] = set()
        for option in list_language_options():
            code = option.code.split("-")[0].lower()
            if code not in codes:  # pt-BR and pt-PT are both "pt" there
                codes.add(code)
                self.language_combo.addItem(_(option.label), code)
        self.language_combo.setCurrentIndex(
            max(0, self.language_combo.findData(language_code.split("-")[0].lower()))
        )
        self.gender_combo = QComboBox()
        for label, value in (
            (_("all"), ""),
            (_("Male"), "male"),
            (_("Female"), "female"),
        ):
            self.gender_combo.addItem(label, value)
        self.sort_combo = QComboBox()
        for value, label in SORTS:
            self.sort_combo.addItem(_(label), value)
        self.licensed_cb = QCheckBox(_("Only voices licensed by Fish Audio"))
        explain(
            _("Voices whose rights Fish Audio obtained from the owner of the voice"),
            self.licensed_cb,
        )
        second = QHBoxLayout()
        for label, widget in (
            (_("Language"), self.language_combo),
            (_("Gender"), self.gender_combo),
            (_("Order"), self.sort_combo),
        ):
            second.addWidget(QLabel(label))
            second.addWidget(widget)
        second.addWidget(self.licensed_cb)
        second.addStretch(1)
        root.addLayout(second)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            [_("Name"), _("Gender"), _("Language"), _("Features"), _("Uses")]
        )
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_selected)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.listen_btn = self._button(_("Listen"), self._listen)
        self.add_btn = self._button(_("Add this voice"), self._add)
        self.more_btn = self._button(_("Show more"), self._more)
        buttons = QHBoxLayout()
        buttons.addWidget(self.listen_btn)
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.more_btn)
        buttons.addStretch(1)
        buttons.addWidget(self._button(_("Close"), self.reject))
        root.addLayout(buttons)
        self.more_btn.setEnabled(False)
        self._on_selected()

    def _button(self, text: str, handler: Callable[[], object]) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda *_args: handler())
        return button

    # ----- search -----
    def _search(self) -> None:
        self._stop()
        self._query = {
            "text": self.text_edit.text().strip(),
            "language": self.language_combo.currentData(),
            "gender": self.gender_combo.currentData(),
            "sort_by": self.sort_combo.currentData(),
            "licensed": self.licensed_cb.isChecked(),
        }
        self._found = []
        self._page = 0
        self.table.setRowCount(0)
        self._more()

    def _more(self) -> None:
        # Pages belong to the last search, not to conditions changed since.
        query, page, key = dict(self._query), self._page + 1, self._api_key
        self.search_btn.setEnabled(False)
        self.more_btn.setEnabled(False)
        self.status_label.setText(_("Searching…"))
        self._search_call.start(
            lambda: search_voices(api_key=key, page=page, **query),  # type: ignore[arg-type]
            self._show_page,
        )

    def _show_page(self, result: object) -> None:
        self.search_btn.setEnabled(True)
        if isinstance(result, Exception):
            self.more_btn.setEnabled(self._page > 0)
            self.status_label.setText(str(result) or type(result).__name__)
            return
        voices, has_more = result  # type: ignore[misc]
        self._page += 1
        known = {found.voice.voice_id for found in self._found}
        for found in voices:
            if found.voice.voice_id not in known:
                self._append(found)
        self.more_btn.setEnabled(has_more)
        self.status_label.setText(
            _("{n} voices are shown.").format(n=len(self._found))
            if self._found
            else _("No voices were found. Try fewer conditions.")
        )

    def _append(self, found: FoundVoice) -> None:
        self._found.append(found)
        row = self.table.rowCount()
        self.table.insertRow(row)
        gender = {"male": _("Male"), "female": _("Female")}.get(
            voice_gender(found.voice) or "", "—"
        )
        features = ", ".join(t for t in found.voice.tags if t not in ("male", "female"))
        cells = (
            found.voice.name,
            gender,
            ", ".join(found.languages),
            features,
            f"{found.uses:,}",
        )
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            about = found.about if column == 0 and found.about else text
            # Anyone can write these texts; show markup in them as text.
            item.setToolTip(f"<p>{html.escape(about)}</p>")
            if column == 4:
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                )
            self.table.setItem(row, column, item)

    def _current(self) -> FoundVoice | None:
        rows = self.table.selectionModel().selectedRows()
        return self._found[rows[0].row()] if rows else None

    def _on_selected(self) -> None:
        self._stop()  # the sample of another voice would be misleading
        found = self._current()
        self.add_btn.setEnabled(found is not None)
        self.listen_btn.setEnabled(found is not None and bool(found.sample_url))

    def _add(self) -> None:
        found = self._current()
        if found is None:
            return
        text = (
            _("Added: {name}. Press Save in the previous window to keep it.")
            if self._add_voice(found.voice)
            else _("Already in the list: {name}")
        )
        self.status_label.setText(text.format(name=found.voice.name))

    # ----- samples -----
    def _listen(self) -> None:
        if self._playing:
            self._stop()
            return
        found = self._current()
        if found is None or not self._ensure_player():
            return
        self._set_playing(True)
        url = found.sample_url
        self._sample_call.start(lambda: fetch_sample(url), self._play)

    def _set_playing(self, playing: bool) -> None:
        self._playing = playing
        self.listen_btn.setText(_("Stop") if playing else _("Listen"))

    def _play(self, result: object) -> None:
        if isinstance(result, Path) and self._player is not None:
            self._player.play(result)
            return
        self._on_failed(str(result))

    def _stop(self) -> None:
        self._sample_call.cancel()
        if self._playing:
            self._set_playing(False)
            if self._player is not None:
                self._player.stop()

    def _ensure_player(self) -> bool:
        if self._player is None:
            try:
                player = self._player_factory(self)
            except ImportError as exc:
                self._on_failed(_("Audio playback is not available: {e}").format(e=exc))
                return False
            player.stopped.connect(self._on_stopped)
            player.failed.connect(self._on_failed)
            self._player = player
        problem = self._player.problem()
        if problem:
            self._on_failed(problem)
        return not problem

    def _on_stopped(self) -> None:
        self._set_playing(False)

    def _on_failed(self, message: str) -> None:
        self._set_playing(False)
        self.status_label.setText(message)

    def reject(self) -> None:
        """Close, Esc and the window button all arrive here."""
        self._stop()
        self._search_call.cancel()
        super().reject()
