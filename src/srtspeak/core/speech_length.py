"""Rough spoken-length estimates used to match translations to their source."""

from __future__ import annotations

import math
import re

from srtspeak.core.speech_tags import INLINE_SPEECH_TAG_RE, strip_tags

# Characters per second of ordinary narration. Japanese counts morae instead.
CHARS_PER_SEC: dict[str, float] = {
    "ja": 8.0,
    "en": 16.0,
    "pt": 15.0,
    "es": 15.0,
    "fr": 15.0,
    "de": 15.0,
    "it": 15.0,
    "zh": 6.5,
    "ko": 6.5,
    "default": 14.0,
}
_JA_MORAE_PER_SEC = 7.5
_JA_KANJI_MORAE = 1.8  # average reading length of one kanji
_JA_OTHER_MORAE = 2.0  # digits and Latin letters: "3" -> san, "A" -> ee

# How far a translation may exceed the length that matches the source.
LENGTH_TOLERANCE = 1.25
_MIN_CHARS = 8

_SILENT_RE = re.compile(
    r"\[[^\]]*\]|[\s、。，．・…!！?？「」『』（）()\"'“”‘’,.:;：；〜~♪\-—–]"
)
_KANJI_RE = re.compile(r"[\u3400-\u9fff々〆]")
_KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa\u30fc]")
_SMALL_KANA_RE = re.compile(r"[ぁぃぅぇぉゃゅょァィゥェォャュョ]")


def _primary(language_code: str) -> str:
    return language_code.split("-", 1)[0].lower()


def chars_per_second(language_code: str) -> float:
    return CHARS_PER_SEC.get(_primary(language_code), CHARS_PER_SEC["default"])


def without_tags(text: str) -> str:
    """Return the words of *text*: tags are not read aloud."""
    return INLINE_SPEECH_TAG_RE.sub(
        "", strip_tags(text, keep_speech_tags=False)
    ).strip()


def spoken_seconds(text: str, language_code: str) -> float:
    """Estimate how long *text* takes to say at an ordinary pace."""
    text = without_tags(text)
    if _primary(language_code) != "ja":
        return len(" ".join(text.split())) / chars_per_second(language_code)
    spoken = _SILENT_RE.sub("", text)
    kanji = len(_KANJI_RE.findall(spoken))
    kana = len(_KANA_RE.findall(spoken))
    morae = (
        kanji * _JA_KANJI_MORAE
        + kana
        - len(_SMALL_KANA_RE.findall(spoken))
        + (len(spoken) - kanji - kana) * _JA_OTHER_MORAE
    )
    return max(0.0, morae) / _JA_MORAE_PER_SEC


def matching_chars(text: str, source_lang: str, target_lang: str) -> int:
    """Return how many target characters take as long to say as *text*."""
    seconds = spoken_seconds(text, source_lang)
    if _primary(target_lang) == "ja":
        # Written Japanese mixes kana and kanji: about 1.3 morae per character.
        chars = seconds * _JA_MORAE_PER_SEC / 1.3
    else:
        chars = seconds * chars_per_second(target_lang)
    return max(1, round(chars))


def max_matching_chars(target_chars: int) -> int:
    return max(_MIN_CHARS, math.ceil(target_chars * LENGTH_TOLERANCE))
