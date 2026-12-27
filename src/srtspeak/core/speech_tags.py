"""xAI speech tags: ``<whisper>...</whisper>`` and ``[pause]``."""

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

# Tags for a single moment, written where it happens.
INLINE_SPEECH_TAGS = (
    "pause",
    "long-pause",
    "breath",
    "inhale",
    "exhale",
    "sigh",
    "laugh",
    "chuckle",
    "giggle",
    "cry",
    "hum-tune",
    "tsk",
    "tongue-click",
    "lip-smack",
)
INLINE_SPEECH_TAG_RE = re.compile(
    rf"\[(?:{'|'.join(INLINE_SPEECH_TAGS)})\]", re.IGNORECASE
)

# HTML tags with or without attributes, and WebVTT voices, languages
# and times. Text such as
# "1 < 2 and 3 > 2" is not a tag.
_MARKUP = (
    r"/?[A-Za-z][\w.:-]*(?:\s+[^<>]*=[^<>]*|\s*/?)>"
    r"|(?:v|lang)(?:\.[\w.]+)?\s[^<>]+>"
    r"|\d{2}:[\d:.]+>"
)
_OVERRIDE = r"\{\\[^{}]*\}"  # SubStation codes such as {\an8}
_ANY_TAG_RE = re.compile(rf"<(?:{_MARKUP})|{_OVERRIDE}")
_NON_SPEECH_TAG_RE = re.compile(
    rf"<(?!/?(?:{'|'.join(SPEECH_STYLES)})>)(?:{_MARKUP})|{_OVERRIDE}"
)


def has_removable_tags(text: str) -> bool:
    """Return True when *text* has formatting other than speech tags."""
    return _NON_SPEECH_TAG_RE.search(text) is not None


def strip_tags(text: str, *, keep_speech_tags: bool) -> str:
    """Remove formatting tags, optionally keeping supported speech tags."""
    pattern = _NON_SPEECH_TAG_RE if keep_speech_tags else _ANY_TAG_RE
    return pattern.sub("", text)
