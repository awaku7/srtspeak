"""Spoken-length estimates and length goals for translations."""

from __future__ import annotations

from pathlib import Path

import pytest

from srtspeak.core.models import TranslateConfig
from srtspeak.core.speech_length import matching_chars, spoken_seconds
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.srt_translate import run_translate


def test_japanese_length_counts_morae_not_characters() -> None:
    kana = spoken_seconds("こうやさんにいきます", "ja")
    kanji = spoken_seconds("高野山に行きます", "ja")
    assert kanji == pytest.approx(kana, rel=0.2)
    assert spoken_seconds("きょう", "ja") < spoken_seconds("きよう", "ja")
    assert spoken_seconds("[pause]、。…", "ja") == 0


def test_matching_chars_makes_both_sides_take_the_same_time() -> None:
    text = "今日は高野山の歴史をご紹介します。"
    chars = matching_chars(text, "ja", "en")
    assert spoken_seconds("x" * chars, "en") == pytest.approx(
        spoken_seconds(text, "ja"), abs=0.1
    )
    assert matching_chars("", "ja", "en") == 1


def _run(tmp_path: Path, cues: list[Cue], chat, **kwargs):
    srt = tmp_path / "a.srt"
    srt.write_text(format_srt(cues), encoding="utf-8")
    cfg = TranslateConfig(
        srt_path=srt,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        **kwargs,
    )
    return run_translate(cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=chat)


def test_hint_asks_for_the_source_length_even_with_a_long_display_time(
    tmp_path: Path,
) -> None:
    seen: list[dict] = []

    def chat(items, **_kw):
        seen.extend(items)
        return {"cues": [{"index": i["index"], "text": "Hello there"} for i in items]}

    report = _run(
        tmp_path,
        [Cue(1, 0, 20_000, "こんにちは"), Cue(2, 20_000, 21_000, "漢" * 40)],
        chat,
    )
    short, crowded = seen
    # 20 s would allow 272 characters; "こんにちは" takes about 0.7 s.
    assert short["target_chars"] < 15
    assert short["target_chars"] <= short["max_chars"] < 20
    # The display time still limits a source that is itself too long.
    assert crowded["target_chars"] == crowded["max_chars"] == 13
    assert report["targets"]["en"]["speech_length_ratio"] > 0


def test_enforce_shortens_all_long_cues_of_a_batch_in_one_request(
    tmp_path: Path,
) -> None:
    calls: list[list[int]] = []

    def chat(items, **_kw):
        calls.append([i["index"] for i in items])
        text = "x" * 200 if len(calls) == 1 else "short"
        return {"cues": [{"index": i["index"], "text": text} for i in items]}

    cues = [Cue(i, i * 5000, i * 5000 + 5000, "こんにちは") for i in range(1, 4)]
    report = _run(tmp_path, cues, chat, length_mode="enforce")
    assert calls == [[1, 2, 3], [1, 2, 3]]
    assert "x" not in Path(report["targets"]["en"]["path"]).read_text(encoding="utf-8")
