"""Short explanations that appear when the mouse rests on an item."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QLabel, QWidget


def tip_html(text: str) -> str:
    """Return *text* as markup, because Qt does not wrap plain tooltips."""
    return f"<p>{escape(text)}</p>".replace("\n", "<br>")


def explain(text: str, *widgets: QWidget) -> None:
    """Show *text* on the widgets, also on the label in front of a form field."""
    for widget in widgets:
        widget.setToolTip(tip_html(text))


def explain_rows(form: QFormLayout, *rows: tuple[QWidget, str]) -> None:
    """Explain rows of a form, each named by one widget in it.

    The text appears on the label and on every part of the row that has no
    explanation of its own: Qt asks the parent when a widget has none.
    """
    for widget, text in rows:
        for number in range(form.rowCount()):
            item = form.itemAt(number, QFormLayout.ItemRole.FieldRole)
            field = item.widget() if item is not None else None
            if field is not None and (field is widget or field.isAncestorOf(widget)):
                break
        else:
            raise ValueError(f"{widget!r} is not in the form")
        parts = [field, widget]
        label = form.labelForField(field)
        if isinstance(label, QLabel) and label.text():
            label.setCursor(Qt.CursorShape.WhatsThisCursor)
            parts.append(label)
        explain(text, *(part for part in parts if not part.toolTip()))
