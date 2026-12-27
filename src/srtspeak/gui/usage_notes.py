"""What to mind before publishing or selling the audio, with links to the terms."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from srtspeak.i18n import _

LINKS = (
    ("xAI", "https://x.ai/legal/terms-of-service-enterprise"),
    ("Fish Audio", "https://fish.audio/terms/"),
)


def usage_notes() -> list[tuple[str, str]]:
    """Return headings and texts; checked against the services in December 2026."""
    return [
        (
            _("Subtitles"),
            _(
                "Only use text that you may translate and read aloud. Subtitles of "
                "films or of other people's videos need the permission of their owner."
            ),
        ),
        (
            _("Grok voices"),
            _(
                "Under the xAI terms the audio is yours. It contains an inaudible "
                "watermark that identifies it as made with AI."
            ),
        ),
        (
            _("Fish Audio voices"),
            _(
                "Audio made with the paid model s3-pro may be used commercially. The "
                "free model s3-pro-free is for tests and trials: do not use its audio "
                "to earn money or for work."
            ),
        ),
        (
            _("Rights in a voice"),
            _(
                "Do not copy another person's voice without permission. Paying does "
                "not give you the rights in someone else's voice: for commercial use "
                "choose your own voice, one marked “Safe to use” on Fish Audio, or one "
                "whose owner allows it."
            ),
        ),
        (
            _("Say that it is AI"),
            _(
                "Fish Audio encourages you to say that the audio was made with AI. "
                "Video sites may require it, so follow their rules too."
            ),
        ),
    ]


class UsageNotesDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Before you use the audio"))
        self.setMinimumWidth(560)
        parts = [
            f"<p><b>{escape(heading)}</b><br>{escape(text)}</p>"
            for heading, text in usage_notes()
        ]
        links = " / ".join(f'<a href="{url}">{name}</a>' for name, url in LINKS)
        parts.append(f"<p>{escape(_('Terms of the services:'))} {links}</p>")
        closing = _(
            "As of December 2026. Terms change, and this is not legal advice: check "
            "the current terms before you publish or sell the audio."
        )
        parts.append(f"<p>{escape(closing)}</p>")
        self.label = QLabel("".join(parts))
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        self.label.setOpenExternalLinks(True)
        buttons = QDialogButtonBox()
        buttons.addButton(_("Close"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(buttons)
        self.resize(600, layout.heightForWidth(600))
