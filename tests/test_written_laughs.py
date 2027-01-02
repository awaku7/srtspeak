"""The Japanese laugh "www" is not read aloud."""

from __future__ import annotations

from pathlib import Path

import pytest

from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import _apply_readings, dry_run_build
from srtspeak.core.srt_parser import Cue, format_srt
from srtspeak.core.text_sanitize import drop_written_laughs


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("まだ早いなwww", "まだ早いな"),
        ("アホすぎて…草ｗｗｗ", "アホすぎて…草"),
        ("うけるw", "うける"),
        ("まじかｗ。", "まじか。"),
        ("うわぁwwwマジか", "うわぁマジか"),
        ("ｗｗｗ", ""),
        ("WWW。", "。"),
        ("ｗ", ""),
        ("w。", "。"),
        ("<soft>ｗ</soft>", "<soft></soft>"),
        ("うける\nw", "うける\n"),
        ("<whisper>いいねww</whisper>", "<whisper>いいね</whisper>"),
        # Not a laugh.
        ("www.example.comを見て", "www.example.comを見て"),
        ("https://www.example.com", "https://www.example.com"),
        ("WWWの仕組み", "WWWの仕組み"),
        ("WWFに寄付", "WWFに寄付"),
        ("100Wの電球", "100Wの電球"),
        ("ビタミンW", "ビタミンW"),
        ("W", "W"),
        ("w1の値", "w1の値"),
        ("awwの意味", "awwの意味"),
    ],
)
def test_only_laughs_are_removed(text: str, spoken: str) -> None:
    assert drop_written_laughs(text) == spoken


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


def test_a_cue_of_laughs_is_silent(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert _spoken(config) == ["まだ早いな", "…"]
    (notice,) = dry_run_build(config)["notices"]
    assert "2" in notice


def test_setting_and_language(tmp_path: Path) -> None:
    unchanged = ["まだ早いなwww", "ｗｗｗ"]
    assert _spoken(_config(tmp_path, strip_emoticons=False)) == unchanged
    assert _spoken(_config(tmp_path, lang="en", language_code="en")) == unchanged


def test_emoji_beside_a_laugh_are_kept(tmp_path: Path) -> None:
    texts = ["www😀", "www ❤️", "ｗｗｗ☀️", "www⏰", "www♪", "ｗ", "[laugh]www"]
    cues = [Cue(n, n * 1000, n * 1000 + 1000, t) for n, t in enumerate(texts, 1)]
    spoken = [cue.text.strip() for cue in _apply_readings(cues, _config(tmp_path))[0]]
    assert spoken == ["😀", "❤️", "☀️", "⏰", "…", "…", "[laugh]"]
