"""Voice preview: cached samples and the preview button."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from srtspeak.core import voice_preview
from srtspeak.core.languages import list_language_options
from srtspeak.core.tts_xai import TtsError
from srtspeak.core.voice_preview import (
    PREVIEW_TEXTS,
    PreviewRequest,
    cached_preview,
    ensure_preview,
)
from srtspeak.i18n import get_locale, set_locale

LEO = PreviewRequest("leo", "ja")


class FakeTts:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.error: Exception | None = None
        self.release = threading.Event()
        self.release.set()

    def __call__(self, *, out_path: Path, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        assert self.release.wait(5)
        Path(out_path).write_bytes(b"partial")
        if self.error is not None:
            raise self.error
        Path(out_path).write_bytes(b"RIFF\0\0\0\0WAVEdata\2\0\0\0\1\0")


@pytest.fixture
def tts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeTts:
    monkeypatch.chdir(tmp_path)  # the default cache is relative to the cwd
    fake = FakeTts()
    monkeypatch.setattr(voice_preview, "synthesize_to_file", fake)
    return fake


def test_every_language_has_its_own_text() -> None:
    assert set(PREVIEW_TEXTS) == {option.code for option in list_language_options()}


def test_sample_is_synthesized_once_per_combination(tts: FakeTts) -> None:
    path = ensure_preview(LEO, api_key="k")
    assert ensure_preview(LEO, api_key="") == path
    assert len(tts.calls) == 1
    assert tts.calls[0]["text"] == PREVIEW_TEXTS["ja"]

    others = [
        PreviewRequest("eve", "ja"),
        PreviewRequest("leo", "en"),
        PreviewRequest("leo", "ja", 1.2),
    ]
    assert len({path, *(ensure_preview(r, api_key="k") for r in others)}) == 4


def test_failed_synthesis_leaves_no_files(tts: FakeTts) -> None:
    tts.error = TtsError("boom")
    with pytest.raises(TtsError):
        ensure_preview(LEO, api_key="k")
    assert cached_preview(LEO) is None
    assert list(voice_preview.PREVIEW_DIR.iterdir()) == []


# ----- button ---------------------------------------------------------------


@pytest.fixture
def make_button(tts: FakeTts) -> Iterator[Callable[..., Any]]:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from PySide6.QtCore import QObject, Signal

    from srtspeak.gui.voice_preview import VoicePreviewButton

    app = widgets.QApplication.instance() or widgets.QApplication([])
    previous = get_locale()
    set_locale("en")

    class FakePlayer(QObject):
        stopped = Signal()
        failed = Signal(str)

        def __init__(self, parent: QObject) -> None:
            super().__init__(parent)
            self.played: list[Path] = []
            self.current_problem = ""

        def problem(self) -> str:
            return self.current_problem

        def play(self, path: Path) -> None:
            self.played.append(path)

        def stop(self) -> None:
            self.stopped.emit()

    def make(api_key: str = "k", player_factory: Any = FakePlayer) -> Any:
        button = VoicePreviewButton(
            lambda: LEO, lambda: api_key, player_factory=player_factory
        )
        button.errors = []
        button.failed.connect(button.errors.append)

        def wait(condition: Callable[[], bool]) -> None:
            deadline = time.monotonic() + 5
            while not condition():
                assert time.monotonic() < deadline, "timed out"
                app.processEvents()
                time.sleep(0.005)

        button.wait = wait
        return button

    yield make
    set_locale(previous)


def test_button_loads_plays_and_returns_to_idle(make_button, tts: FakeTts) -> None:
    button = make_button()
    assert button.text() == "Preview"
    button.click()
    assert button.text() == "Cancel"
    button.wait(lambda: button.state == "playing")
    assert button.text() == "Stop"
    assert button._player.played == [cached_preview(LEO)]

    button._player.stopped.emit()  # end of the sample
    assert button.state == "idle"

    button.click()  # cached: no loading state, no request
    assert button.state == "playing"
    assert len(tts.calls) == 1
    button.click()
    assert button.state == "idle"
    assert button.errors == []


def test_cancelled_sample_is_not_played_but_is_cached(
    make_button, tts: FakeTts
) -> None:
    button = make_button()
    tts.release.clear()
    button.click()
    button.wait(lambda: len(tts.calls) == 1)
    button.click()
    assert button.state == "idle"

    tts.release.set()
    button.wait(lambda: cached_preview(LEO) is not None)
    button.wait(
        lambda: not any(t.name == "voice-preview" for t in threading.enumerate())
    )
    button.wait(lambda: True)
    assert button.state == "idle"
    assert button._player.played == []


def test_button_reports_problems(make_button, tts: FakeTts) -> None:
    button = make_button(api_key="")
    button.click()
    assert "XAI_API_KEY is not set" in button.errors[0]
    assert tts.calls == []

    button = make_button()
    tts.error = TtsError("TTS HTTP 401")
    button.click()
    button.wait(lambda: bool(button.errors))
    assert button.errors == ["TTS HTTP 401"]
    assert button.state == "idle"

    tts.error = None
    tts.calls.clear()

    def no_audio(_parent: object) -> None:
        raise ImportError("libpulse.so.0")

    button = make_button(player_factory=no_audio)
    button.click()
    assert "libpulse.so.0" in button.errors[0]
    assert tts.calls == []  # not charged for a sample that cannot be played
    assert button.state == "idle"


def test_no_request_is_sent_without_an_output_device(make_button, tts: FakeTts) -> None:
    button = make_button()
    button.click()
    button.wait(lambda: button.state == "playing")
    button.click()
    tts.calls.clear()

    # The device disappears while the player already exists.
    button._player.current_problem = "no device"
    button._get_request = lambda: PreviewRequest("eve", "ja")
    button.click()
    assert (button.state, button.errors, tts.calls) == ("idle", ["no device"], [])


def test_cached_sample_plays_without_api_key(make_button, tts: FakeTts) -> None:
    ensure_preview(LEO, api_key="k")
    button = make_button(api_key="")
    button.click()
    assert button.state == "playing"
    button._player.failed.emit("no device")
    assert (button.state, button.errors) == ("idle", ["no device"])
