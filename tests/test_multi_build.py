"""Building several languages in one go: the loop, the dialog and the window."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from test_fish_audio import _PYTHONPATH, MINE, FakeServer

from srtspeak.core import multi_build, tts_xai
from srtspeak.core.cancel import CancellationToken
from srtspeak.core.ffmpeg_resolve import FFmpegNotFoundError
from srtspeak.core.models import BuildConfig
from srtspeak.core.multi_build import run_builds
from srtspeak.core.srt_parser import Cue, format_srt


def _config(tmp_path: Path, lang: str, **changes: Any) -> BuildConfig:
    srt = tmp_path / f"talk_{lang}.srt"
    srt.write_text(format_srt([Cue(1, 0, 1000, f"text {lang}")]), encoding="utf-8")
    options = {
        "srt_path": srt,
        "lang": lang,
        "language_code": lang,
        "out_dir": tmp_path / "out" / lang,
        "work_dir": tmp_path / "work",
        "voice_id": "leo",
    }
    return BuildConfig(**{**options, **changes})


def _run(configs: list[BuildConfig], **options: Any) -> dict[str, Any]:
    return run_builds(configs, api_key="x", fish_api_key="f", **options)


def test_each_srt_has_its_language_and_voice(tmp_path: Path, monkeypatch) -> None:
    server = FakeServer()
    monkeypatch.setattr(tts_xai, "_urlopen", server)
    percents: list[float] = []
    configs = [_config(tmp_path, "en"), _config(tmp_path, "es", voice_id=MINE)]
    report = _run(configs, progress_cb=lambda event: percents.append(event.percent))
    assert report["status"] == "ok"
    assert [Path(b["report"]["track_path"]).is_file() for b in report["builds"]] == [
        True,
        True,
    ]
    assert [r.host for r in server.requests] == ["api.x.ai", "api.fish.audio"]
    assert percents == sorted(percents)
    assert 45 < percents[len(percents) // 2] < 60
    assert percents[-1] == 100


def test_a_failure_does_not_stop_the_others(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tts_xai, "_urlopen", FakeServer())
    configs = [_config(tmp_path, lang) for lang in ("en", "es", "fr")]
    configs[1].srt_path.write_text("broken", encoding="utf-8")
    report = _run(configs)
    assert report["status"] == "partial"
    assert [b["status"] for b in report["builds"]] == ["ok", "error", "ok"]
    assert report["builds"][1]["error"]
    assert _run(configs[1:2])["status"] == "error"


def test_cancel_leaves_the_rest_unstarted(tmp_path: Path, monkeypatch) -> None:
    token = CancellationToken()

    class CancellingServer(FakeServer):
        def __call__(self, request: Any, *, timeout: float) -> Any:
            token.cancel()
            return super().__call__(request, timeout=timeout)

    server = CancellingServer()
    monkeypatch.setattr(tts_xai, "_urlopen", server)
    configs = [_config(tmp_path, lang) for lang in ("en", "es")]
    report = _run(configs, cancel_token=token)
    assert report["status"] == "cancelled"
    assert [b["status"] for b in report["builds"]] == ["cancelled", "skipped"]
    assert len(server.requests) == 1


def test_missing_ffmpeg_stops_at_once(tmp_path: Path, monkeypatch) -> None:
    class Service:
        def __init__(self, *_args: Any, **_options: Any) -> None:
            pass

        def run(self) -> None:
            raise FFmpegNotFoundError("no ffmpeg")

    monkeypatch.setattr(multi_build, "BuildService", Service)
    report = _run([_config(tmp_path, lang) for lang in ("en", "es")])
    assert [b["status"] for b in report["builds"]] == ["error", "skipped"]
    assert report["status"] == "error"


def test_dry_run_costs_nothing(tmp_path: Path) -> None:
    configs = [_config(tmp_path, lang, dry_run=True) for lang in ("en", "es")]
    report = _run(configs)
    assert report["status"] == "dry_run"
    assert all(b["report"]["estimated_cost_usd"] > 0 for b in report["builds"])


# ----- GUI --------------------------------------------------------------------


def test_dialog(tmp_path: Path, monkeypatch) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.chdir(tmp_path)
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui.multi_build_dialog import BuildItem, MultiBuildDialog

    _app = QApplication.instance() or QApplication([])
    problems = ["first problem", ""]
    checked: list[list[BuildItem]] = []

    def check(items: list[BuildItem]) -> str:
        checked.append(items)
        return problems.pop(0)

    window = MultiBuildDialog([], "leo", tmp_path, check)
    assert not window.start_btn.isEnabled()
    names = ["talk_ja_en.srt", "talk_ja_pt-PT.srt", "movie.srt", "talk_ja_en.srt"]
    window.add_files([tmp_path / name for name in names])
    assert [(i.language_code, i.voice_id) for i in window.items()] == [
        ("en", "leo"),
        ("pt-PT", "leo"),
        ("", "leo"),
    ]
    window.start_btn.click()
    assert "movie.srt" in window.status_label.text()
    assert checked == []
    combo = window.table.cellWidget(2, 1)
    combo.setCurrentIndex(combo.findData("fr"))
    voice = window.table.cellWidget(0, 2)
    voice.setCurrentIndex(voice.findData("eve"))
    window.start_btn.click()
    assert window.status_label.text() == "first problem"
    assert window.result() == 0
    window.table.selectRow(1)
    window._remove()
    window.start_btn.click()
    assert window.result() == 1
    assert [(i.language_code, i.voice_id) for i in checked[-1]] == [
        ("en", "eve"),
        ("fr", "leo"),
    ]


def test_window_builds_all_and_shows_the_result(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    for lang in ("en", "es"):
        _config(tmp_path, lang)
    (tmp_path / "bad_fr.srt").write_text("broken", encoding="utf-8")
    script = f"""
