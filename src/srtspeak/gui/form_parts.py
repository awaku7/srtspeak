"""Parts of the main window's forms: rows, rarely used settings, wheel guard."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from srtspeak.i18n import _


def field_row(*widgets: QWidget, stretch: int = 0) -> QWidget:
    """Put widgets side by side; the one at *stretch* gets the free space."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    for number, widget in enumerate(widgets):
        row.addWidget(widget, 1 if number == stretch else 0)
    wrap = QWidget()
    wrap.setLayout(row)
    return wrap


def align_labels(*forms: QFormLayout) -> None:
    """Start the fields of separate forms at the same position."""
    labels = []
    for form in forms:
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is not None and isinstance(item.widget(), QLabel):
                labels.append(item.widget())
    width = max((label.sizeHint().width() for label in labels), default=0)
    for label in labels:
        label.setMinimumWidth(width)


class WheelGuard(QObject):
    """Let the wheel scroll the page instead of changing the value below it."""

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel:
            event.ignore()  # goes on to the scroll area
            return True
        return False

    def protect(self, page: QWidget) -> None:
        for kind in (QComboBox, QAbstractSpinBox):
            for widget in page.findChildren(kind):
                widget.installEventFilter(self)


class Page(QScrollArea):
    """A tab that scrolls when the window is too low for it."""

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.setWidget(self.body)
        # The colour of the tab, not that of a list.
        self.viewport().setAutoFillBackground(False)
        self.body.setAutoFillBackground(False)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """Never narrower than the content: it only scrolls up and down."""
        bar = self.verticalScrollBar().sizeHint().width()
        return QSize(self.body.minimumSizeHint().width() + bar, 200)


def _reader(widget: QWidget) -> tuple[Callable[[], Any], Any]:
    """Return how to read the value of a field and its signal for changes."""
    if isinstance(widget, QCheckBox):
        return widget.isChecked, widget.toggled
    if isinstance(widget, QComboBox):
        return widget.currentIndex, widget.currentIndexChanged
    if isinstance(widget, QLineEdit):
        return lambda: widget.text().strip(), widget.textChanged
    if isinstance(widget, (QSpinBox, QDoubleSpinBox)):
        return widget.value, widget.valueChanged
    raise TypeError(type(widget).__name__)


class DetailsSection(QWidget):
    """Rarely used settings that are hidden until asked for.

    The heading names those that differ from their initial value, so that a hidden
    setting never changes the result unnoticed.
    """

    toggled = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._watched: list[tuple[str, Callable[[], Any], Any]] = []
        self.button = QToolButton()
        self.button.setCheckable(True)
        self.button.setAutoRaise(True)
        self.button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button.toggled.connect(self._show)
        self._changed = QLabel("")
        self._changed.setTextFormat(Qt.TextFormat.PlainText)
        self._changed.setWordWrap(True)
        self._content = QWidget()
        self.form = QFormLayout(self._content)
        self.form.setContentsMargins(0, 0, 0, 0)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.addWidget(field_row(self.button, self._changed, stretch=1))
        layout.addWidget(self._content)
        self.button.setText(_("More settings"))
        self._show(False)

    def add(
        self,
        label: str,
        field: QWidget,
        *,
        watch: QWidget | None = None,
        name: str = "",
    ) -> None:
        """Add a row; the value that *watch* has now counts as the initial one."""
        self.form.addRow(label, field)
        read, changed = _reader(watch or field)
        self._watched.append((name or label, read, read()))
        changed.connect(self._refresh)

    def is_open(self) -> bool:
        return self.button.isChecked()

    def set_open(self, is_open: bool) -> None:
        self.button.setChecked(is_open)

    def changed_names(self) -> list[str]:
        return [name for name, read, initial in self._watched if read() != initial]

    def _show(self, is_open: bool) -> None:
        self._content.setVisible(is_open)
        self.button.setArrowType(
            Qt.ArrowType.DownArrow if is_open else Qt.ArrowType.RightArrow
        )
        self.toggled.emit(is_open)

    def _refresh(self, *_args: object) -> None:
        names = self.changed_names()
        self._changed.setText(
            _("Changed: {names}").format(names=", ".join(names)) if names else ""
        )
