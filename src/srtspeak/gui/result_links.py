"""Make the file paths of a result message clickable."""

from __future__ import annotations

import html
from collections.abc import Iterator
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QMessageBox

from srtspeak.i18n import _

_PATH_KEYS = ("path", "track_path", "report_path", "output_path")


def result_files(report: object) -> Iterator[str]:
    """Yield the paths of files that a job reports, as they are written there."""
    if isinstance(report, dict):
        for key, value in report.items():
            if key in _PATH_KEYS and isinstance(value, str) and value:
                yield value
                if key == "track_path":
                    yield str(Path(value).with_name("report.json"))
            elif key == "out_dir" and isinstance(value, str) and value:
                yield str(Path(value) / "report.json")
            else:
                yield from result_files(value)
    elif isinstance(report, list):
        for item in report:
            yield from result_files(item)


def _link(target: Path, text: str) -> str:
    url = QUrl.fromLocalFile(str(target.resolve())).toString(
        QUrl.ComponentFormattingOption.FullyEncoded
    )
    return f'<a href="{html.escape(url)}">{html.escape(text)}</a>'


def link_files(text: str, report: object) -> str:
    """Return *text* as HTML with links to the existing files of *report*."""
    files = sorted({f for f in result_files(report) if Path(f).is_file()}, key=len)
    lines = []
    for line in text.split("\n"):
        # A path always ends its line.
        name = next((f for f in reversed(files) if line.endswith(f)), None)
        if name is None:
            lines.append(html.escape(line))
            continue
        folder = _link(Path(name).resolve().parent, _("Open folder"))
        before = html.escape(line[: -len(name)])
        lines.append(f"{before}{_link(Path(name), name)}  [{folder}]")
    return f'<div style="white-space: pre-wrap">{"<br>".join(lines)}</div>'


def open_link(url: str) -> None:
    """Open a file or folder; show the folder when no app opens the file."""
    target = QUrl(url)
    if QDesktopServices.openUrl(target):
        return
    folder = Path(target.toLocalFile()).parent
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def set_linked_text(box: QMessageBox, text: str, report: object) -> None:
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText(link_files(text, report))
    box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
    label = box.findChild(QLabel, "qt_msgbox_label")
    if label is not None:
        label.setOpenExternalLinks(False)
        label.linkActivated.connect(open_link)
