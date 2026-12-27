"""Parallel API requests stop on cancel/failure and keep paid-for results."""

from __future__ import annotations

import json
import threading
import time
import wave
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.ja_yomi import JaYomiError, apply_ja_yomi
from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import run_build
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.tts_xai import TtsError

CUES = 40
WORKERS = 2


class FakeTts:
    def __init__(self, fail_at: int | None = None) -> None:
        self.calls = 0
        self.fail_at = fail_at
        self._lock = threading.Lock()

    def __call__(self, *, out_path: Path, sample_rate: int, **_: Any) -> Any:
        with self._lock:
            self.calls += 1
            number = self.calls
        time.sleep(0.01)
        if number == self.fail_at:
            raise TtsError("boom")
        with wave.open(str(out_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(b"\x01\x00" * (sample_rate // 2))
        return Path(out_path), {}


def _config(tmp_path: Path) -> BuildConfig:
    srt = tmp_path / "in.srt"
    cues = [Cue(i, i * 1000, (i + 1) * 1000, f"line {i}") for i in range(1, CUES + 1)]
    srt.write_text(format_srt(cues), encoding="utf-8")
    return BuildConfig(
        srt_path=srt,
        lang="en",
        language_code="en",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        sample_rate=8000,
        parallel_requests=WORKERS,
    )


def _run(cfg: BuildConfig, tts: FakeTts, **kwargs: Any) -> dict[str, Any]:
    with patch("srtspeak.core.pipeline.synthesize_to_file", side_effect=tts):
        return run_build(cfg, api_key="k", **kwargs)


def _cached(tmp_path: Path) -> int:
    return len(list((tmp_path / "work" / "en" / "cache").glob("*.wav")))


def test_cancel_stops_requests_and_rerun_resumes(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    token = CancellationToken()

    def cancel_after_five(event: Any) -> None:
        if event.stage == "tts" and event.current >= 5:
            token.cancel()

    first = FakeTts()
    report = _run(cfg, first, progress_cb=cancel_after_five, cancel_token=token)

    assert report["status"] == "cancelled"
    assert first.calls <= 5 + 2 * WORKERS
    assert _cached(tmp_path) == first.calls  # in-flight results are kept too

    second = FakeTts()
    report = _run(cfg, second)
    assert report["status"] == "ok"
    assert first.calls + second.calls == CUES
    assert sum(row["cache_hit"] for row in report["cues"]) == first.calls


def test_failure_stops_requests_and_keeps_successes(tmp_path: Path) -> None:
    tts = FakeTts(fail_at=5)
    with pytest.raises(TtsError, match="boom"):
        _run(_config(tmp_path), tts)

    assert tts.calls <= 5 + WORKERS
    assert _cached(tmp_path) == tts.calls - 1
    assert not list((tmp_path / "work").rglob(".parallel_*"))


@pytest.mark.parametrize("mode", ["cancel", "fail"])
def test_ja_yomi_stops_requests_and_keeps_successes(tmp_path: Path, mode: str) -> None:
    cues = [Cue(i, i * 1000, (i + 1) * 1000, "漢字") for i in range(1, 101)]
    token = CancellationToken()
    calls = 0
    lock = threading.Lock()

    def fake(items: list[dict[str, Any]], _key: str) -> dict[str, Any]:
        nonlocal calls
        with lock:
            calls += 1
            number = calls
        time.sleep(0.01)
        if number == 3:
            if mode == "fail":
                raise JaYomiError("boom")
            token.cancel()
        return {"cues": [{"index": i["index"], "text": "かんじ"} for i in items]}

    with (
        patch("srtspeak.core.ja_yomi._call_chat_json", side_effect=fake),
        pytest.raises(JaYomiError if mode == "fail" else BuildCancelled),
    ):
        apply_ja_yomi(
            cues,
            enabled=True,
            lang="ja",
            api_key="k",
            work_dir=tmp_path,
            cancel_token=token,
            parallel_requests=WORKERS,
        )

    assert calls <= 3 + WORKERS  # of 20 batches
    cache = json.loads((tmp_path / "ja_yomi_cache.json").read_text(encoding="utf-8"))
    converted = [key for key in cache if key.isdigit()]
    assert len(converted) == 5 * (calls - (mode == "fail"))
