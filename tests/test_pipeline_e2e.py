"""Pipeline e2e with mocked TTS (no live API)."""

from __future__ import annotations

import struct
import wave
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import BuildService, dry_run_build, run_build
from srtspeak.core.speech_profiles import CueSpeechProfile, save_speech_profiles
from srtspeak.core.util import ms_to_samples, wav_duration_ms


def _write_pcm_wav(path: Path, duration_ms: int, sample_rate: int = 24000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = ms_to_samples(duration_ms, sample_rate)
    frames = b"".join(
        struct.pack("<h", 1000 if i % 2 == 0 else -1000) for i in range(n)
    )
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(frames)


def _minimal_srt(path: Path) -> None:
    # two cues, 1000ms each, non-overlapping
    path.write_text(
        "1\n"
        "00:00:00,000 --> 00:00:01,000\n"
        "こんにちは\n"
        "\n"
        "2\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "世界\n"
        "\n",
        encoding="utf-8",
    )


def _fake_synthesize(
    *,
    text: str,
    voice_id: str,
    language_code: str,
    api_key: str,
    out_path: Path,
    sample_rate: int = 24000,
    codec: str = "wav",
    tts_speed: float = 1.0,
    text_normalization: bool = True,
    **kwargs: Any,
) -> tuple[Path, dict[str, Any]]:
    # raw slightly longer than 1s window so fit path is exercised
    _write_pcm_wav(Path(out_path), duration_ms=1200, sample_rate=sample_rate)
    return Path(out_path), {"status": 200, "bytes": Path(out_path).stat().st_size}


def test_run_build_mocked_tts_writes_artifacts(tmp_path: Path) -> None:
    srt = tmp_path / "sample.srt"
    _minimal_srt(srt)
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=work_dir,
        voice_id="leo",
        keep_raw=True,
        also_mp3=False,
        limit=2,
    )
    cfg.validate()

    with (
        patch("srtspeak.core.pipeline.synthesize_to_file", side_effect=_fake_synthesize),
        patch("srtspeak.core.ja_yomi._call_chat_json", return_value={"cues": [{"index": 2, "text": "世界"}]}),
    ):
        report = run_build(cfg, api_key="test-key-not-real")

    assert report["status"] == "ok"
    assert report["lang"] == "ja"
    assert report["language_code"] == "ja"
    assert report["ja_yomi"] is True
    assert report["provider"] == "xai_grok"
    assert report["voice_id"] == "leo"
    assert report["cue_count"] == 2
    assert report["processed_count"] == 2
    assert "api_key" not in report
    assert "XAI_API_KEY" not in str(report)

    track = Path(report["track_path"])
    assert track.is_file()
    assert report["track_path"] == str(track)
    # last_end 2000ms ±50ms
    dur = wav_duration_ms(track, sample_rate=24000)
    assert abs(dur - 2000.0) <= 50.0

    report_path = out_dir / "report.json"
    assert report_path.is_file()

    assert len(report["cues"]) == 2
    for cue in report["cues"]:
        assert cue["cache_hit"] is False
        assert cue["raw_duration_ms"] is not None
        assert cue["fitted_duration_ms"] is not None
        assert cue["window_ms"] == 1000
        assert abs(cue["fitted_duration_ms"] - 1000) <= 15 or cue.get("hard_trim") or cue.get(
            "hard_pad"
        )

    # raw + fitted + cues present
    source_token = f"sample_{report['source_id']}"
    assert (work_dir / "ja" / "raw" / source_token / "0001.wav").is_file()
    assert (out_dir / "fitted" / source_token / "0001.wav").is_file() or (
        out_dir / "cues" / source_token / "0001.wav"
    ).is_file()


