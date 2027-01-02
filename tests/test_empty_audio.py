"""The service reports success but sends no audio."""

from __future__ import annotations

import io
import json
import shutil
import wave
from pathlib import Path
from typing import Any

import pytest

from srtspeak.core import pipeline, tts_xai
from srtspeak.core.models import BuildConfig
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.tts_xai import NoAudioError

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg is missing"
)


def _wav(frames: int) -> bytes:
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(48_000)
        out.writeframes(b"\x00\x10" * frames)
    return data.getvalue()


class _Server:
    """Sends empty audio for some texts: a number of times, or always (-1)."""

    def __init__(self, empty: dict[str, int], answer: bytes = _wav(0)) -> None:
        self.empty = empty
        self.answer = answer
        self.asked: list[str] = []

    def __call__(self, request: Any, *, timeout: float) -> Any:
        text = json.loads(request.data)["text"]
        self.asked.append(text)
        left = self.empty.get(text, 0)
        if left:
            self.empty[text] = left - 1
        answer = io.BytesIO(self.answer if left else _wav(24_000))
        answer.status = 200  # type: ignore[attr-defined]
        return answer


def _build(
    tmp_path: Path,
    monkeypatch,
    server: _Server,
    parallel: int,
    voice: str,
    third: str = "♪",
):
    waits: list[float] = []
    monkeypatch.setattr(tts_xai, "_urlopen", server)
    monkeypatch.setattr(tts_xai.time, "sleep", waits.append)
    srt = tmp_path / "a.srt"
    texts = ["one", "two", third, "four"]
    srt.write_text(
        format_srt(
            [Cue(n + 1, n * 1000, n * 1000 + 1000, t) for n, t in enumerate(texts)]
        ),
        encoding="utf-8",
    )
    config = BuildConfig(
        srt_path=srt,
        lang="en",
        language_code="en",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        voice_id=voice,
        parallel_requests=parallel,
    )
    return lambda: pipeline.run_build(config, api_key="k", fish_api_key="f"), waits


@pytest.mark.parametrize("parallel", [1, 2])
@pytest.mark.parametrize("voice", ["leo", "fish:" + "a" * 32])
@pytest.mark.parametrize("answer", [_wav(0), b""])
def test_empty_audio_is_asked_for_again(
    tmp_path: Path, monkeypatch, parallel: int, voice: str, answer: bytes
) -> None:
    server = _Server({"two": 2}, answer)
    build, waits = _build(tmp_path, monkeypatch, server, parallel, voice)
    assert build()["status"] == "ok"
    assert server.asked.count("two") == 3
    assert waits == [1.0, 2.0]


@pytest.mark.parametrize("parallel", [1, 2])
def test_error_names_the_cue_and_finished_cues_are_kept(
    tmp_path: Path, monkeypatch, parallel: int
) -> None:
    server = _Server({"two": -1})
    build, _waits = _build(tmp_path, monkeypatch, server, parallel, "leo")
    with pytest.raises(NoAudioError) as caught:
        build()
    assert "2" in str(caught.value).splitlines()[0]
    assert "two" in str(caught.value).splitlines()[0]
    assert server.asked.count("two") == 3
    server.empty.clear()
    assert build()["status"] == "ok"
    assert server.asked.count("one") == 1


@pytest.mark.parametrize("parallel", [1, 2])
@pytest.mark.parametrize("text", ["♪", "・・・・・・？", "……", "(T_T)……", "orz♪"])
def test_symbols_are_silent_and_not_sent(
    tmp_path: Path, monkeypatch, parallel: int, text: str
) -> None:
    server = _Server({})
    build, _waits = _build(tmp_path, monkeypatch, server, parallel, "leo", text)
    report = build()
    assert report["status"] == "ok"
    assert sorted(server.asked) == ["four", "one", "two"]
    (notice,) = report["notices"]
    assert "3" in notice


@pytest.mark.parametrize("emoji", ["😀", "❤️", "☀️", "☺", "⌚", "⏰"])
@pytest.mark.parametrize("answer", [_wav(0), b""])
def test_emoji_are_sent_and_silent_without_audio(
    tmp_path: Path, monkeypatch, answer: bytes, emoji: str
) -> None:
    server = _Server({emoji: -1}, answer)
    build, _waits = _build(tmp_path, monkeypatch, server, 1, "leo", emoji)
    report = build()
    assert report["status"] == "ok"
    assert server.asked.count(emoji) == 3
    (notice,) = report["notices"]
    assert "3" in notice


@pytest.mark.parametrize("voice", ["leo", "fish:" + "a" * 32])
def test_a_laugh_without_audio_is_silent(
    tmp_path: Path, monkeypatch, voice: str
) -> None:
    server = _Server({"[laugh]": -1, "[laughing]": -1})
    build, _waits = _build(tmp_path, monkeypatch, server, 1, voice, "[laugh]")
    report = build()
    assert report["status"] == "ok"
    assert len(server.asked) == 6  # the laugh was asked for three times
    (notice,) = report["notices"]
    assert "3" in notice
