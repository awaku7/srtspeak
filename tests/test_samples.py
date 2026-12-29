"""Sample subtitles that come with srtspeak."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from srtspeak.cli import main
from srtspeak.core.samples import SAMPLE_LANGUAGES, copy_sample
from srtspeak.core.speech_length import spoken_seconds
from srtspeak.core.speech_profiles import load_speech_profiles
from srtspeak.core.srt_parser import parse_srt

_ROOT = Path(__file__).resolve().parents[1]


def _cues(path: Path):  # type: ignore[no-untyped-def]
    return parse_srt(path.read_text(encoding="utf-8"))


def test_samples_match_each_other_and_show_one_fast_cue(tmp_path: Path) -> None:
    samples = {code: _cues(copy_sample(code, tmp_path)) for code in SAMPLE_LANGUAGES}
    times = {
        code: [(c.index, c.start_ms, c.end_ms) for c in cues]
        for code, cues in samples.items()
    }
    assert times["ja"] == times["en"]
    for code, cues in samples.items():
        fast = [
            c.index
            for c in cues
            if spoken_seconds(c.text, code) * 1000 / (c.end_ms - c.start_ms) > 1.25
        ]
        assert fast == [13], code
        assert 55_000 < cues[-1].end_ms < 65_000


def test_speakers_have_their_own_voices(tmp_path: Path) -> None:
    for code in SAMPLE_LANGUAGES:
        profiles = load_speech_profiles(copy_sample(code, tmp_path))
        voices = {i for i, profile in profiles.items() if profile.voice_id}
        assert voices == set(range(1, 17, 2))
        assert profiles[11].style == "whisper"
        assert (profiles[10].tts_text or "").endswith("[laugh]")


def test_an_edited_copy_is_kept(tmp_path: Path) -> None:
    path = copy_sample("ja", tmp_path / "new")
    path.write_text("mine", encoding="utf-8")
    assert copy_sample("ja", tmp_path / "new").read_text(encoding="utf-8") == "mine"


def test_command(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["sample"]) == 0
    assert [Path(p).name for p in capsys.readouterr().out.split()] == [
        "sample_ja.srt",
        "sample_en.srt",
    ]
    assert (tmp_path / "out" / "samples" / "sample_en.srt").is_file()
    (tmp_path / "file").write_text("")
    assert main(["sample", "--out", "file"]) == 1


def test_samples_are_packaged() -> None:
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = project["tool"]["setuptools"]["package-data"]["srtspeak"]
    assert "samples/*.srt" in data


_SCRIPT = """
import json, os, sys
from PySide6.QtWidgets import QApplication, QMainWindow
import srtspeak.gui.app as app_module

def run():
    w = next(x for x in QApplication.instance().topLevelWidgets() if isinstance(x, QMainWindow))
    w.out_edit.setText("made")
    actions = w.sample_btn.menu().actions()
    out = [[a.text() for a in actions]]
    for action in actions:
        action.trigger()
        out.append([w.srt_edit.text(), w._current_code(w.lang_combo), w.cue_count_label.text()])
    print(json.dumps(out))
    sys.stdout.flush()
    os._exit(0)

QApplication.exec = staticmethod(run)
app_module.main()
"""


def test_button(tmp_path: Path) -> None:
    pytest.importorskip("PySide6.QtWidgets")
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=tmp_path,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "SRTSPEAK_LOCALE": "en",
            "PYTHONPATH": os.pathsep.join(
                str(Path(p).resolve()) for p in sys.path if p
            ),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.stdout, result.stderr
    names, *chosen = json.loads(result.stdout.splitlines()[-1])
    assert sorted(names) == ["English", "Japanese"]
    assert sorted(code for _path, code, _count in chosen) == ["en", "ja"]
    for path, code, count in chosen:
        assert (
            Path(path) == (tmp_path / "made/samples" / f"sample_{code}.srt").resolve()
        )
        assert "16" in count
