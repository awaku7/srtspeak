"""Dialog to choose several SRTs with a language and a voice for each."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from srtspeak.core.fish_audio import registered_voices, voice_name
from srtspeak.core.languages import (
    guess_lang_from_filename,
    list_language_options,
    resolve_language_code,
)
from srtspeak.core.voices import list_builtin_voices, voice_label
from srtspeak.gui.tooltips import explain
from srtspeak.i18n import _


@dataclass(frozen=True)
class BuildItem:
    srt_path: Path
    language_code: str  # empty when it is not known yet
    voice_id: str


class _Combo(QComboBox):
    """Scrolling the table must not change a value under the mouse."""

    def wheelEvent(self, event) -> None:
        event.ignore()


def guess_language_code(path: Path) -> str:
    guessed = guess_lang_from_filename(path)
    if not guessed:
        return ""
    try:
        return resolve_language_code(lang=guessed, explicit=None)
    except ValueError:
        return ""


class MultiBuildDialog(QDialog):
    """``items()`` is the choice. *check* returns why it cannot start, or ""."""

    def __init__(
        self,
        items: list[BuildItem],
        voice_id: str,
        folder: Path,
        check: Callable[[list[BuildItem]], str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._voice_id = voice_id
        self._folder = folder
        self._check = check
        self.setWindowTitle(_("Build several languages"))
        self.resize(860, 460)
        root = QVBoxLayout(self)
        note = QLabel(
            _(
                "Creates the audio of all these SRTs one after another. The other "
                "settings, such as speed, base WAV, max cues and dry-run, come from "
                "the Build tab. Voices set for single cues take priority."
            )
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("SRT file"), _("Language"), _("Voice")])
        header = self.table.horizontalHeader()
        for column in range(3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        buttons = QHBoxLayout()
        buttons.addWidget(self._button(_("Add SRTs…"), self._browse))
        remove_btn = self._button(_("Remove selected"), self._remove)
        explain(_("Removes them from this list only; the files stay"), remove_btn)
        buttons.addWidget(remove_btn)
        buttons.addStretch(1)
        self.start_btn = self._button(_("Start"), self._start)
        explain(
            _(
                "To see the total cost first, close this window and tick “Dry-run” on "
                "the Build tab."
            ),
            self.start_btn,
        )
        buttons.addWidget(self.start_btn)
        buttons.addWidget(self._button(_("Close"), self.reject))
        root.addLayout(buttons)
        for item in items:
            self._append(item)
        self._refresh()

    def _button(self, text: str, handler: Callable[[], object]) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda *_args: handler())
        return button

    def _refresh(self) -> None:
        self.start_btn.setEnabled(self.table.rowCount() > 0)

    def _append(self, item: BuildItem) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        name = QTableWidgetItem(item.srt_path.name)
        name.setData(Qt.ItemDataRole.UserRole, str(item.srt_path))
        name.setToolTip(str(item.srt_path))
        self.table.setItem(row, 0, name)

        language = _Combo()
        language.addItem(_("(choose)"), "")
        for option in list_language_options():
            language.addItem(
                _("{name} ({code})").format(name=_(option.label), code=option.code),
                option.code,
            )
        language.setCurrentIndex(max(0, language.findData(item.language_code)))
        self.table.setCellWidget(row, 1, language)

        voice = _Combo()
        voice.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        for option in [*registered_voices(), *list_builtin_voices()]:
            voice.addItem(voice_label(option), option.voice_id)
        if voice.findData(item.voice_id) < 0:
            voice.addItem(voice_name(item.voice_id), item.voice_id)
        voice.setCurrentIndex(voice.findData(item.voice_id))
        self.table.setCellWidget(row, 2, voice)

    def items(self) -> list[BuildItem]:
        return [
            BuildItem(
                Path(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)),
                str(self.table.cellWidget(row, 1).currentData() or ""),
                str(self.table.cellWidget(row, 2).currentData()),
            )
            for row in range(self.table.rowCount())
        ]

    def add_files(self, paths: list[Path]) -> None:
        known = {item.srt_path.resolve() for item in self.items()}
        for path in paths:
            if path.resolve() in known:
                continue
            known.add(path.resolve())
            self._append(BuildItem(path, guess_language_code(path), self._voice_id))
        self._refresh()

    def _browse(self) -> None:
        files, _filter = QFileDialog.getOpenFileNames(
            self,
            _("Add SRTs"),
            str(self._folder),
            _("SRT files (*.srt);;All files (*.*)"),
        )
        if files:
            self._folder = Path(files[0]).parent
            self.add_files([Path(name) for name in files])

    def _remove(self) -> None:
        rows = {index.row() for index in self.table.selectedIndexes()}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)
        self._refresh()

    def _start(self) -> None:
        items = self.items()
        unknown = next((i.srt_path.name for i in items if not i.language_code), None)
        if unknown is not None:
            self.status_label.setText(
                _("Choose the language of {name}.").format(name=unknown)
            )
            return
        problem = self._check(items)
        if problem:
            self.status_label.setText(problem)
            return
        self.accept()
