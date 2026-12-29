"""Concurrent targets, request limits and output safety of the translation."""

from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import wave
from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import perf
from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.ja_yomi import JaYomiError, apply_ja_yomi
from srtspeak.core.models import BuildConfig, TranslateConfig
from srtspeak.core.pipeline import BuildService
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt
from srtspeak.core.srt_translate import TranslateError, run_translate
from srtspeak.core.xai_responses import request_responses_text
from srtspeak.gui.settings import load_settings, save_settings


def _srt(path: Path, texts: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cues = [Cue(i, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts, 1)]
    path.write_text(format_srt(cues), encoding="utf-8")
    return path


def _config(srt: Path, tmp_path: Path, **kwargs) -> TranslateConfig:
    values = {
        "source_lang": "ja",
        "targets": ["en"],
        "out_dir": tmp_path / "out",
        "work_dir": tmp_path / "work",
        "length_mode": "off",
        **kwargs,
    }
    return TranslateConfig(srt_path=srt, **values)


def _reply(items, text="T"):
    return {
        "cues": [{"index": i["index"], "text": f"{text}{i['index']}"} for i in items]
    }


def test_targets_run_together_within_the_request_limit(tmp_path: Path) -> None:
    lock = threading.Lock()
    active = peak = 0
    together: set[str] = set()
    running: list[str] = []

    def chat(items, *, target_lang, **_kw):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            running.append(target_lang)
            if len(set(running)) > 1:
                together.update(running)
        time.sleep(0.02)
        with lock:
            active -= 1
            running.remove(target_lang)
        return _reply(items)

    percents: list[float] = []
    srt = _srt(tmp_path / "a.srt", [f"字幕{i}" for i in range(12)])
    report = run_translate(
        _config(
            srt, tmp_path, targets=["fr", "en", "de"], batch_size=2, parallel_requests=3
        ),
        api_key="k",
        progress_cb=lambda e: percents.append(e.percent),
        chat_fn=chat,
    )
    assert peak == 3
    assert len(together) >= 2
    assert list(report["targets"]) == ["fr", "en", "de"]
    assert report["summary"]["api_calls"] == 18
    assert report["elapsed_seconds"] >= 0
    assert percents == sorted(percents)
    assert percents[-1] == 100.0


def test_cancel_sends_nothing_from_waiting_threads(tmp_path: Path) -> None:
    token = CancellationToken()
    calls = 0

    def chat(items, **_kw):
        nonlocal calls
        calls += 1
        token.cancel()
        time.sleep(0.05)
        return _reply(items)

    srt = _srt(tmp_path / "a.srt", [f"字幕{i}" for i in range(20)])
    cfg = _config(
        srt, tmp_path, targets=["en", "fr", "de"], batch_size=1, parallel_requests=2
    )
    with pytest.raises(BuildCancelled):
        run_translate(
            cfg,
            api_key="k",
            progress_cb=lambda _e: None,
            cancel_token=token,
            chat_fn=chat,
        )
    time.sleep(0.3)
    assert calls <= 2


def test_failed_target_stops_its_own_waiting_requests_only(tmp_path: Path) -> None:
    calls: list[str] = []

    def chat(items, *, target_lang, **_kw):
        calls.append(target_lang)
        if target_lang == "en":
            raise RuntimeError("boom")
        time.sleep(0.01)
        return _reply(items)

    srt = _srt(tmp_path / "a.srt", [f"字幕{i}" for i in range(20)])
    report = run_translate(
        _config(srt, tmp_path, targets=["en", "fr"], batch_size=1, parallel_requests=2),
        api_key="k",
        progress_cb=lambda _e: None,
        chat_fn=chat,
    )
    assert not report["targets"]["en"]["ok"]
    assert report["targets"]["fr"]["ok"]
    assert calls.count("en") <= 2
    assert calls.count("fr") == 20


def test_blank_line_in_translation_does_not_break_the_srt(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["一", "二"])

    def chat(items, **_kw):
        return {
            "cues": [
                {"index": i["index"], "text": "one\r\n \r\n\r\ntwo"} for i in items
            ]
        }

    report = run_translate(
        _config(srt, tmp_path), api_key="k", progress_cb=lambda _e: None, chat_fn=chat
    )
    info = report["targets"]["en"]
    assert info["ok"]
    cues = parse_srt(Path(info["path"]).read_text(encoding="utf-8"))
    assert [c.text for c in cues] == ["one\ntwo", "one\ntwo"]


def test_same_named_srt_does_not_overwrite_another_translation(tmp_path: Path) -> None:
    first = _srt(tmp_path / "x" / "movie.srt", ["一"])
    second = _srt(tmp_path / "y" / "movie.srt", ["二"])

    def run(srt: Path, text: str) -> dict:
        return run_translate(
            _config(srt, tmp_path),
            api_key="k",
            progress_cb=lambda _e: None,
            chat_fn=lambda items, **_kw: _reply(items, text),
        )["targets"]["en"]

    a = run(first, "A")
    b = run(second, "B")
    assert a["path"] != b["path"]
    assert "A1" in Path(a["path"]).read_text(encoding="utf-8")
    assert "another SRT" in b["warnings"][0]
    # Running each again keeps its own file and its own cache.
    assert run(second, "C")["path"] == b["path"]
    again = run(first, "C")
    assert (again["path"], again["cache_hits"]) == (a["path"], 1)
    # Nothing to protect once the first source is gone.
    first.unlink()
    assert run(second, "D")["path"] == a["path"]


def test_missing_glossary_stops_before_any_request(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["一"])
    with pytest.raises(TranslateError, match="not found"):
        run_translate(
            _config(srt, tmp_path, glossary_path=tmp_path / "typo.json"),
            api_key="k",
            progress_cb=lambda _e: None,
            chat_fn=lambda *_a, **_k: pytest.fail("request sent"),
        )
    with patch.object(cli, "resolve_api_key", side_effect=AssertionError("asked")):
        typo = str(tmp_path / "typo.json")
        assert (
            cli.main(["translate", "--srt", str(srt), "--to", "en", "--glossary", typo])
            == 2
        )
        assert (
            cli.main(
                ["glossary-suggest", "--srt", str(srt), "--to", "en", "--merge", typo]
            )
            == 2
        )


@pytest.mark.parametrize("detail", ["model does not support reasoning effort", "bad"])
def test_reasoning_effort_is_dropped_only_when_unsupported(detail: str) -> None:
    bodies: list[dict] = []

    def urlopen(request, timeout=None):
        body = json.loads(request.data)
        bodies.append(body)
        if "reasoning" in body:
            raise urllib.error.HTTPError(
                "u", 400, "bad", {}, io.BytesIO(detail.encode())
            )
        return io.BytesIO(
            json.dumps(
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "{}"}],
                        }
                    ],
                }
            ).encode()
        )

    def call() -> str:
        return request_responses_text(
            api_key="k",
            model="old",
            input=[],
            schema_name="s",
            schema={},
            strict=True,
        )

    with patch("urllib.request.urlopen", side_effect=urlopen):
        if detail == "bad":
            with pytest.raises(Exception, match="400"):
                call()
            assert len(bodies) == 1
        else:
            assert call() == "{}"
            assert len(bodies) == 2
    assert bodies[0]["reasoning"] == {"effort": "low"}


