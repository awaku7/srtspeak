"""Regression tests for the issues #89 to #96."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import pipeline, srt_translate, translate_glossary
from srtspeak.core.models import TranslateConfig
from srtspeak.core.speech_profiles import (
    CueSpeechProfile,
    load_speech_profiles,
    save_srt_with_profiles,
)
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt
from srtspeak.core.tts_xai import TtsError


def _cues(*texts: str) -> list[Cue]:
    return [Cue(i, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts, 1)]


def _write(path: Path, *texts: str) -> Path:
    path.write_text(format_srt(_cues(*texts)), encoding="utf-8")
    return path


def _translate(source: Path, *, word: str = "line", **options) -> dict:
    def chat(items, **_kwargs):
        return {
            "cues": [
                {"index": i["index"], "text": f"{word} {i['text']}"} for i in items
            ]
        }

    config = TranslateConfig(
        srt_path=source,
        source_lang="ja",
        targets=["en"],
        out_dir=source.parent / "tr",
        work_dir=source.parent / "work",
        **options,
    )
    report = srt_translate.run_translate(
        config, api_key="k", progress_cb=lambda _e: None, chat_fn=chat
    )
    return report["targets"]["en"]


def _texts(path: str | Path) -> list[str]:
    return [c.text for c in parse_srt(Path(path).read_text(encoding="utf-8"))]


def test_an_untouched_translation_is_replaced(tmp_path: Path) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    first = _translate(source)
    # As written on Windows by older versions.
    path = Path(first["path"])
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    second = _translate(source, word="new", no_cache=True)
    assert second["path"] == first["path"]
    assert second["warnings"] == []
    assert _texts(path) == ["new x", "new y"]


@pytest.mark.parametrize("recorded", [True, False])
def test_an_edited_translation_is_kept(tmp_path: Path, recorded: bool) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    path = Path(_translate(source)["path"])
    if not recorded:  # translated by an older version
        for record in (tmp_path / "work").rglob("*.written.json"):
            record.unlink()
    cues = parse_srt(path.read_text(encoding="utf-8"))
    cues[0] = replace(cues[0], text="by hand")
    path.write_text(format_srt(cues), encoding="utf-8")

    again = _translate(source)
    assert _texts(path) == ["by hand", "line y"]
    assert Path(again["path"]).name == "a_ja_new_en.srt"
    assert _texts(again["path"]) == ["line x", "line y"]
    assert "a_ja_new_en.srt" in again["warnings"][0]
    # The next run replaces its own file and creates no more.
    assert _translate(source, word="z", no_cache=True)["path"] == again["path"]
    assert len(list(path.parent.glob("*.srt"))) == 2


def test_an_older_untouched_translation_is_recognized(tmp_path: Path) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    path = _translate(source)["path"]
    for record in (tmp_path / "work").rglob("*.written.json"):
        record.unlink()
    assert _translate(source, word="new", no_cache=True)["path"] == path
    assert _texts(path) == ["new x", "new y"]


def test_speech_settings_of_a_translation_stay_usable(tmp_path: Path) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    path = Path(_translate(source)["path"])
    profiles = {2: CueSpeechProfile(voice_id="eve")}
    text = path.read_text(encoding="utf-8")
    save_srt_with_profiles(path, text, profiles)

    same = _translate(source)  # nothing changed: no second file is needed
    assert (same["path"], same["warnings"]) == (str(path), [])
    assert load_speech_profiles(path) == profiles

    other = _translate(source, word="new", no_cache=True)
    assert other["path"] != str(path)
    assert load_speech_profiles(path) == profiles


def test_a_trial_of_the_first_cues_keeps_edits_too(tmp_path: Path) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    path = Path(_translate(source, limit=1)["path"])
    assert path.name == "a_ja_en_first1.srt"
    path.write_text(format_srt(_cues("by hand")), encoding="utf-8")
    again = Path(_translate(source, limit=1)["path"])
    assert again.name == "a_ja_new_en_first1.srt"
    assert _texts(path) == ["by hand"]


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        '{"terms": {"a": "b"}}',
        '{"terms": ["a"]}',
        '{"do_not_translate": {"a": 1}}',
    ],
)
@pytest.mark.parametrize("option", ["--out", "--merge"])
def test_an_unusable_glossary_is_refused_before_paying(
    tmp_path: Path, content: str, option: str, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _write(tmp_path / "a_ja.srt", "x")
    glossary = tmp_path / "g.json"
    glossary.write_text(content, encoding="utf-8")
    args = ["glossary-suggest", "--srt", str(source), "--to", "en"]
    args += [option, str(glossary)]
    if option == "--merge":
        args += ["--out", str(tmp_path / "new.json")]
    with (
        patch.dict(os.environ, {"XAI_API_KEY": "k"}),
        patch.object(translate_glossary, "_call_glossary_chat") as paid,
    ):
        assert cli.main(args) == 2
    paid.assert_not_called()
    assert "glossary" in capsys.readouterr().err
    assert glossary.read_text(encoding="utf-8") == content


def test_glossary_suggestion_accepts_overlaps_and_a_single_word(tmp_path: Path) -> None:
    source = tmp_path / "a_ja.srt"
    cues = [Cue(1, 0, 5000, "山"), Cue(2, 1000, 2000, "川")]
    source.write_text(format_srt(cues), encoding="utf-8")
    glossary = tmp_path / "g.json"
    glossary.write_text('{"do_not_translate": "ABC"}', encoding="utf-8")
    answer = {"terms": [{"source": "山", "en": "mountain"}]}
    args = ["glossary-suggest", "--srt", str(source), "--to", "en"]
    with (
        patch.dict(os.environ, {"XAI_API_KEY": "k"}),
        patch.object(translate_glossary, "_call_glossary_chat", return_value=answer),
    ):
        assert cli.main([*args, "--out", str(glossary)]) == 0
    saved = json.loads(glossary.read_text(encoding="utf-8"))
    assert saved["do_not_translate"] == ["ABC"]
    assert saved["terms"] == answer["terms"]


def _build_all(tmp_path: Path, failing: set[str], error: Exception) -> tuple[int, dict]:
    maps = []
    for lang in ("en", "fr", "de"):
        maps += ["--map", f"{lang}={_write(tmp_path / f'{lang}.srt', 'x')}"]

    def run_build(config, **_kwargs):
        if config.lang in failing:
            raise error
        return {"status": "ok", "lang": config.lang}

    out = tmp_path / "out"
    out.mkdir()
    (out / "summary.json").write_text('{"status": "ok"}', encoding="utf-8")
    with (
        patch.dict(os.environ, {"XAI_API_KEY": "k"}),
        patch.object(pipeline, "run_build", run_build),
    ):
        code = cli.main(["build-all", *maps, "--out", str(out)])
    return code, json.loads((out / "summary.json").read_text(encoding="utf-8"))


def test_build_all_continues_after_a_failure(tmp_path: Path) -> None:
    code, summary = _build_all(tmp_path, {"fr"}, TtsError("HTTP 500"))
    assert code == 1
    assert summary["status"] == "partial"
    assert summary["languages"] == ["en", "de"]
    assert summary["errors"] == {"fr": "HTTP 500"}


def test_build_all_reports_that_everything_failed(tmp_path: Path) -> None:
    code, summary = _build_all(tmp_path, {"en", "fr", "de"}, TtsError("HTTP 500"))
    assert (code, summary["status"], len(summary["errors"])) == (1, "error", 3)


def test_build_all_stops_when_no_language_can_work(tmp_path: Path) -> None:
    error = cli.FFmpegNotFoundError("no ffmpeg")
    code, summary = _build_all(tmp_path, {"en", "fr", "de"}, error)
    assert (code, list(summary["errors"])) == (2, ["en"])


def test_formatting_in_tts_text_is_not_sent() -> None:
    cues, profiles = pipeline._use_tts_text(
        _cues("a", "b"),
        {
            1: CueSpeechProfile(tts_text="<i>Hi</i> <whisper>you</whisper> [sigh]"),
            2: CueSpeechProfile(tts_text="<i></i>", style="soft"),
        },
    )
    assert [c.text for c in cues] == ["Hi <whisper>you</whisper> [sigh]", "b"]
    assert profiles[2].style == "soft"


_GUI = """
import sys
from PySide6.QtWidgets import QApplication, QMainWindow
from srtspeak import cli

