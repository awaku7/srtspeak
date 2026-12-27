"""TDD: SRT translate merge/validate/cache/multi-target/progress."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak.core.models import TranslateConfig
from srtspeak.core.progress import ProgressEvent
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt
from srtspeak.core.srt_translate import (
    TranslateError,
    budget_chars,
    default_chat_fn,
    merge_translated_cues,
    quality_warnings,
    run_translate,
    validate_structure_lock,
)


def test_default_chat_fn_uses_responses_json_schema() -> None:
    with patch(
        "srtspeak.core.srt_translate.request_responses_text",
        return_value='{"cues":[{"index":1,"text":"Hello"}]}',
    ) as request:
        result = default_chat_fn(
            [{"index": 1, "text": "こんにちは"}],
            target_lang="en",
            source_lang="ja",
            api_key="test-key",
            model="grok-4.7",
        )

    assert result == {"cues": [{"index": 1, "text": "Hello"}]}
    assert request.call_args.kwargs["model"] == "grok-4.7"
    assert request.call_args.kwargs["schema_name"] == "translated_cues"
    assert request.call_args.kwargs["strict"] is True
    assert request.call_args.kwargs["max_output_tokens"] == 32000


def _cues() -> list[Cue]:
    return [
        Cue(1, 0, 1000, "こんにちは"),
        Cue(2, 1000, 2500, "高野山です"),
        Cue(3, 2500, 4000, "今日はいい天気"),
    ]


def test_merge_translated_cues_language_only_delta() -> None:
    src = _cues()
    translated = {
        1: "Hello",
        2: "This is Koyasan",
        3: "Nice weather today",
    }
    out = merge_translated_cues(src, translated)
    validate_structure_lock(src, out)
    assert [c.text for c in out] == [
        "Hello",
        "This is Koyasan",
        "Nice weather today",
    ]
    assert [c.index for c in out] == [1, 2, 3]
    assert [c.start_ms for c in out] == [0, 1000, 2500]


def test_merge_missing_index_raises() -> None:
    src = _cues()
    with pytest.raises(TranslateError, match="index"):
        merge_translated_cues(src, {1: "a", 2: "b"})


def test_merge_empty_text_fail() -> None:
    src = _cues()
    with pytest.raises(TranslateError, match="empty"):
        merge_translated_cues(src, {1: "a", 2: "  ", 3: "c"}, on_empty="fail")


def test_merge_empty_keep_source() -> None:
    src = _cues()
    out = merge_translated_cues(
        src, {1: "a", 2: "", 3: "c"}, on_empty="keep-source"
    )
    assert out[1].text == src[1].text


def test_validate_structure_lock_detects_time_drift() -> None:
    src = _cues()
    bad = [Cue(1, 0, 999, "x"), Cue(2, 1000, 2500, "y"), Cue(3, 2500, 4000, "z")]
    with pytest.raises(TranslateError):
        validate_structure_lock(src, bad)


def test_budget_chars_positive() -> None:
    n = budget_chars(window_ms=2000, language_code="en")
    assert n >= 10


def test_run_translate_multi_target_mock_chat(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    out_dir = tmp_path / "out"
    work = tmp_path / "work"

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {
            "cues": [
                {
                    "index": it["index"],
                    "text": f"{target_lang}:{it['text']}",
                }
                for it in items
            ]
        }

    events: list[ProgressEvent] = []

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en", "pt-BR"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=2,
        length_mode="off",
    )
    result = run_translate(
        cfg,
        api_key="dummy",
        progress_cb=events.append,
        chat_fn=fake_chat,
    )
    assert result["summary"]["ok"] == 2
    assert result["summary"]["failed"] == 0
    en_path = Path(result["targets"]["en"]["path"])
    pt_path = Path(result["targets"]["pt-BR"]["path"])
    assert en_path.is_file()
    assert pt_path.is_file()
    en = parse_srt(en_path.read_text(encoding="utf-8"))
    validate_structure_lock(src_cues, en)
    assert en[0].text.startswith("en:")
    assert events, "progress required"
    percents = [e.percent for e in events]
    assert percents == sorted(percents)
    assert percents[-1] == 100.0




def test_run_translate_does_not_trust_an_output_without_cache(tmp_path: Path) -> None:
    """The output may belong to an older source text with the same timing."""
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    out_dir = tmp_path / "out"
    work = tmp_path / "work"
    # Pre-write translated output as if a previous run finished
    en_dir = out_dir / "en"
    en_dir.mkdir(parents=True)
    out_cues = [
        Cue(1, 0, 1000, "Hello"),
        Cue(2, 1000, 2500, "This is Koyasan"),
        Cue(3, 2500, 4000, "Nice weather today"),
    ]
    (en_dir / "src_en.srt").write_text(format_srt(out_cues), encoding="utf-8")

    calls = {"n": 0}

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        calls["n"] += 1
        return {
            "cues": [
                {"index": it["index"], "text": f"T{it['index']}"} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=10,
        length_mode="off",
        naming="stem",
    )
    report = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    assert calls["n"] == 1
    assert report["targets"]["en"]["cache_hits"] == 0
    # Nothing tells that this file may be replaced, so the result is saved beside it.
    written = Path(report["targets"]["en"]["path"])
    assert written.name == "src_new_en.srt"
    assert "T1" in written.read_text(encoding="utf-8")
    assert (en_dir / "src_en.srt").read_text(encoding="utf-8") == format_srt(out_cues)


def test_run_translate_cache_by_out_name_file(tmp_path: Path) -> None:
    """Cache file lives under out/work/translate/by_out/{tgt}__{out_name}.json."""
    src_cues = _cues()
    srt_path = tmp_path / "GRAN_TENKU_ja.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    out_dir = tmp_path / "out"
    work = tmp_path / "work"

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {
            "cues": [
                {"index": it["index"], "text": f"EN{it['index']}"} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=10,
        length_mode="off",
        naming="gran_tenku",
    )
    run_translate(cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat)
    cache_path = work / "translate" / "by_out" / "en__GRAN_TENKU_en.srt.json"
    assert cache_path.is_file()
    import json
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    assert data["_out_name"] == "GRAN_TENKU_en.srt"
    assert data["1"]["src"] == "こんにちは"
    assert data["1"]["tgt"] == "EN1"


def test_run_translate_cache_zero_api_second_run(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    out_dir = tmp_path / "out"
    work = tmp_path / "work"
    calls = {"n": 0}

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        calls["n"] += 1
        return {
            "cues": [
                {"index": it["index"], "text": f"T{it['index']}"} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=10,
        length_mode="off",
    )
    run_translate(cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat)
    n1 = calls["n"]
    assert n1 >= 1
    run_translate(cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat)
    assert calls["n"] == n1


def test_run_translate_no_cache_ignores_existing(tmp_path: Path) -> None:
    """no_cache=True must re-call Chat even when cache files exist."""
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    out_dir = tmp_path / "out"
    work = tmp_path / "work"
    calls = {"n": 0}

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        calls["n"] += 1
        return {
            "cues": [
                {"index": it["index"], "text": f"T{it['index']}-{calls['n']}"}
                for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=10,
        length_mode="off",
    )
    run_translate(cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat)
    n1 = calls["n"]
    assert n1 >= 1

    cfg_nc = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=out_dir,
        work_dir=work,
        batch_size=10,
        length_mode="off",
        no_cache=True,
    )
    run_translate(cfg_nc, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat)
    assert calls["n"] == n1 * 2


def test_translate_config_no_cache_default_false() -> None:
    cfg = TranslateConfig(
        srt_path=Path("a.srt"),
        source_lang="ja",
        targets=["en"],
        out_dir=Path("o"),
    )
    assert cfg.no_cache is False


def test_run_translate_partial_failure_continue(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        if target_lang == "es":
            raise TranslateError("boom")
        return {
            "cues": [
                {"index": it["index"], "text": f"{target_lang}-{it['index']}"}
                for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en", "es", "fr"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        fail_fast=False,
        length_mode="off",
    )
    result = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    assert result["summary"]["ok"] == 2
    assert result["summary"]["failed"] == 1
    assert result["targets"]["en"]["ok"] is True
    assert result["targets"]["es"]["ok"] is False
    assert Path(result["targets"]["en"]["path"]).is_file()


def test_run_translate_fail_fast(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    seen: list[str] = []

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        seen.append(target_lang)
        if target_lang == "en":
            raise TranslateError("fail-en")
        return {
            "cues": [
                {"index": it["index"], "text": "x"} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en", "fr"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        fail_fast=True,
        length_mode="off",
    )
    result = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    assert "fr" not in seen
    assert result["summary"]["failed"] >= 1


def test_translate_config_rejects_empty_targets() -> None:
    with pytest.raises(ValueError):
        TranslateConfig(
            srt_path=Path("a.srt"),
            source_lang="ja",
            targets=[],
            out_dir=Path("o"),
        ).validate()


def test_translate_config_no_api_key_field() -> None:
    from dataclasses import fields

    names = {f.name for f in fields(TranslateConfig)}
    assert "api_key" not in names


def test_write_reparse_structure_lock(tmp_path: Path) -> None:
    src = _cues()
    translated = merge_translated_cues(
        src, {1: "A", 2: "B", 3: "C"}
    )
    path = tmp_path / "out.srt"
    path.write_text(format_srt(translated), encoding="utf-8")
    again = parse_srt(path.read_text(encoding="utf-8"))
    validate_structure_lock(src, again)

def test_pt_br_and_pt_pt_write_distinct_paths(tmp_path: Path) -> None:
    """BCP-47 variants must not collapse to the same out dir (pt)."""
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {
            "cues": [
                {"index": it["index"], "text": f"{target_lang}-{it['index']}"}
                for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["pt-BR", "pt-PT"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        length_mode="off",
    )
    result = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    p_br = Path(result["targets"]["pt-BR"]["path"])
    p_pt = Path(result["targets"]["pt-PT"]["path"])
    assert p_br != p_pt
    assert p_br.is_file() and p_pt.is_file()
    assert "pt-BR" in str(p_br) or p_br.parent.name == "pt-BR"
    assert "pt-PT" in str(p_pt) or p_pt.parent.name == "pt-PT"
    assert result.get("report_path")


def test_run_translate_accepts_none_progress(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {
            "cues": [
                {"index": it["index"], "text": f"x{it['index']}"} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        length_mode="off",
    )
    result = run_translate(cfg, api_key="k", progress_cb=None, chat_fn=fake_chat)
    assert result["summary"]["ok"] == 1

def test_quality_warnings_identical_and_empty() -> None:
    src = _cues()
    out = [
        Cue(1, 0, 1000, "こんにちは"),
        Cue(2, 1000, 2500, "高野山です"),
        Cue(3, 2500, 4000, "今日はいい天気"),
    ]
    warns = quality_warnings(src, out, identical_ratio_warn=0.5)
    assert any("same as the source" in w for w in warns)

    out_empty = [
        Cue(1, 0, 1000, "Hello"),
        Cue(2, 1000, 2500, "   "),
        Cue(3, 2500, 4000, "x"),
    ]
    warns2 = quality_warnings(src, out_empty)
    assert any("empty" in w for w in warns2)


def test_run_translate_reports_identical_warning(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        # return source text unchanged -> identical warnings
        return {
            "cues": [
                {"index": it["index"], "text": it["text"]} for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        length_mode="off",
    )
    result = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    assert result["targets"]["en"]["ok"] is True
    assert result["targets"]["en"]["warnings"]
    assert result["summary"]["warnings"] >= 1
    assert result["status"] == "ok_with_warnings"


def test_run_translate_batch_error_detail(tmp_path: Path) -> None:
    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {"cues": [{"index": items[0]["index"], "text": "only-one"}]}

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        batch_size=3,
        length_mode="off",
    )
    result = run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=fake_chat
    )
    assert result["targets"]["en"]["ok"] is False
    err = result["targets"]["en"]["errors"][0]
    assert "request 1/1 (cue 1, 2, 3)" in err
    assert "1 cues instead of 3" in err
    assert result["targets"]["en"]["error_detail"]["kind"] == "batch_failure"


def test_run_translate_parallel_requests_refill_freed_worker(tmp_path: Path) -> None:
    import threading
    import time

    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    lock = threading.Lock()
    active = 0
    max_active = 0
    first_batch_active = False
    third_started_before_first_finished = False

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        nonlocal active, max_active, first_batch_active
        nonlocal third_started_before_first_finished
        cue_index = int(items[0]["index"])
        with lock:
            active += 1
            max_active = max(max_active, active)
            if cue_index == 1:
                first_batch_active = True
            if cue_index == 3 and first_batch_active:
                third_started_before_first_finished = True
        try:
            time.sleep({1: 0.4, 2: 0.02, 3: 0.03}[cue_index])
            return {
                "cues": [
                    {"index": item["index"], "text": f"{target_lang}:{item['text']}"}
                    for item in items
                ]
            }
        finally:
            with lock:
                if cue_index == 1:
                    first_batch_active = False
                active -= 1

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        batch_size=1,
        parallel_requests=2,
        length_mode="off",
        heartbeat_s=0.0,
    )
    result = run_translate(
        cfg,
        api_key="dummy",
        progress_cb=lambda _event: None,
        chat_fn=fake_chat,
    )

    assert result["summary"]["ok"] == 1
    assert max_active == 2
    assert third_started_before_first_finished is True
    target = result["targets"]["en"]
    assert target["api_calls"] == 3
    assert target["parallel_requests"] == 2


def test_run_translate_batch_chat_heartbeat(tmp_path: Path) -> None:
    """Chat wait must emit waiting heartbeats (not freeze progress)."""
    import time

    src_cues = _cues()
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    events: list[ProgressEvent] = []

    def slow_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        time.sleep(0.35)
        return {
            "cues": [
                {"index": it["index"], "text": f"{target_lang}:{it['text']}"}
                for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        batch_size=2,
        length_mode="off",
        heartbeat_s=0.1,
    )
    result = run_translate(
        cfg,
        api_key="k",
        progress_cb=events.append,
        chat_fn=slow_chat,
    )
    assert result["summary"]["ok"] == 1
    messages = [e.message for e in events]
    waiting = [m for m in messages if "waiting for API response" in m]
    assert waiting, messages
    # batch phase: current/total are batch counters, not raw cue totals only
    batch_evs = [
        e
        for e in events
        if e.message and "batch" in e.message and "done" not in e.message
    ]
    assert batch_evs, messages
    assert any(e.total >= 1 and e.current >= 1 for e in batch_evs)
    # percents stay non-decreasing overall (allow equal)
    percents = [e.percent for e in events]
    assert percents == sorted(percents)
    assert percents[-1] == 100.0


def test_run_translate_batch_progress_uses_batch_counters(tmp_path: Path) -> None:
    """During batch work, ProgressEvent.current/total reflect batch index."""
    src_cues = _cues()  # 3 cues
    srt_path = tmp_path / "src.srt"
    srt_path.write_text(format_srt(src_cues), encoding="utf-8")
    events: list[ProgressEvent] = []

    def fake_chat(items: list[dict], *, target_lang: str, **_kw: object) -> dict:
        return {
            "cues": [
                {"index": it["index"], "text": f"{target_lang}:{it['text']}"}
                for it in items
            ]
        }

    cfg = TranslateConfig(
        srt_path=srt_path,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        batch_size=2,  # 2 batches for 3 cues
        length_mode="off",
        heartbeat_s=0.0,  # disable wait thread noise
    )
    run_translate(cfg, api_key="k", progress_cb=events.append, chat_fn=fake_chat)
    start_batch = [
        e
        for e in events
        if e.message == "en batch 1/2" or e.message == "en batch 2/2"
    ]
    assert start_batch, [e.message for e in events]
    for e in start_batch:
        assert e.total == 2
        assert e.current in (1, 2)
        assert e.lang == "en"


def test_run_translate_sends_text_without_speech_tags(tmp_path: Path) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n<whisper>秘密</whisper>\n",
        encoding="utf-8",
    )
    sent: list[str] = []

    def chat(items, **_kwargs):  # type: ignore[no-untyped-def]
        sent.extend(item["text"] for item in items)
        return {"cues": [{"index": 1, "text": "Secret"}]}

    run_translate(
        TranslateConfig(
            srt_path=srt,
            source_lang="ja",
            targets=["en"],
            out_dir=tmp_path / "out",
            work_dir=tmp_path / "work",
        ),
        api_key="k",
        progress_cb=lambda _event: None,
        chat_fn=chat,
    )
    assert sent == ["秘密"]


@pytest.mark.parametrize(
    ("mode", "warned", "calls"),
    [("off", False, 1), ("hint", False, 1), ("report-only", True, 1), ("enforce", True, 2)],
)
def test_length_mode_reports_cues_that_stay_too_long(
    tmp_path: Path, mode: str, warned: bool, calls: int
) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(
        format_srt([Cue(1, 0, 1000, "short"), Cue(2, 1000, 2000, "long")]),
        encoding="utf-8",
    )
    requests: list[list[dict]] = []

    def chat(items, **_kwargs):  # type: ignore[no-untyped-def]
        requests.append(items)
        text = {1: "ok", 2: "x" * 80}
        return {"cues": [{"index": i["index"], "text": text[i["index"]]} for i in items]}

    report = run_translate(
        TranslateConfig(
            srt_path=srt,
            source_lang="ja",
            targets=["en"],
            out_dir=tmp_path / "out",
            work_dir=tmp_path / "work",
            length_mode=mode,
        ),
        api_key="k",
        progress_cb=lambda _event: None,
        chat_fn=chat,
    )
    warnings = report["targets"]["en"]["warnings"]
    assert any("too long" in w and "1 of 2 cues" in w and "(cue 2)" in w for w in warnings) is warned
    assert len(requests) == calls
    if mode == "report-only":
        assert "max_chars" not in requests[0][0]