import json, os, sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
import srtspeak.gui.app as app_module
import srtspeak.core.secrets as secrets_module
from srtspeak.core import tts_xai
from test_fish_audio import FakeServer
server = FakeServer()
tts_xai._urlopen = server
secrets_module.resolve_fish_api_key = lambda session_key=None: session_key
def run():
    app = QApplication.instance()
    w = next(x for x in app.topLevelWidgets() if isinstance(x, QMainWindow))
    out = {{}}
    def drive(dialog):
        dialog.table.setRowCount(0)
        dialog.add_files([Path("talk_en.srt"), Path("bad_fr.srt")])
        dialog._start()
        out["bad"] = dialog.status_label.text()
        dialog.table.selectRow(1)
        dialog._remove()
        dialog.add_files([Path("talk_es.srt")])
        voice = dialog.table.cellWidget(1, 2)
        voice.addItem("mine", "{MINE}")
        voice.setCurrentIndex(voice.findData("{MINE}"))
        dialog._start()
        out["no key"] = dialog.status_label.text()
        w._fish_session_key = "f"
        w._current_api_key = lambda: "x"
        dialog._start()
        return dialog.result()
    QDialog.exec = drive
    w._start_multi_build()
    end = time.monotonic() + 30
    while not w._result_boxes and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    out["text"] = w._result_boxes[0].text()
    out["label"] = w.label.text()
    out["hosts"] = [r.host for r in server.requests]
    out["kept"] = len(w._multi_items)
    print(json.dumps(out))
    sys.stdout.flush()
    os._exit(0)
QApplication.exec = staticmethod(run)
app_module.main()
"""
    env = {
        **{k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")},
        "QT_QPA_PLATFORM": "offscreen",
        "SRTSPEAK_LOCALE": "en",
        "PYTHONPATH": os.pathsep.join([_PYTHONPATH, str(Path(__file__).parent)]),
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.stdout, result.stderr
    out = json.loads(result.stdout.splitlines()[-1])
    assert out["bad"].startswith("bad_fr.srt: ")
    assert "Fish Audio voices" in out["no key"]
    assert out["hosts"] == ["api.x.ai", "api.fish.audio"]
    assert "Finished 2 of 2 SRTs" in out["label"]
    assert out["text"].count("Open folder") == 2
    assert out["kept"] == 2
