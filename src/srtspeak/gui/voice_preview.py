"""Button that synthesizes and plays a short sample of the selected voice."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QPushButton, QWidget

from srtspeak.core.voice_preview import PreviewRequest, cached_preview, ensure_preview
from srtspeak.gui.tooltips import explain
from srtspeak.i18n import _


class SamplePlayer(QObject):
    """Thin QtMultimedia wrapper, created on first use."""

    stopped = Signal()
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        # Imported late: some Linux systems lack the audio libraries, and the
        # rest of the GUI must still work there.
        from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

        self._devices = QMediaDevices
        self._stopped_state = QMediaPlayer.PlaybackState.StoppedState
        self._output = QAudioOutput(self)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._output)
        self._player.playbackStateChanged.connect(self._on_state)
        self._player.errorOccurred.connect(self._on_error)

    def problem(self) -> str:
        """Return why nothing can be played right now, or an empty string."""
        if self._devices.defaultAudioOutput().isNull():
            return _("No audio output device was found.")
        return ""

    def play(self, path: Path) -> None:
        # The device may have changed or gone since the sample was requested.
        problem = self.problem()
        if problem:
            self.failed.emit(problem)
            return
        self._output.setDevice(self._devices.defaultAudioOutput())
        self._player.setSource(QUrl.fromLocalFile(str(path.resolve())))
        self._player.play()

    def stop(self) -> None:
        self._player.stop()

    def _on_state(self, state: object) -> None:
        if state == self._stopped_state:
            self.stopped.emit()

    def _on_error(self, _error: object, message: str) -> None:
        self.failed.emit(message or _("The audio could not be played."))


class VoicePreviewButton(QPushButton):
    """Preview / Cancel / Stop button for one voice sample at a time."""

    failed = Signal(str)
    _ready = Signal(int, object, str)  # run number, path or None, error text

    def __init__(
        self,
        get_request: Callable[[], PreviewRequest],
        get_api_key: Callable[[], str],
        parent: QWidget | None = None,
        *,
        player_factory: Callable[[QObject], SamplePlayer] = SamplePlayer,
    ) -> None:
        super().__init__(parent)
        self._get_request = get_request
        self._get_api_key = get_api_key
        self._player_factory = player_factory
        self._player: SamplePlayer | None = None
        self._state = "idle"
        self._run = 0
        explain(
            _(
                "Plays a short sample. The first preview of each voice, language and "
                "speed uses the paid TTS API; after that it plays from the cache."
            ),
            self,
        )
        self.clicked.connect(self._on_clicked)
        self._ready.connect(self._on_ready, Qt.ConnectionType.QueuedConnection)
        self._set_state("idle")

    @property
    def state(self) -> str:
        return self._state

    def _set_state(self, state: str) -> None:
        self._state = state
        self.setText(
            {"idle": _("Preview"), "loading": _("Cancel"), "playing": _("Stop")}[state]
        )

    def _on_clicked(self, *_args: object) -> None:
        if self._state == "idle":
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        self.stop()
        try:
            request = self._get_request()
        except ValueError as exc:
            self.failed.emit(str(exc))
            return
        # Check playback first: do not pay for a sample that cannot be played.
        if not self._ensure_player():
            return
        path = cached_preview(request)
        if path is not None:
            self._play(path)
            return
        api_key = self._get_api_key()
        if not api_key:
            self.failed.emit(
                _("Enter the API key in “Fish Audio voices…” first.")
                if request.is_fish
                else _(
                    "XAI_API_KEY is not set.\n"
                    "Set the environment variable or enter the key above."
                )
            )
            return
        self._set_state("loading")
        # Daemon: a pending request must not keep the app from exiting.
        threading.Thread(
            target=self._load,
            args=(self._run, request, api_key),
            name="voice-preview",
            daemon=True,
        ).start()

    def stop(self) -> None:
        """Stop playback, or ignore the pending result (it is still cached)."""
        self._run += 1
        was_playing = self._state == "playing"
        self._set_state("idle")
        if was_playing and self._player is not None:
            self._player.stop()

    def _load(self, run: int, request: PreviewRequest, api_key: str) -> None:
        path: Path | None = None
        error = ""
        try:
            path = ensure_preview(request, api_key=api_key)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            error = str(exc) or type(exc).__name__
        try:
            self._ready.emit(run, path, error)
        except RuntimeError:
            pass  # the window was closed meanwhile

    def _on_ready(self, run: int, path: object, error: str) -> None:
        if run != self._run:
            return
        if isinstance(path, Path):
            self._play(path)
            return
        self._set_state("idle")
        self.failed.emit(error)

    def _ensure_player(self) -> bool:
        if self._player is None:
            try:
                player = self._player_factory(self)
            except ImportError as exc:
                self.failed.emit(
                    _("Audio playback is not available: {e}").format(e=exc)
                )
                return False
            player.stopped.connect(self._on_player_stopped)
            player.failed.connect(self._on_player_failed)
            self._player = player
        problem = self._player.problem()
        if problem:
            self.failed.emit(problem)
        return not problem

    def _play(self, path: Path) -> None:
        self._set_state("playing")
        self._player.play(path)

    def _on_player_stopped(self) -> None:
        if self._state == "playing":
            self._set_state("idle")

    def _on_player_failed(self, message: str) -> None:
        if self._state == "playing":
            self._set_state("idle")
            self.failed.emit(message)