def test_run_build_applies_per_cue_grok_style_and_speed(tmp_path: Path) -> None:
    srt = tmp_path / "speech.srt"
    _minimal_srt(srt)
    save_speech_profiles(
        srt,
        {
            1: CueSpeechProfile(
                tts_text="Good morning [pause]", style="whisper", speed=0.8
            )
        },
    )
    requests: list[tuple[str, float]] = []

    def capture_synthesize(**kwargs: Any) -> tuple[Path, dict[str, Any]]:
        requests.append((kwargs["text"], kwargs["tts_speed"]))
        return _fake_synthesize(**kwargs)

    with patch(
        "srtspeak.core.pipeline.synthesize_to_file", side_effect=capture_synthesize
    ):
        report = run_build(
            BuildConfig(
                srt_path=srt,
                lang="en",
                language_code="en-US",
                out_dir=tmp_path / "out" / "en",
                work_dir=tmp_path / "work",
                ja_yomi=False,
                parallel_requests=1,
                tts_speed=1.1,
            ),
            api_key="test-key-not-real",
        )

    assert requests[0] == ("<whisper>Good morning [pause]</whisper>", 0.8)
    assert requests[1][1] == 1.1
    assert report["tts_speed"] == 1.1
    assert [row["tts_speed"] for row in report["cues"]] == [0.8, 1.1]


def test_run_build_keeps_artifacts_separate_for_different_input_stems(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    paths = [tmp_path / "alpha.srt", tmp_path / "beta.srt"]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        _minimal_srt(path)

    with patch(
        "srtspeak.core.pipeline.synthesize_to_file",
        side_effect=_fake_synthesize,
    ):
        reports = [
            run_build(
                BuildConfig(
                    srt_path=path,
                    lang="ja",
                    language_code="ja",
                    out_dir=out_dir,
                    work_dir=work_dir,
                    ja_yomi=False,
                    strip_emoticons=False,
                    limit=2,
                ),
                api_key="test-key-not-real",
            )
            for path in paths
        ]

    for stem, report in zip(("alpha", "beta"), reports):
        assert report["status"] == "ok"
        source_token = f"{stem}_{report['source_id']}"
        assert (out_dir / "cues" / source_token / "0001.wav").is_file()
        assert (out_dir / "fitted" / source_token / "0001.wav").is_file()
        assert (work_dir / "ja" / "raw" / source_token / "0001.wav").is_file()
        report_path = out_dir / f"report_{source_token}.json"
        assert report_path.is_file()
        assert f"{stem}.srt" in report_path.read_text(encoding="utf-8")
    # Preserve the existing path consumed by CLI callers as the latest report.
    assert (out_dir / "report.json").is_file()


def test_run_build_disambiguates_same_names_and_language_suffixes(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    paths = [
        tmp_path / "left" / "scene.srt",
        tmp_path / "right" / "scene.srt",
        tmp_path / "suffix" / "foo.srt",
        tmp_path / "suffix" / "foo_ja.srt",
    ]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        _minimal_srt(path)

    with patch(
        "srtspeak.core.pipeline.synthesize_to_file",
        side_effect=_fake_synthesize,
    ):
        reports = [
            run_build(
                BuildConfig(
                    srt_path=path,
                    lang="ja",
                    language_code="ja",
                    out_dir=out_dir,
                    work_dir=work_dir,
                    ja_yomi=False,
                    strip_emoticons=False,
                    limit=2,
                ),
                api_key="test-key-not-real",
            )
            for path in paths
        ]

    assert len({report["source_id"] for report in reports}) == len(paths)
    assert len({report["track_path"] for report in reports}) == len(paths)
    for path, report in zip(paths, reports):
        source_token = f"{path.stem}_{report['source_id']}"
        assert Path(report["track_path"]).is_file()
        assert (out_dir / "cues" / source_token / "0001.wav").is_file()
        assert (out_dir / "fitted" / source_token / "0001.wav").is_file()
        assert (work_dir / "ja" / "raw" / source_token / "0001.wav").is_file()
        assert (out_dir / f"report_{source_token}.json").is_file()


def test_run_build_cache_hit_on_second_run(tmp_path: Path) -> None:
    srt = tmp_path / "sample.srt"
    _minimal_srt(srt)
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=work_dir,
        voice_id="leo",
        limit=2,
    )
    calls: list[str] = []

    def _counting_synth(**kwargs: Any) -> tuple[Path, dict[str, Any]]:
        calls.append(kwargs["text"])
        return _fake_synthesize(**kwargs)

    with (
        patch("srtspeak.core.pipeline.synthesize_to_file", side_effect=_counting_synth),
        patch("srtspeak.core.ja_yomi._call_chat_json", return_value={"cues": [{"index": 2, "text": "世界"}]}),
    ):
        r1 = run_build(cfg, api_key="k")
        r2 = run_build(cfg, api_key="k")

    assert r1["status"] == "ok"
    assert r2["status"] == "ok"
    assert len(calls) == 2  # only first run hits API
    assert all(c["cache_hit"] is True for c in r2["cues"])


def test_run_build_no_cache_bypasses_tts_cache(tmp_path: Path) -> None:
    srt = tmp_path / "sample.srt"
    _minimal_srt(srt)
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    cfg1 = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=work_dir,
        voice_id="leo",
        limit=2,
    )
    cfg_nc = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=work_dir,
        voice_id="leo",
        limit=2,
        no_cache=True,
    )
    calls: list[str] = []

    def _counting_synth(**kwargs: Any) -> tuple[Path, dict[str, Any]]:
        calls.append(kwargs["text"])
        return _fake_synthesize(**kwargs)

    with (
        patch("srtspeak.core.pipeline.synthesize_to_file", side_effect=_counting_synth),
        patch(
            "srtspeak.core.ja_yomi._call_chat_json",
            return_value={"cues": [{"index": 2, "text": "世界"}]},
        ),
    ):
        r1 = run_build(cfg1, api_key="k")
        r2 = run_build(cfg_nc, api_key="k")

    assert r1["status"] == "ok"
    assert r2["status"] == "ok"
    assert len(calls) == 4  # second run re-hits API despite cache
    assert all(c["cache_hit"] is False for c in r2["cues"])


