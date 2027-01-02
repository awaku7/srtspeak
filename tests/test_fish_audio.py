"""Fish Audio voices: requests, registered voices, mixed builds, CLI and GUI."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from srtspeak import cli
from srtspeak.core import fish_audio, ja_yomi, pipeline, tts_xai, voice_preview
from srtspeak.core.fish_audio import (
    FishVoicesError,
    fetch_my_voices,
    fetch_sample,
    fetch_voice,
    find_voice_id,
    load_fish_voices,
    save_fish_voices,
    search_voices,
    synthesize_fish_to_file,
    to_fish_text,
)
from srtspeak.core.models import BuildConfig
from srtspeak.core.speech_profiles import CueSpeechProfile, save_speech_profiles
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.tts_xai import TtsError
from srtspeak.core.util import wav_duration_ms
from srtspeak.core.voices import VoiceOption, voice_label

_PYTHONPATH = os.pathsep.join(str(Path(p).resolve()) for p in sys.path if p)

HEX = "802e3bc2b27e49c2995d23ef70e6ac89"
MINE = f"fish:{HEX}"
OTHER = "fish:" + "a" * 32


def _wav(seconds: float = 0.5, *, streamed: bool = False) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(44_100)
        out.writeframes(b"\x01\x00" * int(44_100 * seconds))
    data = bytearray(buffer.getvalue())
    if streamed:
        data[4:8] = data[40:44] = b"\xff\xff\xff\xff"
    return bytes(data)


class FakeServer:
    """Stands in for urlopen; records every request."""

    def __init__(self) -> None:
        self.requests: list[Any] = []
        self.answers: dict[str, bytes] = {}
        self.status: int | None = None

    def __call__(self, request: Any, *, timeout: float) -> Any:
        self.requests.append(request)
        if self.status is not None:
            raise urllib.error.HTTPError(
                request.full_url, self.status, "", {}, io.BytesIO(b'{"message": "no"}')
            )
        body = self.answers.get(request.full_url, _wav())
        response = io.BytesIO(body)
        response.status = 200  # type: ignore[attr-defined]
        return response

    def body(self, number: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[number].data)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> FakeServer:
    fake = FakeServer()
    monkeypatch.setattr(tts_xai, "_urlopen", fake)
    return fake


def _speak(path: Path, **changes: Any) -> Path:
    options = {
        "text": "漢字",
        "voice_id": MINE,
        "language_code": "ja",
        "api_key": "fish-key",
        "out_path": path,
    }
    return synthesize_fish_to_file(**{**options, **changes})


# ----- requests ---------------------------------------------------------------


def test_request(server: FakeServer, tmp_path: Path) -> None:
    _speak(tmp_path / "a.wav", tts_speed=1.2)
    request = server.requests[0]
    assert request.full_url == "https://api.fish.audio/v1/tts"
    assert request.get_header("Authorization") == "Bearer fish-key"
    assert request.get_header("Model") == "s3-pro"
    assert server.body() == {
        "text": "漢字",
        "reference_id": HEX,
        "language": "ja",
        "normalize": True,
        "format": "wav",
        "sample_rate": 44_100,
        "prosody": {"speed": 1.2},
    }


def test_free_model_gets_no_speed(server: FakeServer, tmp_path: Path) -> None:
    _speak(tmp_path / "a.wav", tts_speed=1.2, model="s3-pro-free")
    assert server.requests[0].get_header("Model") == "s3-pro-free"
    assert "prosody" not in server.body()


def test_unknown_model_or_voice_is_never_sent(
    server: FakeServer, tmp_path: Path
) -> None:
    # The service would bill an unknown name as a paid model.
    for change in ({"model": "s9"}, {"voice_id": "fish:abc"}, {"voice_id": "leo"}):
        with pytest.raises(ValueError):
            _speak(tmp_path / "a.wav", **change)
    with pytest.raises(ValueError):
        BuildConfig(Path("a"), "ja", "ja", Path("b"), fish_model="s9").validate()
    assert server.requests == []


@pytest.mark.parametrize("streamed", [False, True])
def test_wav_length_is_right(
    server: FakeServer, tmp_path: Path, streamed: bool
) -> None:
    server.answers[fish_audio.TTS_URL] = _wav(0.5, streamed=streamed)
    assert wav_duration_ms(_speak(tmp_path / "a.wav")) == pytest.approx(500, abs=1)


@pytest.mark.parametrize(
    ("status", "hint"),
    [(401, "FISH_API_KEY"), (402, "s3-pro-free"), (404, "not found"), (400, "no")],
)
def test_errors_say_what_to_do(
    server: FakeServer, tmp_path: Path, status: int, hint: str
) -> None:
    server.status = status
    with pytest.raises(TtsError, match=hint) as caught:
        _speak(tmp_path / "a.wav")
    assert caught.value.status == status
    assert "fish-key" not in str(caught.value)
    assert len(server.requests) == 1


def test_answer_without_audio(
    server: FakeServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tts_xai, "EMPTY_AUDIO_RETRY_S", ())
    server.answers[fish_audio.TTS_URL] = b"{}"
    with pytest.raises(TtsError, match="no audio"):
        _speak(tmp_path / "a.wav")
    assert not (tmp_path / "a.wav").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<whisper>ね</whisper>", "<whisper>ね</whisper>"),
        ("<loud>待て</loud>", "[speaking loudly] 待て"),
        ("<LOUD>待て</LOUD>と言う", "[speaking loudly] 待て [normal voice] と言う"),
        ("<loud>待て</loud>[sigh]", "[speaking loudly] 待て[sighing]"),
        ("さて[pause]次[long-pause]。[laugh]", "さて[break]次[long-break]。[laughing]"),
        ("1 < 2 [warm] text", "1 < 2 [warm] text"),
    ],
)
def test_speech_tags(text: str, expected: str) -> None:
    assert to_fish_text(text) == expected


def test_every_speech_tag_is_known() -> None:
    from srtspeak.core.speech_tags import INLINE_SPEECH_TAGS, SPEECH_STYLES

    for style in SPEECH_STYLES:
        assert "a" in to_fish_text(f"<{style}>a</{style}>")
    for tag in INLINE_SPEECH_TAGS:
        assert to_fish_text(f"a[{tag}]b")


# ----- voices -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (HEX, MINE),
        (HEX.upper(), MINE),
        (MINE, MINE),
        (f"https://fish.audio/ja/m/{HEX}/?x=1", MINE),
        (f"https://fish.audio/app/text-to-speech/?modelId={HEX}&version=s3", MINE),
        (HEX + "0", None),
        ("leo", None),
        ("", None),
    ],
)
def test_find_voice_id(text: str, expected: str | None) -> None:
    assert find_voice_id(text) == expected


def _model(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "_id": f"{number:032x}",
        "type": "tts",
        "title": f"voice {number}",
        "state": "trained",
        "tags": ["Male"],
        **changes,
    }


def test_my_voices_reads_all_pages(server: FakeServer) -> None:
    url = f"{fish_audio.MODELS_URL}?self=true&page_size=100&page_number="
    first = [_model(n) for n in range(100)]
    second = [
        _model(100),
        _model(101, state="training"),
        _model(102, type="svc"),
        _model(103, tags=None, title=" a \n b "),
        "?",
    ]
    server.answers[url + "1"] = json.dumps({"total": 105, "items": first}).encode()
    server.answers[url + "2"] = json.dumps({"total": 105, "items": second}).encode()
    voices = fetch_my_voices(api_key="k")
    assert len(voices) == 102
    assert voices[0] == VoiceOption(f"fish:{0:032x}", "voice 0", "", ("male",))
    assert voices[-1].name == "a b"
    assert len(server.requests) == 2


def test_one_voice(server: FakeServer) -> None:
    url = f"{fish_audio.MODELS_URL}/{HEX}"
    server.answers[url] = json.dumps(_model(1, _id=HEX, title="私の声")).encode()
    assert fetch_voice(MINE, api_key="k").name == "私の声"
    server.answers[url] = json.dumps(_model(1, _id=HEX, state="failed")).encode()
    with pytest.raises(TtsError, match="cannot be used"):
        fetch_voice(MINE, api_key="k")


def test_voices_file(tmp_path: Path) -> None:
    path = tmp_path / "fish_voices.json"
    assert load_fish_voices(path) == []
    voices = [VoiceOption(MINE, "私の声", "", ("male",)), VoiceOption(OTHER, "b", "")]
    save_fish_voices(voices, path)
    assert load_fish_voices(path) == voices
    for broken in ("{", "[]", '{"voices": [{"id": "x"}]}', '{"voices": [1]}'):
        path.write_text(broken, encoding="utf-8")
        with pytest.raises(FishVoicesError):
            load_fish_voices(path)


def test_registered_voices_filter_and_label(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    save_fish_voices(
        [VoiceOption(MINE, "me", "", ("male",)), VoiceOption(OTHER, "x", "")]
    )
    voices = fish_audio.registered_voices("female")
    assert [voice.name for voice in voices] == ["x"]  # unknown gender stays visible
    assert voice_label(fish_audio.registered_voices()[0]) == "me (Male) — Fish Audio"
    assert fish_audio.voice_name(MINE) == "me"
    assert fish_audio.voice_name("fish:" + "b" * 32) == "fish:" + "b" * 32


# ----- build ------------------------------------------------------------------


def _config(tmp_path: Path, **changes: Any) -> BuildConfig:
    srt = tmp_path / "in.srt"
    cues = [Cue(i, i * 1000, (i + 1) * 1000, f"漢字{i}") for i in (1, 2, 3)]
    srt.write_text(format_srt(cues), encoding="utf-8")
    return BuildConfig(
        **{
            "srt_path": srt,
            "lang": "ja",
            "language_code": "ja",
            "out_dir": tmp_path / "out",
            "work_dir": tmp_path / "work",
            "voice_id": MINE,
            **changes,
        }
    )


@pytest.mark.parametrize("parallel", [1, 2])
def test_mixed_build(
    server: FakeServer, tmp_path: Path, monkeypatch, parallel: int
) -> None:
    yomi: list[str] = []

    def fake_yomi(cues: Any, *, enabled: bool, **_: Any) -> Any:
        assert enabled
        yomi.extend(cue.text for cue in cues)
        return [Cue(c.index, c.start_ms, c.end_ms, "かんじ") for c in cues]

    monkeypatch.setattr(pipeline, "apply_ja_yomi", fake_yomi)
    config = _config(tmp_path, parallel_requests=parallel)
    save_speech_profiles(
        config.srt_path,
        {2: CueSpeechProfile(voice_id="eve"), 3: CueSpeechProfile(style="loud")},
    )
    assert pipeline.required_api_keys(config.srt_path, MINE) == [
        "XAI_API_KEY",
        "FISH_API_KEY",
    ]
    report = pipeline.run_build(config, api_key="xai-key", fish_api_key="fish-key")
    assert report["status"] == "ok"
    assert report["fish_model"] == "s3-pro"
    assert yomi == ["漢字2"]  # only the Grok cue
    sent = {
        (r.host, r.get_header("Authorization"), json.loads(r.data)["text"])
        for r in server.requests
    }
    assert sent == {
        ("api.fish.audio", "Bearer fish-key", "漢字1"),
        ("api.x.ai", "Bearer xai-key", "かんじ"),
        ("api.fish.audio", "Bearer fish-key", "[speaking loudly] 漢字3"),
    }
    # A second build plays everything from the cache; another model does not.
    pipeline.run_build(config, api_key="xai-key", fish_api_key="fish-key")
    assert len(server.requests) == 3
    free = _config(tmp_path, parallel_requests=parallel, fish_model="s3-pro-free")
    pipeline.run_build(free, api_key="xai-key", fish_api_key="fish-key")
    assert len(server.requests) == 5


def test_only_fish_needs_no_xai_key(
    server: FakeServer, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(ja_yomi, "_call_chat_json", lambda *_a: pytest.fail("xAI used"))
    config = _config(tmp_path, fish_model="s3-pro-free", tts_speed=1.2)
    assert pipeline.required_api_keys(config.srt_path, MINE) == ["FISH_API_KEY"]
    report = pipeline.run_build(config, api_key="", fish_api_key="k")
    assert report["ja_yomi"] is False
    assert report["notices"] == []
    cue = report["cues"][0]
    assert cue["tts_speed"] == 1.2
    assert cue["raw_duration_ms"] == pytest.approx(500 / 1.2, abs=15)
    # Another speed is made from the same audio.
    used = len(server.requests)
    assert not any("prosody" in server.body(n) for n in range(used))
    slow = _config(tmp_path, fish_model="s3-pro-free", tts_speed=0.8)
    report = pipeline.run_build(slow, api_key="", fish_api_key="k")
    assert report["cues"][0]["raw_duration_ms"] == pytest.approx(500 / 0.8, abs=15)
    assert len(server.requests) == used
    with pytest.raises(ValueError, match="FISH_API_KEY is not set"):
        pipeline.run_build(config, api_key="xai-key")


def test_dry_run_counts_bytes(tmp_path: Path) -> None:
    config = _config(tmp_path, dry_run=True)
    report = pipeline.dry_run_build(config)
    # Three times "漢字1": 7 bytes each.
    assert report["estimated_cost_usd"] == pytest.approx(21 * 15 / 1_000_000)
    free = _config(tmp_path, dry_run=True, fish_model="s3-pro-free")
    assert pipeline.dry_run_build(free)["estimated_cost_usd"] == 0


def test_preview(server: FakeServer, tmp_path: Path) -> None:
    request = voice_preview.PreviewRequest(MINE, "ja", 1.2, "s3-pro-free")
    path = voice_preview.ensure_preview(request, api_key="k", directory=tmp_path)
    assert "字幕" in server.body()["text"]
    assert wav_duration_ms(path) == pytest.approx(500 / 1.2, abs=15)
    # Another speed is made from the same audio.
    slow = voice_preview.PreviewRequest(MINE, "ja", 0.8, "s3-pro-free")
    assert voice_preview.cached_preview(slow, directory=tmp_path) is None
    slow_path = voice_preview.ensure_preview(slow, api_key="k", directory=tmp_path)
    assert wav_duration_ms(slow_path) == pytest.approx(500 / 0.8, abs=15)
    assert len(server.requests) == 1
    assert len(list(tmp_path.iterdir())) == 3  # no temporary files
    paid = voice_preview.PreviewRequest(MINE, "ja", 1.2)
    assert voice_preview.cached_preview(paid, directory=tmp_path) is None


# ----- command line -----------------------------------------------------------


def test_cli_build(server: FakeServer, tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("FISH_API_KEY", "fish-key")
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setattr(cli, "resolve_api_key", lambda **_: pytest.fail("not needed"))
    config = _config(tmp_path)
    args = ["build", "--srt", str(config.srt_path), "--lang", "ja", "--out"]
    args += [str(tmp_path / "o"), "--work-dir", str(tmp_path / "w")]
    args += ["--voice-id", f"ja={MINE}", "--fish-model", "s3-pro-free"]
    assert cli.main(args) == 0
    assert "warning" not in capsys.readouterr().err
    assert {r.get_header("Model") for r in server.requests} == {"s3-pro-free"}


def test_cli_voices(server: FakeServer, monkeypatch, capsys) -> None:
    monkeypatch.setenv("FISH_API_KEY", "k")
    url = f"{fish_audio.MODELS_URL}?self=true&page_size=100&page_number=1"
    server.answers[url] = json.dumps({"items": [_model(1)]}).encode()
    assert cli.main(["voices", "--fish"]) == 0
    assert f"fish:{1:032x}  voice 1  [male]" in capsys.readouterr().out
    server.status = 401
    assert cli.main(["voices", "--fish"]) == 1


# ----- GUI --------------------------------------------------------------------


@pytest.fixture
def dialog(tmp_path: Path, monkeypatch):  # type: ignore[no-untyped-def]
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui.fish_dialog import FishVoicesDialog

    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("FISH_API_KEY", "k")
    window = FishVoicesDialog([], "s3-pro", None, path=tmp_path / "v.json")

    def wait() -> None:
        deadline = time.monotonic() + 5
        while not window.load_btn.isEnabled():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    window.wait = wait
    yield window
    window._saved = window._state()
    window.close()


def test_dialog_registers_voices(dialog, server: FakeServer, tmp_path: Path) -> None:
    dialog.add_edit.setText("nonsense")
    dialog.add_btn.click()
    assert "32" in dialog.status_label.text()
    assert server.requests == []

    server.answers[f"{fish_audio.MODELS_URL}/{HEX}"] = json.dumps(
        _model(1, _id=HEX, title="me")
    ).encode()
    for _ in range(2):  # the second time it is already there
        dialog.add_edit.setText(f"https://fish.audio/m/{HEX}")
        dialog.add_btn.click()
        dialog.wait()
    assert dialog.voices() == [VoiceOption(MINE, "me", "", ("male",))]

    dialog.table.item(0, 0).setText("自分")
    dialog.model_combo.setCurrentIndex(1)
    dialog._save()
    assert dialog.model == "s3-pro-free"
    assert load_fish_voices(tmp_path / "v.json")[0].name == "自分"


def test_dialog_shows_errors(dialog, server: FakeServer) -> None:
    server.status = 401
    dialog.key_edit.setText("typed")
    dialog.load_btn.click()
    dialog.wait()
    assert "not accepted" in dialog.status_label.text()
    assert dialog.session_key == "typed"
    assert server.requests[0].get_header("Authorization") == "Bearer typed"


# ----- searching public voices ------------------------------------------------


def _public(number: int, **changes: Any) -> dict[str, Any]:
    sample = {"audio": f"https://files.example/{number}.mp3?sig=1", "text": "a"}
    return _model(
        number,
        tags=["female", "calm"],
        languages=["ja"],
        task_count=1234,
        description="soft voice",
        samples=[sample],
        **changes,
    )


def test_search_request_and_result(monkeypatch) -> None:
    asked: list[str] = []

    def answer(url: str, *, api_key: str, **_: Any) -> Any:
        asked.append(url)
        items = [_public(1), _public(2, state="failed"), _model(3)]
        return {"items": items, "has_more": True}

    monkeypatch.setattr(fish_audio, "_http_get_json", answer)
    voices, more = search_voices(
        api_key="k",
        text="声 a&b",
        language="ja",
        gender="female",
        licensed=True,
        page=2,
    )
    assert more is True
    assert [found.voice.name for found in voices] == ["voice 1", "voice 3"]
    assert (voices[0].uses, voices[0].languages) == (1234, ("ja",))
    assert voices[1].sample_url == ""
    assert parse_qs(urlsplit(asked[0]).query) == {
        "page_size": ["30"],
        "page_number": ["2"],
        "sort_by": ["score"],
        "title": ["声 a&b"],
        "language": ["ja"],
        "tag": ["female"],
        "licensed": ["true"],
    }
    search_voices(api_key="k")
    assert set(parse_qs(urlsplit(asked[1]).query)) == {
        "page_size",
        "page_number",
        "sort_by",
    }


def test_sample_is_fetched_once_without_the_key(
    server: FakeServer, tmp_path: Path
) -> None:
    server.answers["https://files.example/1.mp3?sig=1"] = b"mp3"
    path = fetch_sample("https://files.example/1.mp3?sig=1", directory=tmp_path)
    assert path.read_bytes() == b"mp3"
    assert path.suffix == ".mp3"
    assert server.requests[0].get_header("Authorization") is None
    # The signature changes, the file does not.
    assert fetch_sample("https://files.example/1.mp3?sig=2", directory=tmp_path) == path
    assert len(server.requests) == 1


def test_sample_errors(server: FakeServer, tmp_path: Path) -> None:
    for url in ("http://files.example/1.mp3", "file:///etc/passwd"):
        with pytest.raises(TtsError, match="cannot be downloaded"):
            fetch_sample(url, directory=tmp_path)
    assert server.requests == []
    server.answers["https://files.example/2.mp3"] = b""
    with pytest.raises(TtsError, match="cannot be downloaded"):
        fetch_sample("https://files.example/2.mp3", directory=tmp_path)
    server.status = 404
    with pytest.raises(TtsError, match="cannot be downloaded"):
        fetch_sample("https://files.example/3.mp3", directory=tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def search(tmp_path: Path, monkeypatch):  # type: ignore[no-untyped-def]
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui import fish_search_dialog as module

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

    calls: list[dict[str, Any]] = []

    def fake_search(**query: Any) -> Any:
        calls.append(query)
        if query["text"] == "bad":
            raise TtsError("no")
        start = (query["page"] - 1) * 2
        found = [fish_audio._found_voice(_public(start + n)) for n in (0, 1)]
        return found, query["page"] < 2

    monkeypatch.setattr(module, "search_voices", fake_search)
    monkeypatch.setattr(module, "fetch_sample", lambda url: tmp_path / Path(url).name)
    added: list[VoiceOption] = []

    def add(voice: VoiceOption) -> bool:
        if voice in added:
            return False
        added.append(voice)
        return True

    window = module.FishSearchDialog("k", "pt-BR", add, player_factory=Player)
    window.calls, window.added = calls, added

    def wait(condition: Any) -> None:
        deadline = time.monotonic() + 5
        while not condition():
            assert time.monotonic() < deadline
            app.processEvents()
            time.sleep(0.005)

    window.wait = wait
    yield window
    window.close()


def test_search_dialog(search) -> None:
    assert search.language_combo.currentData() == "pt"
    assert not search.listen_btn.isEnabled()
    search.search_btn.click()
    search.wait(search.search_btn.isEnabled)
    assert search.table.rowCount() == 2
    # Conditions changed after the search do not mix into its next page.
    search.text_edit.setText("bad")
    search.more_btn.click()
    search.wait(search.search_btn.isEnabled)
    assert [call["page"] for call in search.calls] == [1, 2]
    assert search.calls[1]["text"] == ""
    assert search.table.rowCount() == 4
    assert not search.more_btn.isEnabled()

    search.table.selectRow(3)
    search.add_btn.click()
    search.add_btn.click()
    assert [voice.name for voice in search.added] == ["voice 3"]
    assert "Already" in search.status_label.text()

    search.search_btn.click()
    search.wait(search.search_btn.isEnabled)
    assert search.status_label.text() == "no"
    assert not search.add_btn.isEnabled()


def test_search_dialog_plays_samples(search) -> None:
    search.search_btn.click()
    search.wait(search.search_btn.isEnabled)
    search.table.selectRow(0)
    search.listen_btn.click()
    assert search.listen_btn.text() == "Stop"
    search.wait(lambda: search._player.played)
    search._player.stopped.emit()
    assert search.listen_btn.text() == "Listen"
    search.listen_btn.click()
    search.table.selectRow(1)  # stops, also while the sample is still loading
    assert search.listen_btn.text() == "Listen"
    end = time.monotonic() + 0.3
    search.wait(lambda: time.monotonic() > end)
    assert len(search._player.played) == 1


def test_found_voices_enter_the_list(dialog) -> None:
    voice = VoiceOption(MINE, "me", "", ("male", "calm"))
    assert dialog._add_found(voice) is True
    assert dialog._add_found(voice) is False
    assert dialog.voices() == [VoiceOption(MINE, "me", "", ("male",))]


def test_same_sample_twice_at_once(tmp_path: Path, monkeypatch) -> None:
    both = threading.Barrier(2, timeout=5)

    class Response(io.BytesIO):
        def read(self, *_: Any) -> bytes:
            both.wait()  # both downloads are under way
            return b"mp3"

    replace = Path.replace

    def slow_replace(self: Path, target: Path) -> Path:
        both.wait()  # both files are written
        return replace(self, target)

    monkeypatch.setattr(tts_xai, "_urlopen", lambda *_a, **_k: Response())
    monkeypatch.setattr(Path, "replace", slow_replace)
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(fetch_sample, "https://files.example/1.mp3", directory=tmp_path)
            for _ in range(2)
        ]
        paths = {job.result() for job in jobs}
    assert [path.read_bytes() for path in paths] == [b"mp3"]
    assert list(tmp_path.iterdir()) == list(paths)


def test_sample_in_use_is_kept(server: FakeServer, tmp_path: Path, monkeypatch) -> None:
    def locked(_self: Path, target: Path) -> Path:
        Path(target).write_bytes(b"other")
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", locked)
    path = fetch_sample("https://files.example/1.mp3", directory=tmp_path)
    assert path.read_bytes() == b"other"


# ----- found while hunting for bugs -------------------------------------------


class StrictServer(FakeServer):
    """Refuses text without words, as the documentation says."""

    message = b'{"status":400,"message":"Text contains no speakable content."}'

    def __call__(self, request: Any, *, timeout: float) -> Any:
        text = json.loads(request.data)["text"]
        if not any(char.isalnum() for char in re.sub("<[^>]*>", "", text)):
            self.requests.append(request)
            raise urllib.error.HTTPError(
                request.full_url, 400, "", {}, io.BytesIO(self.message)
            )
        return super().__call__(request, timeout=timeout)


@pytest.mark.parametrize("parallel", [1, 2])
@pytest.mark.parametrize("short_mode", ["pad", "stretch"])
def test_cues_of_symbols_are_silent(
    tmp_path: Path, monkeypatch, parallel: int, short_mode: str
) -> None:
    server = StrictServer()
    monkeypatch.setattr(tts_xai, "_urlopen", server)
    config = _config(tmp_path, parallel_requests=parallel, short_mode=short_mode)
    cues = [Cue(1, 0, 1000, "はい"), Cue(2, 1000, 2000, "♪"), Cue(3, 2000, 3000, "……")]
    config.srt_path.write_text(format_srt(cues), encoding="utf-8")
    save_speech_profiles(config.srt_path, {2: CueSpeechProfile(style="soft")})
    report = pipeline.run_build(config, api_key="", fish_api_key="k")
    assert report["status"] == "ok"
    assert report["processed_count"] == 3
    assert "2 cues are silent" in report["notices"][0]
    assert "(cue 2, 3)" in report["notices"][0]
    with wave.open(report["track_path"]) as track:
        track.readframes(track.getframerate())
        assert not any(track.readframes(track.getnframes()))
    # The result is known, so it is not asked for again.
    asked = len(server.requests)
    again = pipeline.run_build(config, api_key="", fish_api_key="k")
    assert len(server.requests) == asked
    assert again["notices"] == report["notices"]
    dry_run = pipeline.dry_run_build(config)
    assert dry_run["notices"] == report["notices"]


def test_silence_is_reported_as_it_happened(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(tts_xai, "_urlopen", StrictServer())
    config = _config(tmp_path)
    cues = [Cue(1, 0, 1000, "[♪]"), Cue(2, 1000, 2000, "[laughing]")]
    config.srt_path.write_text(format_srt(cues), encoding="utf-8")
    report = pipeline.run_build(config, api_key="", fish_api_key="k")
    assert len(report["notices"]) == 1
    assert "(cue 1)" in report["notices"][0]


def test_other_refusals_still_stop(server: FakeServer, tmp_path: Path) -> None:
    server.status = 400
    with pytest.raises(TtsError):
        _speak(tmp_path / "a.wav")
    assert not (tmp_path / "a.wav").exists()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("♪", True),
        ("<soft>……</soft>", True),
        ("[laughing]", False),
        ("ー", False),
        ("5", False),
    ],
)
def test_only_symbols(text: str, expected: bool) -> None:
    assert fish_audio.has_only_symbols(text) is expected


def test_wrong_voice_id_stops_before_paid_requests(
    server: FakeServer, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(
        pipeline, "apply_ja_yomi", lambda *_a, **_k: pytest.fail("paid")
    )
    config = _config(tmp_path, voice_id="leo")
    save_speech_profiles(config.srt_path, {2: CueSpeechProfile(voice_id="fish:abc")})
    with pytest.raises(ValueError, match="Cue 2: .*fish:abc"):
        pipeline.run_build(config, api_key="k", fish_api_key="k")
    with pytest.raises(ValueError, match="Cue 2"):
        pipeline.dry_run_build(config)
    assert server.requests == []


def test_messages_fit_the_situation(
    server: FakeServer, tmp_path: Path, monkeypatch
) -> None:
    server.status = 402
    with pytest.raises(TtsError, match="refused the free model"):
        _speak(tmp_path / "a.wav", model="s3-pro-free")
    monkeypatch.setattr(StrictServer, "message", b'{"message":"Reference not found"}')
    monkeypatch.setattr(tts_xai, "_urlopen", StrictServer())
    with pytest.raises(TtsError, match="voice was not found"):
        _speak(tmp_path / "a.wav", text="♪")


def test_public_text_is_not_markup(search) -> None:
    item = {**_public(1), "description": "<b>soft</b>"}
    search._append(fish_audio._found_voice(item))
    assert search.table.item(0, 0).toolTip() == "<p>&lt;b&gt;soft&lt;/b&gt;</p>"


def test_a_lost_voice_never_becomes_another_fish_voice(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    script = """
import json, os, sys
from pathlib import Path
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as app_module
ids = ["1" * 32, "2" * 32]
def write(*names):
    voices = [{"id": i, "name": "v"} for i in names]
    Path("fish_voices.json").write_text(json.dumps({"voices": voices}))
write(*ids)
def run():
    app = QApplication.instance()
    w = next(x for x in app.topLevelWidgets() if isinstance(x, QMainWindow))
    seen = []
    w.voice_gender_combo.setCurrentIndex(2)
    seen.append(w.voice_combo.currentData())
    w.voice_gender_combo.setCurrentIndex(0)
    w.voice_combo.setCurrentIndex(w.voice_combo.findData("fish:" + ids[1]))
    write(ids[0])
    w._refresh_voice_options()
    seen.append(w.voice_combo.currentData())
    print(json.dumps(seen))
    sys.stdout.flush()
    os._exit(0)
QApplication.exec = staticmethod(run)
app_module.main()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": _PYTHONPATH},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert json.loads(result.stdout.splitlines()[-1]) == ["eve", "leo"], result.stderr
