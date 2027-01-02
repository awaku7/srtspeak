"""The Japanese laugh "www" becomes a laugh of the voice."""

from __future__ import annotations

from pathlib import Path

import pytest

from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import _apply_readings, dry_run_build
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.text_sanitize import voice_written_laughs


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("まだ早いなwww", "まだ早いな[laugh]"),
        ("アホすぎて…草ｗｗｗ", "アホすぎて…草[laugh]"),
        ("うけるw", "うける[laugh]"),
        ("まじかｗ。", "まじか[laugh]。"),
        ("うわぁwwwマジか", "うわぁ[laugh]マジか"),
        ("ｗｗｗ", "[laugh]"),
        ("www ｗｗ", "[laugh]"),
        ("[chuckle]いいねwww", "[chuckle]いいね"),
        ("WWW。", "[laugh]。"),
        ("ｗ", "[laugh]"),
        ("w。", "[laugh]。"),
        ("<soft>ｗ</soft>", "<soft>[laugh]</soft>"),
        ("うける\nw", "うける\n[laugh]"),
        ("<whisper>いいねww</whisper>", "<whisper>いいね[laugh]</whisper>"),
        # Not a laugh.
        ("www.example.comを見て", "www.example.comを見て"),
        ("https://www.example.com", "https://www.example.com"),
        ("www.日本語.jpを見て", "www.日本語.jpを見て"),
        ("こんにちは（＾ww＾）", "こんにちは（＾ww＾）"),
        ("（＾ww＾）草www", "（＾ww＾）草[laugh]"),
        ("WWWの仕組み", "WWWの仕組み"),
        ("WWFに寄付", "WWFに寄付"),
        ("100Wの電球", "100Wの電球"),
        ("ビタミンW", "ビタミンW"),
        ("W", "W"),
        ("w1の値", "w1の値"),
        ("awwの意味", "awwの意味"),
    ],
)
def test_only_laughs_are_changed(text: str, spoken: str) -> None:
    assert voice_written_laughs(text) == spoken


def _config(tmp_path: Path, **changes: object) -> BuildConfig:
    srt = tmp_path / "a.srt"
    cues = [Cue(1, 0, 1000, "まだ早いなwww"), Cue(2, 1000, 2000, "ｗｗｗ")]
    srt.write_text(format_srt(cues), encoding="utf-8")
    values = {"lang": "ja", "language_code": "ja", **changes}
    return BuildConfig(
        srt_path=srt, out_dir=tmp_path / "o", work_dir=tmp_path / "w", **values
    )


def _spoken(config: BuildConfig) -> list[str]:
    cues = [Cue(1, 0, 1000, "まだ早いなwww"), Cue(2, 1000, 2000, "ｗｗｗ")]
    return [cue.text for cue in _apply_readings(cues, config)[0]]


def test_a_cue_of_laughs_is_voiced(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert _spoken(config) == ["まだ早いな[laugh]", "[laugh]"]
    assert dry_run_build(config)["notices"] == []


def test_setting_and_language(tmp_path: Path) -> None:
    unchanged = ["まだ早いなwww", "ｗｗｗ"]
    assert _spoken(_config(tmp_path, strip_emoticons=False)) == unchanged
    assert _spoken(_config(tmp_path, lang="en", language_code="en")) == unchanged