def test_build_service_cancel_mid_tts(tmp_path: Path) -> None:
    srt = tmp_path / "sample.srt"
    _minimal_srt(srt)
    out_dir = tmp_path / "out" / "ja"
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=tmp_path / "work",
        voice_id="leo",
        limit=2,
        parallel_requests=1,
    )
    token = CancellationToken()
    n = {"i": 0}

    def _cancel_after_first(**kwargs: Any) -> tuple[Path, dict[str, Any]]:
        n["i"] += 1
        if n["i"] >= 1:
            token.cancel()
        return _fake_synthesize(**kwargs)

    svc = BuildService(cfg, api_key="k", cancel_token=token)
    with (
        patch("srtspeak.core.pipeline.synthesize_to_file", side_effect=_cancel_after_first),
        patch("srtspeak.core.ja_yomi._call_chat_json", return_value={"cues": [{"index": 2, "text": "世界"}]}),
    ):
        try:
            report = svc.run()
        except BuildCancelled:
            # pipeline may raise or return cancelled report
            report_path = out_dir / "report.json"
            if report_path.is_file():
                import json

                report = json.loads(report_path.read_text(encoding="utf-8"))
            else:
                pytest.skip("cancel raised without partial report")
                return

    assert report["status"] == "cancelled"
    assert report.get("processed_count", 0) <= 2


def test_build_service_dry_run_no_tts(tmp_path: Path) -> None:
    srt = tmp_path / "sample.srt"
    _minimal_srt(srt)
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=tmp_path / "out",
        dry_run=True,
        limit=2,
    )
    with patch("srtspeak.core.pipeline.synthesize_to_file") as synth:
        report = BuildService(cfg, api_key=None).run()
        synth.assert_not_called()
    assert report["status"] == "dry_run"
    assert report["processed_count"] == 2


def test_build_parallel_requests_runs_distinct_tts_calls_concurrently(
    tmp_path: Path,
) -> None:
    import threading

    srt = tmp_path / "parallel.srt"
    _minimal_srt(srt)
    out_dir = tmp_path / "out" / "ja"
    work_dir = tmp_path / "work"
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=out_dir,
        work_dir=work_dir,
        voice_id="leo",
        limit=2,
        ja_yomi=False,
        parallel_requests=2,
    )
    barrier = threading.Barrier(2)
    lock = threading.Lock()
    active = 0
    max_active = 0

    def concurrent_synthesize(**kwargs: Any) -> tuple[Path, dict[str, Any]]:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            barrier.wait(timeout=5)
            return _fake_synthesize(**kwargs)
        finally:
            with lock:
                active -= 1

    with patch(
        "srtspeak.core.pipeline.synthesize_to_file",
        side_effect=concurrent_synthesize,
    ):
        report = run_build(cfg, api_key="test-key-not-real")

    assert report["status"] == "ok"
    assert report["parallel_requests"] == 2
    assert max_active == 2