def check(*_args):
    app = QApplication.instance()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, QMainWindow))
    print(window.tabs.tabText(1), window._selected_targets())
    window.tr_srt_edit.setText(sys.argv[2])
    window._refresh_cue_count(window.tr_srt_edit, window.tr_cue_label)
    print(window.tr_cue_label.text())
    window._tr_clear_targets()
    window._save_current_settings()
    return 0

QApplication.exec = staticmethod(check)
raise SystemExit(cli.main(["--locale", sys.argv[1], "gui"]))
"""


def test_gui_locale_targets_and_overlapping_cues(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    source = tmp_path / "a_ja.srt"
    cues = [Cue(1, 0, 5000, "a"), Cue(2, 1000, 2000, "b")]
    source.write_text(format_srt(cues), encoding="utf-8")
    root = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "SRTSPEAK_LOCALE": "en",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")]),
    }

    def start(locale: str) -> list[str]:
        done = subprocess.run(
            [sys.executable, "-c", _GUI, locale, str(source)],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.splitlines()

    first = start("ja")
    assert first[0] == "翻訳 ['en', 'pt-BR']"
    assert first[1].endswith("2")
    assert start("en")[0] == "Translate []"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("line x", "<i>line x</i>"),
        ("00:00:01,900", "00:00:01,800"),
        ("\n2\n00:00:02,000 --> 00:00:02,900\nline y\n", ""),
    ],
)
def test_other_edits_of_an_older_translation_are_kept(
    tmp_path: Path, old: str, new: str
) -> None:
    source = _write(tmp_path / "a_ja.srt", "x", "y")
    path = Path(_translate(source)["path"])
    for record in (tmp_path / "work").rglob("*.written.json"):
        record.unlink()
    text = path.read_text(encoding="utf-8")
    assert old in text
    edited = text.replace(old, new)
    path.write_text(edited, encoding="utf-8")
    assert Path(_translate(source)["path"]).name == "a_ja_new_en.srt"
    assert path.read_text(encoding="utf-8") == edited
