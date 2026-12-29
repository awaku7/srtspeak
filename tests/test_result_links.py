"""Files in the result window can be opened with a click."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from srtspeak.gui import result_links


def _targets(html: str) -> list[Path]:
    urls = re.findall(r'href="([^"]*)"', html)
    return [Path(QUrl(u.replace("&amp;", "&")).toLocalFile()) for u in urls]


def test_existing_files_become_links(tmp_path: Path) -> None:
    weird = (
        "変な ホテル & <1> #2 100%" if os.name != "nt" else "変な ホテル & 1 #2 100%"
    )
    folder = tmp_path / weird
    folder.mkdir()
    track, report = folder / "a_ja.wav", folder / "report.json"
    track.touch()
    report.touch()
    text = f"Track:\n{track}\nReport:\n{report}\n1 < 2"
    html = result_links.link_files(text, {"track_path": str(track)})
    assert _targets(html) == [track, folder, report, folder]
    assert "1 &lt; 2" in html
    if os.name != "nt":
        assert "<1>" not in html


def test_missing_and_unknown_files_stay_text(tmp_path: Path) -> None:
    gone, other = tmp_path / "gone.wav", tmp_path / "other.wav"
    other.touch()
    text = f"{gone}\n{other}"
    assert _targets(result_links.link_files(text, {"track_path": str(gone)})) == []


def test_translations_and_dry_runs(tmp_path: Path) -> None:
    en, fr = tmp_path / "a_en.srt", tmp_path / "a_fr.srt"
    report = tmp_path / "report.json"
    for path in (en, fr, report):
        path.touch()
    payload = {
        "out_dir": str(tmp_path),
        "targets": {
            "en": {"path": str(en)},
            "fr": {"path": str(fr)},
            "de": {"path": None},
        },
    }
    text = f"✓ en: {en}\n✓ fr: {fr}\nReport:\n{report}"
    links = _targets(result_links.link_files(text, payload))
    assert links == [en, tmp_path, fr, tmp_path, report, tmp_path]


def test_click_opens_the_file_or_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "a b.json"
    path.touch()
    opened: list[Path] = []

    def open_url(url: QUrl) -> bool:
        opened.append(Path(url.toLocalFile()))
        return opened[-1].is_dir()  # no app for the file

    monkeypatch.setattr(result_links.QDesktopServices, "openUrl", open_url)
    box = QMessageBox()
    result_links.set_linked_text(box, f"Report:\n{path}", {"path": str(path)})
    label = box.findChild(QLabel, "qt_msgbox_label")
    label.linkActivated.emit(re.findall(r'href="([^"]*)"', box.text())[0])
    app.processEvents()
    assert opened == [path, tmp_path]