@pytest.mark.parametrize("parallel_requests", [1, 2])
def test_low_rate_base_wav_keeps_cached_audio_quality(
    tmp_path: Path, parallel_requests: int
) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n<whisper>hello</whisper>\n",
        encoding="utf-8",
    )
    base = tmp_path / "base.wav"
    _write_pcm_wav(base, 2000, sample_rate=8000)
    common: dict[str, Any] = {
        "srt_path": srt,
        "lang": "en",
        "language_code": "en",
        "out_dir": tmp_path / "out",
        "work_dir": tmp_path / "work",
        "parallel_requests": parallel_requests,
    }
    with patch(
        "srtspeak.core.pipeline.synthesize_to_file", side_effect=_fake_synthesize
    ) as tts:
        run_build(BuildConfig(**common, base_wav=base), api_key="k")
        report = run_build(BuildConfig(**common), api_key="k")

    assert tts.call_count == 1
    assert tts.call_args.kwargs["text"] == "<whisper>hello</whisper>"
    assert report["cues"][0]["cache_hit"] is True
    (cached,) = (tmp_path / "work" / "en" / "cache").iterdir()
    with wave.open(str(cached), "rb") as w:
        assert w.getframerate() == 48000


def test_tts_only_text_is_converted_and_counted(tmp_path: Path) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\n字幕\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\n世界\n",
        encoding="utf-8",
    )
    save_speech_profiles(srt, {1: CueSpeechProfile(tts_text="本日は[pause]", style="soft")})
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        parallel_requests=1,
    )
    asked: list[str] = []

    def to_kana(items: list[dict[str, Any]], _key: str) -> dict[str, Any]:
        asked.extend(item["text"] for item in items)
        kana = {"本日": "ほんじつ", "世界": "せかい"}
        cues = []
        for item in items:
            text = item["text"]
            for kanji, reading in kana.items():
                text = text.replace(kanji, reading)
            cues.append({"index": item["index"], "text": text})
        return {"cues": cues}

    # Without a key the dry run counts the text before the kana conversion.
    dry = dry_run_build(cfg)
    assert [row["text_chars"] for row in dry["cues"]] == [
        len("<soft>本日は[pause]</soft>"),
        len("世界"),
    ]
    assert dry["total_chars"] == sum(row["text_chars"] for row in dry["cues"])

    with (
        patch("srtspeak.core.ja_yomi._call_chat_json", side_effect=to_kana),
        patch(
            "srtspeak.core.pipeline.synthesize_to_file", side_effect=_fake_synthesize
        ) as tts,
    ):
        report = run_build(cfg, api_key="k")

    assert not any("字幕" in text for text in asked)
    sent = [call.kwargs["text"] for call in tts.call_args_list]
    assert sent == ["<soft>ほんじつは[pause]</soft>", "せかい"]
    assert [row["text_chars"] for row in report["cues"]] == [len(t) for t in sent]


@pytest.mark.parametrize("parallel_requests", [1, 2])
def test_cue_voice_overrides_build_voice(tmp_path: Path, parallel_requests: int) -> None:
    srt = tmp_path / "in.srt"
    # The same text in both cues: the voice must be part of the cache key.
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nhello\n\n"
        "2\n00:00:01,000 --> 00:00:02,000\nhello\n",
        encoding="utf-8",
    )
    cfg = BuildConfig(
        srt_path=srt,
        lang="en",
        language_code="en",
        voice_id="leo",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        parallel_requests=parallel_requests,
    )
    with patch(
        "srtspeak.core.pipeline.synthesize_to_file", side_effect=_fake_synthesize
    ) as tts:
        run_build(cfg, api_key="k")
        assert [c.kwargs["voice_id"] for c in tts.call_args_list] == ["leo"]

        save_speech_profiles(srt, {2: CueSpeechProfile(voice_id="eve")})
        report = run_build(cfg, api_key="k")
        assert [c.kwargs["voice_id"] for c in tts.call_args_list] == ["leo", "eve"]

        save_speech_profiles(srt, {2: CueSpeechProfile(voice_id="custom1")})
        custom = run_build(cfg, api_key="k")

    assert [row["voice_id"] for row in report["cues"]] == ["leo", "eve"]
    assert [row["cache_hit"] for row in report["cues"]] == [True, False]
    assert not any("cue voice_id" in w for w in report["warnings"])
    assert any("'custom1'" in w for w in custom["warnings"])
    assert [r["voice_id"] for r in dry_run_build(cfg)["cues"]] == ["leo", "custom1"]
