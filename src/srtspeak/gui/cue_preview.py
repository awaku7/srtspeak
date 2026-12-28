"""Button that plays one cue of the SRT editor as a build would speak it."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPushButton, QWidget

from srtspeak.core.cancel import CancellationToken
from srtspeak.core.cue_preview import CuePreview
from srtspeak.gui.background import BackgroundCall
from srtspeak.gui.voice_preview import SamplePlayer
from srtspeak.gui.tooltips import explain
from srtspeak.i18n import _

PreviewJob = Callable[[CancellationToken], CuePreview]


class CuePreviewButton(QPushButton):
    """Listen / Cancel / Stop button for one cue at a time.

    *get_job* reads the fields and returns the slow part, or raises ValueError.
    """

    message = Signal(str)
    made = Signal()  # the speech of the cue is in the cache now

    def __init__(
        self,
        get_job: Callable[[], PreviewJob],
        parent: QWidget | None = None,
        *,
        player_factory: Callable[[QObject], SamplePlayer] = SamplePlayer,
    ) -> None:
        super().__init__(parent)
        self._get_job = get_job
        self._player_factory = player_factory
        self._player: SamplePlayer | None = None
        self._token = CancellationToken()
        self._call = BackgroundCall(self)
        self._state = "idle"
        self.setAutoDefault(False)
        explain(
            _(
                "Plays this cue as it is now, also before saving. New text uses the "
                "paid API; a build then reuses the result."
            ),
            self,
        )
        self.clicked.connect(lambda *_args: self._on_clicked())
        self._set_state("idle")

    def _set_state(self, state: str) -> None:
        self._state = state
        self.setText(
            {
                "idle": _("Listen to this cue"),
                "loading": _("Cancel"),
                "playing": _("Stop"),
            }[state]
        )

    def _on_clicked(self) -> None:
        if self._state != "idle":
            self.stop()
            return
        try:
            job = self._get_job()
        except ValueError as exc:
            self.message.emit(str(exc))
            return
        # Check playback first: do not pay for audio that cannot be played.
        if not self._ensure_player():
            return
        self._token = token = CancellationToken()
        self._set_state("loading")
        self.message.emit(_("Making the speech…"))
        self._call.start(lambda: job(token), self._on_ready)

    def stop(self) -> None:
        """Stop playback or the pending request; paid audio stays in the cache."""
        self._token.cancel()
        self._call.cancel()
        state = self._state
        self._set_state("idle")
        if state == "playing" and self._player is not None:
            self._player.stop()
        elif state == "loading":
            self.message.emit("")

    def _on_ready(self, result: object) -> None:
        if not isinstance(result, CuePreview):
            self._set_state("idle")
            self.message.emit(str(result) or type(result).__name__)
            return
        self.made.emit()
        self.message.emit(describe(result))
        if result.silent or self._player is None:
            self._set_state("idle")
            return
        self._set_state("playing")
        self._player.play(result.path)

    def _ensure_player(self) -> bool:
        if self._player is None:
            try:
                player = self._player_factory(self)
            except ImportError as exc:
                self.message.emit(
                    _("Audio playback is not available: {e}").format(e=exc)
                )
                return False
            player.stopped.connect(self._on_stopped)
            player.failed.connect(self._on_failed)
            self._player = player
        problem = self._player.problem()
        if problem:
            self.message.emit(problem)
        return not problem

    def _on_stopped(self) -> None:
        if self._state == "playing":
            self._set_state("idle")

    def _on_failed(self, message: str) -> None:
        self._set_state("idle")
        self.message.emit(message)


def describe(result: CuePreview) -> str:
    if result.silent:
        return _("This cue only has symbols, so Fish Audio leaves it silent.")
    values = {
        "speech": f"{result.duration_ms / 1000:.1f}",
        "window": f"{result.window_ms / 1000:.1f}",
    }
    if result.speedup == 1.0:
        return _("Speech {speech} s, cue {window} s: it fits.").format(**values)
    return _(
        "Speech {speech} s, cue {window} s: played {ratio}× faster to fit."
    ).format(ratio=f"{result.speedup:.2f}", **values)
