"""Listening to one cue: same audio and cache as a build, and the button."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from srtspeak.core import cue_preview, ja_yomi, pipeline, tts_xai
from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.cue_preview import CuePreview, make_cue_preview
from srtspeak.core.models import BuildConfig
from srtspeak.core.speech_profiles import CueSpeechProfile, save_speech_profiles
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.util import wav_duration_ms
from test_fish_audio import MINE, FakeServer, StrictServer, _wav


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(tts_xai, "_urlopen", fake)
    return fake


def _config(tmp_path: Path, cues: list[Cue], **changes: Any) -> BuildConfig:
    srt = tmp_path / "in.srt"
    srt.write_text(format_srt(cues), encoding="utf-8")
    options = {
        "srt_path": srt,
        "lang": "ja",
        "language_code": "ja",
        "out_dir": tmp_path / "out",
        "work_dir": tmp_path / "work",
        "voice_id": "leo",
    }
    return BuildConfig(**{**options, **changes})


def _make(config: BuildConfig, cue: Cue, profile: Any = None, **kw: Any) -> CuePreview:
    return make_cue_preview(config, cue, profile, api_key="x", fish_api_key="f", **kw)


def test_build_reuses_the_preview(
    server: FakeServer, tmp_path: Path, monkeypatch
) -> None:
    asked: list[str] = []

    def convert(cues: Any, _key: str) -> Any:
        asked.extend(cue.text for cue in cues)
        return [Cue(c.index, c.start_ms, c.end_ms, "かんじ") for c in cues]

    monkeypatch.setattr(ja_yomi, "convert_cues_batch", convert)
    cues = [Cue(1, 0, 1000, "漢字 (^_^)"), Cue(2, 1000, 2000, "海")]
    readings = tmp_path / "readings.json"
    readings.write_text('{"ja": {"海": "うみ"}}', encoding="utf-8")
    profiles = {
        1: CueSpeechProfile(style="soft", speed=1.2),
        2: CueSpeechProfile(voice_id=MINE, tts_text="<i>海</i>だ[pause]"),
    }
    config = _config(tmp_path, cues, readings_path=readings, no_cache=False)
    save_speech_profiles(config.srt_path, profiles)
    for cue in cues:
        assert _make(config, cue, profiles[cue.index]).path.is_file()
        _make(config, cue, profiles[cue.index])  # again: from the cache
    assert [json.loads(r.data)["text"] for r in server.requests] == [
        "<soft>かんじ</soft>",
        "うみだ[break]",
    ]
    assert asked == ["漢字 (^_^)"]
    report = pipeline.run_build(config, api_key="x", fish_api_key="f")
    assert report["status"] == "ok"
    assert len(server.requests) == 2
    assert len(asked) == 1


def test_long_speech_is_played_as_fast_as_in_a_build(
    server: FakeServer, tmp_path: Path
) -> None:
    server.answers["https://api.x.ai/v1/tts"] = _wav(1.5)
    config = _config(tmp_path, [Cue(1, 0, 1000, "あ")])
    result = _make(config, Cue(1, 0, 1000, "あ"))
    assert result.speedup == pytest.approx(1.5, abs=0.01)
    assert wav_duration_ms(result.path) == pytest.approx(1000, abs=12)
    fits = _make(config, Cue(1, 0, 3000, "あ"))
    assert fits.speedup == 1.0
    assert wav_duration_ms(fits.path) == pytest.approx(1500, abs=2)
    assert len(server.requests) == 1  # another time needs no new speech
    assert not list((tmp_path / "work").rglob("tmp*"))


def test_no_cache_does_not_make_listening_cost_again(
    server: FakeServer, tmp_path: Path
) -> None:
    config = _config(tmp_path, [Cue(1, 0, 1000, "あ")], no_cache=True)
    first = _make(config, Cue(1, 0, 1000, "あ"))
    assert _make(config, Cue(1, 0, 1000, "あ")).path == first.path
    assert len(server.requests) == 1


def test_two_requests_for_one_cue_are_paid_once(
    server: FakeServer, tmp_path: Path
) -> None:
    config = _config(tmp_path, [Cue(1, 0, 1000, "あ")])
    threads = [
        threading.Thread(target=_make, args=(config, Cue(1, 0, 1000, "あ")))
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(server.requests) == 1


def test_cancelled_or_without_key_is_not_paid(
    server: FakeServer, tmp_path: Path
) -> None:
    config = _config(tmp_path, [Cue(1, 0, 1000, "あ")])
    token = CancellationToken()
    token.cancel()
    with pytest.raises(BuildCancelled):
        _make(config, Cue(1, 0, 1000, "あ"), cancel_token=token)
    with pytest.raises(ValueError, match="XAI_API_KEY is not set"):
        make_cue_preview(
            config, Cue(1, 0, 1000, "あ"), None, api_key="", fish_api_key="f"
        )
    assert server.requests == []


def test_symbols_are_reported_as_silent(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tts_xai, "_urlopen", StrictServer())
    config = _config(tmp_path, [Cue(1, 0, 1000, "♪")], voice_id=MINE)
    assert _make(config, Cue(1, 0, 1000, "♪")).silent is True


# ----- editor -----------------------------------------------------------------


@pytest.fixture
def editor(tmp_path: Path, monkeypatch):  # type: ignore[no-untyped-def]
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui import srt_editor

    monkeypatch.chdir(tmp_path)
    app = QApplication.instance() or QApplication([])

    class Player(QObject):
        stopped = Signal()
        failed = Signal(str)

        def __init__(self, parent: QObject) -> None:
            super().__init__(parent)
            self.played: list[Path] = []

        def problem(self) -> str:
            return ""

        def play(self, path: Path) -> None:
            self.played.append(path)

        def stop(self) -> None:
            self.stopped.emit()

    asked: list[tuple[Cue, CueSpeechProfile]] = []
    result = CuePreview(tmp_path / "a.wav", 2400, 2000)

    def make(cue: Cue, profile: CueSpeechProfile) -> Any:
        asked.append((cue, profile))
        return lambda _token: result

    path = tmp_path / "a.srt"
    cues = [Cue(1, 0, 1500, "一"), Cue(2, 1000, 3000, "二"), Cue(3, 3000, 4000, "三")]
    path.write_text(format_srt(cues), encoding="utf-8")
    window = srt_editor.SrtEditorDialog(path, cues, {}, make_preview=make)
    window.listen_btn._player_factory = Player
    window.asked = asked

    def wait(condition: Any) -> None:
        deadline = time.monotonic() + 5
        while not condition():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    window.wait = wait
    yield window
    window._saved_rows = window._snapshot()
    window._profiles_unsaved = False
    window.close()


def test_editor_plays_unsaved_changes(editor) -> None:
    editor.cue_list.setCurrentRow(1)
    editor.caption_edit.setPlainText("<b>新しい</b>")
    editor.style_combo.setCurrentIndex(editor.style_combo.findData("soft"))
    editor.listen_btn.click()
    assert editor.listen_btn.text() == "Cancel"
    editor.wait(lambda: editor.listen_btn.text() == "Stop")
    cue, profile = editor.asked[0]
    assert (cue.text, profile.style) == ("新しい", "soft")
    # The build starts it when the first cue has ended.
    assert (cue.start_ms, cue.end_ms) == (1500, 3000)
    assert "1.20×" in editor.status_label.text()
    editor.listen_btn._player.stopped.emit()
    assert editor.listen_btn.text() == "Listen to this cue"


def test_another_cue_stops_the_audio(editor) -> None:
    editor.listen_btn.click()
    editor.cue_list.setCurrentRow(2)  # while it is being made
    assert editor.listen_btn.text() == "Listen to this cue"
    end = time.monotonic() + 0.3
    editor.wait(lambda: time.monotonic() > end)
    assert editor.listen_btn._player.played == []
    assert editor.status_label.text().startswith("Cue 3")


def test_wrong_input_is_explained_without_a_request(editor) -> None:
    editor.end_edit.setText("x")
    editor.listen_btn.click()
    assert "end time" in editor.status_label.text()
    editor.end_edit.setText("00:00:01,000")
    editor.caption_edit.setPlainText("")
    editor.listen_btn.click()
    assert "empty" in editor.status_label.text()
    assert editor.asked == []


def test_module_uses_the_build_steps() -> None:
    # A renamed build step must not silently leave a copy here.
    for name in ("_cue_tts_settings", "_tts_cache_key", "_synthesize_cue"):
        assert getattr(cue_preview, name) is getattr(pipeline, name)


def test_build_waits_for_a_pending_preview(tmp_path: Path, monkeypatch) -> None:
    asked, answer = threading.Event(), threading.Event()

    class SlowServer(FakeServer):
        def __call__(self, request: Any, *, timeout: float) -> Any:
            asked.set()
            assert answer.wait(5)
            return super().__call__(request, timeout=timeout)

    slow = SlowServer()
    monkeypatch.setattr(tts_xai, "_urlopen", slow)
    cue = Cue(1, 0, 1000, "あ")
    config = _config(tmp_path, [cue])
    preview = threading.Thread(target=_make, args=(config, cue))
    preview.start()
    assert asked.wait(5)

    # Cancelling works while the build is waiting.
    token = CancellationToken()
    threading.Timer(0.2, token.cancel).start()
    with pytest.raises(BuildCancelled):
        pipeline.run_build(config, api_key="x", cancel_token=token)

    threading.Timer(0.3, answer.set).start()
    report = pipeline.run_build(config, api_key="x")
    preview.join()
    assert report["status"] == "ok"
    assert len(slow.requests) == 1
