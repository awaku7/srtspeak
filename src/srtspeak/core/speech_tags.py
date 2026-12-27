"""xAI wrapping speech tags such as ``<whisper>...</whisper>``."""

from __future__ import annotations

import re

# Wrapping tags supported by the xAI Text to Speech API.
SPEECH_STYLES = (
    "soft",
    "whisper",
    "loud",
    "build-intensity",
    "decrease-intensity",
    "higher-pitch",
    "lower-pitch",
    "slow",
    "fast",
    "sing-song",
    "singing",
    "emphasis",
)

_ANY_TAG_RE = re.compile(r"<[^>]+>")
_NON_SPEECH_TAG_RE = re.compile(rf"<(?!/?(?:{'|'.join(SPEECH_STYLES)})>)[^>]+>")


def has_removable_tags(text: str) -> bool:
    """Return True when *text* has HTML-like tags other than speech tags."""
    return _NON_SPEECH_TAG_RE.search(text) is not None


def strip_tags(text: str, *, keep_speech_tags: bool) -> str:
    """Remove HTML-like tags, optionally keeping supported speech tags."""
    pattern = _NON_SPEECH_TAG_RE if keep_speech_tags else _ANY_TAG_RE
    return pattern.sub("", text)