def _yomi(texts: list[str], work: Path, **kwargs) -> list[str]:
    """Convert and return the texts that needed a request."""
    sent: list[str] = []

    def fake(items, _key):
        sent.extend(i["text"] for i in items)
        return {
            "cues": [
                {"index": i["index"], "text": "よみ" + i["text"][1:]} for i in items
            ]
        }

    cues = [Cue(i, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts, 1)]
    with patch("srtspeak.core.ja_yomi._call_chat_json", side_effect=fake):
        apply_ja_yomi(
            cues, enabled=True, lang="ja", api_key="k", work_dir=work, **kwargs
        )
    return sent


def test_yomi_cache_survives_edits_limits_and_other_srts(tmp_path: Path) -> None:
    assert _yomi(["漢a", "漢b"], tmp_path) == ["漢a", "漢b"]
    assert _yomi(["漢a", "漢c", "漢b"], tmp_path) == ["漢c"]
    assert _yomi(["漢d"], tmp_path) == ["漢d"]
    assert _yomi(["漢a"], tmp_path, no_cache=True) == ["漢a"]
    assert _yomi(["漢a", "漢b", "漢c", "漢d"], tmp_path) == []


def test_yomi_cache_of_older_versions_is_kept(tmp_path: Path) -> None:
    import hashlib

    digest = hashlib.sha256("漢a|漢b".encode()).hexdigest()[:16]
    (tmp_path / "ja_yomi_cache.json").write_text(
        json.dumps(
            {
                "_srt_hash": digest,
                "_model": "grok-4.7",
                "_cache_version": 2,
                "1": "よみa",
                "2": "よみb",
            }
        ),
        encoding="utf-8",
    )
    assert _yomi(["漢a", "漢b"], tmp_path) == []


