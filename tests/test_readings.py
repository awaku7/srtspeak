"""Registered readings: matching, the file, the build and the GUI."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import ja_yomi, pipeline
from srtspeak.core.models import BuildConfig
from srtspeak.core.readings import (
    ReadingsError,
    load_readings,
    reading_replacer,
    save_readings,
)
from srtspeak.core.speech_profiles import CueSpeechProfile, save_speech_profiles
from srtspeak.core.srt_parser import Cue, format_srt


@pytest.mark.parametrize(
    ("entries", "text", "expected"),
    [
        (
            {"高野山": "こうやさん"},
            "高野山駅から高野山へ。",
            "こうやさん駅からこうやさんへ。",
        ),
        # The longest word wins, and the result is not searched again.
        (
            {"山": "やま", "高野山": "こうや山"},
            "山と高野山",
            "やまとこうや山",
        ),
        ({"a": "b", "b": "a"}, "a b", "b a"),
        (
            {"SNS": "エスエヌエス"},
            "SNSで見たsnsとSNSX",
            "エスエヌエスで見たエスエヌエスとSNSX",
        ),
        ({"Go": "go lang"}, "Go, Google and Go's", "go lang, Google and go lang's"),
        ({"é": "x"}, "été é", "été x"),
        ({"Acme Mobile": "Acme Mobull"}, "ACME\nMobile!", "Acme Mobull!"),
        ({"C++": "see plus plus"}, "C++ and VC++", "see plus plus and VC++"),
        ({"서울": "서 울"}, "서울은", "서 울은"),
        ({"राम": "x"}, "राम रामा", "x रामा"),
        ({"a\\1": "\\g<0>"}, "a\\1", "\\g<0>"),
        # Speech tags are instructions, not text.
        (
            {"sigh": "S", "whisper": "W", "soft": "F"},
            "[sigh]sigh <whisper>whisper</whisper>",
            "[sigh]S <whisper>W</whisper>",
        ),
        ({}, "そのまま", "そのまま"),
    ],
)
def test_words_are_replaced(entries: dict, text: str, expected: str) -> None:
    assert reading_replacer(entries)(text) == expected


def test_many_words() -> None:
    entries = {f"word{i}": f"r{i}" for i in range(500)}
    assert reading_replacer(entries)("word499 word4 word5000") == "r499 r4 word5000"


def test_file_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "readings.json"
    save_readings(path, {"ja": {"高野山": "こうやさん"}, "en": {}})
    assert load_readings(path) == {"ja": {"高野山": "こうやさん"}}
    path.write_text('\ufeff{"pt": {" a  b ": "c"}, "JA": {}}', encoding="utf-8")
    assert load_readings(path) == {"pt-BR": {"a b": "c"}, "ja": {}}


@pytest.mark.parametrize(
    "content",
    [
        "{broken",
        "[]",
        '{"高野山": "こうやさん"}',
        '{"ja": {"a": 1}}',
        '{"ja": {"": "a"}}',
        '{"ja": {"a": " "}}',
        '{"en": {"Go": "a", "go": "b"}}',
        '{"xx": {}}',
    ],
)
def test_unusable_files_stop_before_paying(
    tmp_path: Path, content: str, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "r.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        load_readings(path)
    srt = _srt(tmp_path, "x")
    args = ["build", "--srt", str(srt), "--lang", "ja", "--readings", str(path)]
    with (
        patch.dict(os.environ, {"XAI_API_KEY": "k"}),
        patch.object(pipeline, "run_build") as paid,
        pytest.raises(SystemExit) as stopped,
    ):
        cli.main([*args, "--out", str(tmp_path / "out")])
    assert stopped.value.code == 2
    paid.assert_not_called()
    assert "error: " in capsys.readouterr().err


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ReadingsError, match="not found"):
        load_readings(tmp_path / "none.json")


def _srt(folder: Path, *texts: str) -> Path:
    path = folder / "a_ja.srt"
    cues = [Cue(i, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts, 1)]
    path.write_text(format_srt(cues), encoding="utf-8")
    return path


def test_build_speaks_the_readings(tmp_path: Path) -> None:
    srt = _srt(tmp_path, "高野山へ行く", "海", "字幕", "高野山")
    before = srt.read_bytes()
    save_speech_profiles(
        srt, {3: CueSpeechProfile(tts_text="[breath]高野山", style="soft")}
    )
    path = tmp_path / "r.json"
    save_readings(path, {"ja": {"高野山": "こうやさん"}, "en": {"海": "x"}})
    config = BuildConfig(
        srt_path=srt,
        lang="ja",
        language_code="ja",
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        readings_path=path,
    )
    asked: list[str] = []
    spoken: list[str] = []

    def yomi(items, _key):
        asked.extend(i["text"] for i in items)
        return {
            "cues": [
                {
                    "index": i["index"],
                    "text": i["text"].replace("行", "い").replace("海", "うみ"),
                }
                for i in items
            ]
        }

    def synthesize(cues, *_args, speech_profiles, **_kwargs):
        for cue in cues:
            text, _speed, _voice = pipeline._cue_tts_settings(
                cue, config, speech_profiles, voice_id="leo"
            )
            spoken.append(text)
        raise pipeline.TtsError("stop")

    with (
        patch.object(ja_yomi, "_call_chat_json", yomi),
        patch.object(
            pipeline,
            "_parallel_synthesize_missing",
            synthesize,
        ),
        pytest.raises(pipeline.TtsError),
    ):
        pipeline.run_build(config, api_key="k")
    # Cues without kanji after the replacement need no paid conversion.
    assert asked == ["こうやさんへ行く", "海"]
    assert spoken == [
        "こうやさんへいく",
        "うみ",
        "<soft>[breath]こうやさん</soft>",
        "こうやさん",
    ]
    assert srt.read_bytes() == before


def test_dry_run_reports_how_many_cues_used_readings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    srt = _srt(tmp_path, "高野山", "海")
    path = tmp_path / "r.json"
    save_readings(path, {"ja": {"高野山": "こうやさん"}})
    out = tmp_path / "out"
    args = ["dry-run", "--srt", str(srt), "--lang", "ja", "--out", str(out)]
    assert cli.main([*args, "--readings", str(path)]) == 0
    assert "Readings were used in 1 cues" in capsys.readouterr().out
    report = json.loads((out / "ja" / "report.json").read_text(encoding="utf-8"))
    assert report["reading_cues"] == 1
    assert report["total_chars"] == len("こうやさん海")


@pytest.fixture
def dialog_class():  # type: ignore[no-untyped-def]
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from srtspeak.gui.readings_dialog import ReadingsDialog

    app = QApplication.instance() or QApplication([])
    yield ReadingsDialog
    app.processEvents()


def test_dialog_saves_one_language(dialog_class, tmp_path: Path) -> None:
    path = tmp_path / "readings.json"
    readings = {"ja": {"山": "やま"}, "en": {"nginx": "engine x"}}
    save_readings(path, readings)
    dialog = dialog_class(path, readings, "ja", "Japanese")
    dialog.show()
    dialog._add()
    # The text is still in the open cell editor when Save is pressed.
    from PySide6.QtWidgets import QLineEdit

    dialog.table.findChild(QLineEdit).setText("高野山")
    dialog.table.item(1, 1).setText(" こうやさん ")
    assert dialog._save() is True
    assert load_readings(path) == {
        "ja": {"山": "やま", "高野山": "こうやさん"},
        "en": {"nginx": "engine x"},
    }


def test_dialog_refuses_incomplete_and_double_entries(
    dialog_class, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, text: shown.append(text))
    path = tmp_path / "readings.json"
    dialog = dialog_class(path, {}, "en", "English")
    dialog.table.item(0, 0).setText("Go")
    assert dialog._save() is False
    dialog.table.item(0, 1).setText("go")
    dialog._append("GO", "x")
    assert dialog._save() is False
    dialog._append("Go", "y")
    assert dialog._save() is False
    assert len(shown) == 3 and "Go" in shown[2]
    assert not path.exists()


def test_dialog_asks_before_losing_changes(
    dialog_class, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QMessageBox

    asked: list[str] = []
    answer = QMessageBox.StandardButton.Cancel

    def question(_parent, _title, text, *_args):
        asked.append(text)
        return answer

    monkeypatch.setattr(QMessageBox, "question", question)
    path = tmp_path / "readings.json"
    dialog = dialog_class(path, {"ja": {"山": "やま"}}, "ja", "Japanese")
    dialog.show()
    dialog.table.selectRow(0)
    dialog._delete()
    dialog.reject()
    assert dialog.isVisible() and len(asked) == 1
    answer = QMessageBox.StandardButton.Save
    dialog.reject()
    assert not dialog.isVisible()
    assert load_readings(path) == {}

    untouched = dialog_class(path, {}, "ja", "Japanese")
    untouched.show()
    untouched.reject()
    assert not untouched.isVisible() and len(asked) == 2
