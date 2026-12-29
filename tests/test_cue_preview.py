"""Listening to one cue: same audio and cache as a build, and the button."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_fish_audio import MINE, FakeServer, StrictServer, _wav

from srtspeak.core import cue_preview, ja_yomi, pipeline, tts_xai
from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.cue_preview import (
    CuePreview,
    SpeechEstimate,
    estimate_speech,
    make_cue_preview,
)
from srtspeak.core.models import BuildConfig
from srtspeak.core.speech_profiles import CueSpeechProfile, save_speech_profiles
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.util import wav_duration_ms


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


# ----- pace -------------------------------------------------------------------


def test_estimate_from_the_text(server: FakeServer, tmp_path: Path) -> None:
    config = _config(tmp_path, [Cue(1, 0, 1000, "あ")], lang="en", language_code="en")
    text = "sixteen letters!" * 3  # three seconds
    cue = Cue(1, 0, 2000, text)
    plain, slower, spoken, tags = estimate_speech(
        config,
        [
            (cue, CueSpeechProfile()),
            (cue, CueSpeechProfile(speed=0.75)),
            (cue, CueSpeechProfile(tts_text="ok")),
            (replace(cue, text="[pause]ok (^_^)"), CueSpeechProfile(style="loud")),
        ],
    )
    assert plain.seconds == pytest.approx(3.0)
    assert plain.ratio == pytest.approx(1.5)
    assert plain.too_fast and not plain.measured
    assert slower.seconds == pytest.approx(4.0)
    assert spoken.seconds == pytest.approx(2 / 16)
    assert tags.seconds == pytest.approx(2 / 16)
    assert not spoken.too_fast
    assert server.requests == []


def test_estimate_uses_speech_that_exists(
    server: FakeServer, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        ja_yomi,
        "convert_cues_batch",
        lambda cues, _key: [replace(cue, text="うみ") for cue in cues],
    )
    server.answers["https://api.x.ai/v1/tts"] = _wav(1.5, streamed=True)
    config = _config(tmp_path, [Cue(1, 0, 1000, "海")])
    items = [
        (Cue(7, 0, 1000, "海"), CueSpeechProfile()),
        (Cue(7, 0, 1000, "海"), CueSpeechProfile(voice_id=MINE)),
        (Cue(7, 0, 1000, "山"), CueSpeechProfile()),
    ]
    assert not any(e.measured for e in estimate_speech(config, items))
    for cue, profile in items[:2]:
        _make(config, cue, profile)
    asked = len(server.requests)
    grok, fish, unknown = estimate_speech(config, items)
    assert grok.measured and fish.measured and not unknown.measured
    assert grok.seconds == pytest.approx(1.5, abs=0.01)
    assert grok.too_fast
    assert fish.seconds == pytest.approx(0.5, abs=0.01)
    assert len(server.requests) == asked


@pytest.fixture
def paced(tmp_path: Path):  # type: ignore[no-untyped-def]
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui.srt_editor import SrtEditorDialog

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "a.srt"
    cues = [Cue(n + 1, n * 1000, n * 1000 + 1000, "a" * (n + 1)) for n in range(3)]
    path.write_text(format_srt(cues), encoding="utf-8")

    def estimate(items: Any) -> list[SpeechEstimate]:
        # One letter takes one second.
        return [SpeechEstimate(len(c.text), c.window_ms, False) for c, _p in items]

    window = SrtEditorDialog(path, cues, {}, estimate=estimate)
    window.app = app
    yield window
    window._saved_rows = window._snapshot()
    window.close()


def _marks(window: Any) -> list[bool]:
    return [
        "⚠" in window.cue_list.item(n).text() for n in range(window.cue_list.count())
    ]


def test_editor_marks_fast_cues(paced) -> None:
    assert _marks(paced) == [False, True, True]
    assert "about 1.0 s / cue 1.0 s" in paced.pace_label.text()
    assert not paced._has_unsaved_changes()
    texts = [text for text, _match in paced._match_choices]
    assert texts[1] == "Likely too fast (2)"
    paced._select_matching(1)
    assert paced._selected_rows() == [1, 2]
    assert "too fast (2.0×)" in paced.pace_label.text()


def test_editor_updates_marks_while_typing(paced) -> None:
    paced.caption_edit.setPlainText("aaaa")
    end = time.monotonic() + 5
    while not _marks(paced)[0]:
        assert time.monotonic() < end
        paced.app.processEvents()
        time.sleep(0.005)
    # A later end leaves the next cue less time, because a build shifts it.
    paced.caption_edit.setPlainText("a")
    paced.end_edit.setText("00:00:01,500")
    paced._store_current()
    assert "⚠4.0×" in paced.cue_list.item(1).text()
    # Unfinished input has no mark and does not disturb the others.
    paced.end_edit.setText("00:")
    paced._store_current()
    assert _marks(paced) == [False, True, True]
    assert paced.pace_label.text() == ""


def test_marks_follow_added_and_deleted_cues(paced) -> None:
    paced._add_cue()
    assert _marks(paced) == [False, False, True, True]
    paced._delete_cues()
    paced.cue_list.setCurrentRow(1)
    paced._delete_cues()
    assert _marks(paced) == [False, True]


@pytest.mark.parametrize(("model", "requests"), [("s3-pro-free", 1), ("s3-pro", 2)])
def test_speed_of_the_free_model_needs_no_new_request(
    server: FakeServer, tmp_path: Path, model: str, requests: int
) -> None:
    cue = Cue(1, 0, 1000, "海")
    config = _config(tmp_path, [cue], voice_id=MINE, fish_model=model)
    normal = _make(config, cue)
    fast = _make(config, cue, CueSpeechProfile(speed=1.25))
    assert len(server.requests) == requests
    assert fast.path != normal.path
    (estimate,) = estimate_speech(config, [(cue, CueSpeechProfile(speed=1.25))])
    assert estimate.measured
    assert estimate.seconds * 1000 == pytest.approx(fast.duration_ms, abs=15)
    if model == "s3-pro-free":
        assert fast.duration_ms == pytest.approx(400, abs=15)
