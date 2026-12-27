"""Dialog to register how words are read aloud in one language."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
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

from srtspeak.core.readings import (
    Readings,
    ReadingsError,
    check_entries,
    save_readings,
)
from srtspeak.i18n import _


class ReadingsDialog(QDialog):
    """Edit the entries of one language; the other languages stay unchanged."""

    def __init__(
        self,
        path: Path,
        readings: Readings,
        language_code: str,
        language_name: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._path = path
        self._readings = readings
        self._code = language_code
        self.setWindowTitle(_("Readings — {language}").format(language=language_name))
        self.resize(560, 480)

        root = QVBoxLayout(self)
        note = QLabel(
            _(
                "These words are read aloud as you write here. Subtitles stay as "
                "they are.\nA short word can also match inside a longer one, so "
                "register the longer word too if it is read differently."
            )
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([_("Word in the subtitles"), _("Reading")])
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for word, reading in readings.get(language_code, {}).items():
            self._append(word, reading)
        root.addWidget(self.table, 1)
        self._saved = self._rows()

        buttons = QHBoxLayout()
        buttons.addWidget(self._button(_("Add"), self._add))
        buttons.addWidget(self._button(_("Delete selected"), self._delete))
        buttons.addStretch(1)
        buttons.addWidget(self._button(_("Save"), self._save))
        buttons.addWidget(self._button(_("Close"), self.reject))
        root.addLayout(buttons)
        if self.table.rowCount() == 0:
            self._append("", "")

    def _button(self, text: str, handler) -> QPushButton:  # type: ignore[no-untyped-def]
        button = QPushButton(text)
        button.setAutoDefault(False)  # Enter only finishes the cell
        button.clicked.connect(lambda *_args: handler())
        return button

    def _append(self, word: str, reading: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(word))
        self.table.setItem(row, 1, QTableWidgetItem(reading))

    def _rows(self) -> list[tuple[str, str]]:
        """Return the filled rows, including the cell that is being edited."""
        for editor in self.table.viewport().findChildren(QLineEdit):
            self.table.commitData(editor)
        rows = []
        for row in range(self.table.rowCount()):
            items = (self.table.item(row, 0), self.table.item(row, 1))
            word, reading = (i.text().strip() if i else "" for i in items)
            if word or reading:
                rows.append((word, reading))
        return rows

    def _add(self) -> None:
        self._append("", "")
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def _delete(self) -> None:
        rows = {index.row() for index in self.table.selectedIndexes()}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)

    def _save(self) -> bool:
        rows = self._rows()
        entries: dict[str, str] = {}
        try:
            for word, reading in rows:
                if word in entries:
                    raise ReadingsError(
                        _("The word is registered twice: {word}").format(word=word)
                    )
                entries[word] = reading
            entries = check_entries(entries)
            updated = {**self._readings, self._code: entries}
            save_readings(self._path, updated)
        except ReadingsError as exc:
            QMessageBox.warning(self, _("Cannot save the readings"), str(exc))
            return False
        except OSError as exc:
            QMessageBox.critical(self, _("Cannot save the readings"), str(exc))
            return False
        self._readings = updated
        self._saved = rows
        self.accept()
        return True

    def reject(self) -> None:
        """Close, Esc and the window button all arrive here."""
        if self._rows() != self._saved:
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
        super().reject()