def test_settings_ignore_broken_values_and_migrate_old_defaults(tmp_path: Path) -> None:
    path = tmp_path / "gui_settings.json"
    assert load_settings(path) == {}
    for broken in (b"\xff\xfe\x00", b"{", b"[]"):
        path.write_bytes(broken)
        assert load_settings(path) == {}
    path.write_text(
        json.dumps(
            {
                "tts_speed": "fast",
                "limit": None,
                "tr_limit": 10**12,
                "tr_targets": "en",
                "ja_yomi": 1,
                "voice_id": "eve",
                "tr_batch_size": 8,
                "tr_parallel_requests": 2,
            }
        ),
        encoding="utf-8",
    )
    assert load_settings(path) == {"voice_id": "eve"}
    # A choice made with the new version stays, even when it equals the old default.
    save_settings(path, {"tr_batch_size": 8, "tr_parallel_requests": 2})
    assert load_settings(path)["tr_batch_size"] == 8


@pytest.mark.parametrize(
    "bad", [{"max_speed": 0.5}, {"max_speed": float("nan")}, {"tail_pad_ms": -1}]
)
def test_build_config_rejects_impossible_speed_and_padding(
    tmp_path: Path, bad: dict
) -> None:
    cfg = BuildConfig(
        srt_path=tmp_path / "a.srt",
        lang="ja",
        language_code="ja",
        out_dir=tmp_path,
        voice_id="eve",
        **bad,
    )
    with pytest.raises(ValueError, match=next(iter(bad))):
        cfg.validate()


@pytest.mark.parametrize("content", [b"ID3 not a wav", b"", b"RIFF\x10\0\0\0WAVEfmt "])
def test_unusable_base_wav_is_rejected_before_any_request(
    tmp_path: Path, content: bytes
) -> None:
    srt = _srt(tmp_path / "a.srt", ["漢字"])
    base = tmp_path / "bgm.wav"
    base.write_bytes(content)
    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=tmp_path / "out",
        voice_id="eve",
        base_wav=base,
    )
    with (
        patch(
            "srtspeak.core.pipeline.apply_ja_yomi",
            side_effect=AssertionError("request sent"),
        ),
        pytest.raises(ValueError, match="base WAV"),
    ):
        BuildService(cfg, api_key="k").run()


@pytest.mark.parametrize(
    ("error", "code"),
    [(JaYomiError("api"), 1), (RuntimeError("ffmpeg failed"), 1), (ValueError("x"), 2)],
)
def test_cli_exit_code_of_build_errors(
    tmp_path: Path, error, code: int, capsys
) -> None:
    srt = _srt(tmp_path / "a.srt", ["一"])
    with (
        patch.object(cli, "resolve_api_key", return_value="k"),
        patch.object(cli.BuildService, "run", side_effect=error),
        pytest.raises(SystemExit) as caught,
    ):
        cli.main(["build", "--srt", str(srt), "--lang", "ja", "--voice-id", "eve"])
    assert caught.value.code == code
    assert str(error) in capsys.readouterr().err


def test_perf_lines_are_shown_only_with_verbose(monkeypatch, capsys) -> None:
    monkeypatch.setattr(perf, "_enabled", True)
    cli.main(["languages"])
    perf.log_perf(event="x")
    assert "[perf]" not in capsys.readouterr().err
    cli.main(["--verbose", "languages"])
    perf.log_perf(event="x")
    assert "[perf]" in capsys.readouterr().err


def test_wave_helper_reads_a_real_file(tmp_path: Path) -> None:
    from srtspeak.core.pipeline import _base_wav_format

    path = tmp_path / "ok.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\0" * 400)
    assert _base_wav_format(path) == (2, 44100, 2)
