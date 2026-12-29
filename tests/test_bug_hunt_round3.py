"""Regression tests for the issues #63 to #73."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import ja_yomi, pipeline, tts_xai
from srtspeak.core.languages import closest_language_code, language_key
from srtspeak.core.models import BuildConfig
from srtspeak.core.srt_parser import (
    Cue,
    SrtEncodingError,
    format_srt,
    parse_srt,
    read_srt_text,
)
from srtspeak.core.srt_translate import _glossary_prompt_block
from srtspeak.core.translate_glossary import load_glossary
from srtspeak.i18n import get_locale, set_locale
from srtspeak.progress_i18n import localize_message, localize_stage


def _srt(path: Path, text: str = "漢字") -> Path:
    path.write_text(format_srt([Cue(1, 0, 1000, text)]), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("value", "key"),
    [
        ("JA", "ja"),
        ("jp", "ja"),
        ("japanese", "ja"),
        ("zh-TW", "zh"),
        ("pt", "pt"),
        ("pt-br", "pt-BR"),
        ("pt_PT", "pt-PT"),
        ("ptpt", "pt-PT"),
        ("ptbr", "pt"),
        ("Custom", "custom"),
    ],
)
def test_language_key(value: str, key: str) -> None:
    assert language_key(value) == key


def test_cli_language_aliases_reach_the_build(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt")
    with patch.object(cli, "_build_one", return_value={}) as build:
        for lang in ("JA", "jp"):
            cli.main(
                ["dry-run", "--srt", str(srt), "--lang", lang, "--voice-id", "JP=eve"]
            )
            kwargs = build.call_args.kwargs
            assert (kwargs["lang"], kwargs["language_code"]) == ("ja", "ja")
            assert kwargs["voice_id"] == "eve"


def test_build_all_rejects_two_srts_for_one_language(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt")
    args = ["build-all", "--dry-run", "--map", f"ja={srt}", "--map", f"jp={srt}"]
    with pytest.raises(SystemExit, match="ja"):
        cli.main(args)


@pytest.mark.parametrize(
    ("text", "encoding"),
    [
        ("Größe ändern", "cp1252"),
        ("español añadir", "cp1252"),
        ("I don’t know", "cp1252"),
        ("“Hello” there", "cp1252"),
        ("Привет, мир", "cp1251"),
        ("안녕하세요", "cp949"),
        ("你好世界", "gbk"),
    ],
)
def test_other_legacy_encodings_are_not_read_as_japanese(
    tmp_path: Path, text: str, encoding: str
) -> None:
    path = tmp_path / "a.srt"
    path.write_bytes(format_srt([Cue(1, 0, 1000, text)]).encode(encoding))
    with pytest.raises(SrtEncodingError, match="UTF-8"):
        read_srt_text(path)


@pytest.mark.parametrize("encoding", ["cp932", "euc_jp"])
@pytest.mark.parametrize("text", ["見て、すごい！", "OKです"])
def test_japanese_legacy_encodings(tmp_path: Path, text: str, encoding: str) -> None:
    path = tmp_path / "a.srt"
    path.write_bytes(format_srt([Cue(1, 0, 1000, text)]).encode(encoding))
    assert parse_srt(read_srt_text(path)[0])[0].text == text


@pytest.mark.parametrize("text", ["東京駅 1号 ♪", "AI技術", "ｺﾝﾆﾁﾊ", "♪～"])
def test_cp932_without_kana(tmp_path: Path, text: str) -> None:
    path = tmp_path / "a.srt"
    path.write_bytes(format_srt([Cue(1, 0, 1000, text)]).encode("cp932"))
    assert parse_srt(read_srt_text(path)[0])[0].text == text


def test_progress_texts_are_translated() -> None:
    before = get_locale()
    set_locale("ja")
    try:
        for message in (
            "en batches through 3/5 waiting for API response... 12s",
            "pt-BR compress index 1, 4",
            "hiragana batch 2/3 done",
            "measure: a.wav",
            "normalize: a.wav",
        ):
            assert localize_message(message) != message
        assert localize_stage("volume") == "音量"
    finally:
        set_locale(before)


def test_japanese_build_progress_never_goes_back(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt")
    percents: list[float] = []
    stages: list[str] = []

    def record(event) -> None:
        percents.append(event.percent)
        stages.append(event.stage)

    def yomi(items, _key):
        return {"cues": [{"index": i["index"], "text": "かんじ"} for i in items]}

    cfg = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        voice_id="leo",
    )

    with (
        patch.object(ja_yomi, "_call_chat_json", yomi),
        patch.object(pipeline, "synthesize_to_file", side_effect=RuntimeError("stop")),
        pytest.raises(Exception),  # noqa: B017 - the end does not matter
    ):
        pipeline.run_build(cfg, api_key="k", progress_cb=record)
    assert "ja_yomi" in stages
    assert percents == sorted(percents)
    assert max(percents) < 50


@pytest.mark.parametrize("failure", [TimeoutError("slow"), None])
def test_voices_falls_back_to_the_builtin_list(failure, capsys) -> None:
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            if failure:
                raise failure
            return b"<html>"

    with (
        patch.object(tts_xai, "_urlopen", lambda *_a, **_k: Response()),
        patch.object(cli, "resolve_api_key", return_value="k"),
    ):
        assert cli.main(["voices"]) == 0
    assert "leo" in capsys.readouterr().out


def test_unwritable_output_is_reported(tmp_path: Path, capsys) -> None:
    srt = _srt(tmp_path / "a.srt")
    with (
        patch.object(cli, "resolve_api_key", return_value="k"),
        patch.object(cli.BuildService, "run", side_effect=PermissionError("denied")),
        pytest.raises(SystemExit) as caught,
    ):
        cli.main(["build", "--srt", str(srt)])
    assert caught.value.code == 1
    assert "denied" in capsys.readouterr().err


def test_glossary_with_bom_and_lower_case_keys(tmp_path: Path) -> None:
    path = tmp_path / "g.json"
    path.write_text(
        '{"do_not_translate": "GRAN", "terms": [{"source": "空", "pt-br": "céu"}]}',
        encoding="utf-8-sig",
    )
    block = _glossary_prompt_block(load_glossary(path), "pt-BR")
    assert '"空" => "céu"' in block
    assert "Do not translate: GRAN" in block


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("en-US", "en"),
        ("zh-Hans", "zh"),
        ("es-419", "es"),
        ("pt-PT", "pt-PT"),
        ("fil", None),
    ],
)
def test_closest_language_code(value: str, code: str | None) -> None:
    assert closest_language_code(value) == code
