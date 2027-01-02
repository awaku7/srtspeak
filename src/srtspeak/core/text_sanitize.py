"""Sanitize subtitle text for TTS without mutating stored SRT cues.

Policy: keep emoji; strip kaomoji / chat-face marks only (regex, conservative).
"""

from __future__ import annotations

import re

# Kaomoji only. Ordinary parentheticals such as （税込）, (part-time) or (XS-XL)
# must stay, so every character inside must be one that faces are made of.
_FACE_CHARS = (
    r"\s^＾_＿\-－ー~～=＝*＊+＋;；:：.．,，。･・'’\"`´｀°゜o0OＯTtxXuUwWvVдДωε∀∇△▽▲▼□○●◎◇◆☆★"
    r"≧≦<>＜＞@＠≡≖╹╥◕◡ಠ｡ﾟзｗノﾉ♪♡♥\\/／|｜"
)
# At least one of these is needed: they do not occur in ordinary text.
_FACE_ONLY_CHARS = r"\^＾ωД∀∇△▽≧≦´｀≡╹╥◕◡ಠ｡ﾟ"
_KAOMOJI_RE = re.compile(
    r"(?:"
    r"m\([ \t]?_[ \t]?_[ \t]?\)m"  # m(_ _)m
    # (^^) （・∀・） (*^^*) (´・ω・`)
    rf"|[(（](?=[^()（）]*[{_FACE_ONLY_CHARS}])[{_FACE_CHARS}]{{2,14}}[)）]"
    # eye, mouth, same eye: (T_T) (;_;) (-_-) (@_@) (・_・)
    r"|[(（][*＊=＝\s]*([TtoO0xX;；\-－ー・･@＠•])[_＿.．。]+\1[;；*＊=＝\s]*[)）]"
    r"|[(（][>＞][_＿.．。]+[<＜][)）]"  # (>_<)
    r"|(?<![A-Za-z])orz(?![A-Za-z])"
    r"|(?<![A-Za-z])OTL(?![A-Za-z])"
    r")"
)

_WS_RE = re.compile(r"[ \t\u3000]{2,}")


# The laugh "www" in Japanese text, but not in addresses or names such as "WWF".
# Capitals count only at the end, because "WWWの仕組み" is about the web.
_NOT_LATIN_BEFORE = r"(?<![A-Za-z0-9Ａ-Ｚａ-ｚ０-９./:@_\-])"
_NOT_LATIN_AFTER = r"(?![.]\w|[A-Za-z0-9Ａ-Ｚａ-ｚ０-９/:@_\-])"
_PHRASE_END = r"(?=[\s。、．，…！？!?.,)）」』】<]|$)"
_WRITTEN_LAUGH_RE = re.compile(
    rf"{_NOT_LATIN_BEFORE}(?:[wｗ]{{2,}}{_NOT_LATIN_AFTER}"
    rf"|[wWｗＷ]{{3,}}{_NOT_LATIN_AFTER}{_PHRASE_END})"
    rf"|(?:^|(?<=[ぁ-んァ-ヶー一-龥。！？!?…>（(「『]))[wｗ]{_PHRASE_END}",
    re.MULTILINE,
)


_LAUGH_TAG_RE = re.compile(r"\[(?:laugh|chuckle|giggle)\]", re.IGNORECASE)
_REPEATED_LAUGH_RE = re.compile(r"\[laugh\](?:\s*\[laugh\])+")


def voice_written_laughs(text: str) -> str:
    """Turn "www" in Japanese text into a laugh: a voice would spell it or send nothing.

    Text that already has a laugh gets no second one.
    """
    laugh = "" if _LAUGH_TAG_RE.search(text) else "[laugh]"
    faces = [match.span() for match in _KAOMOJI_RE.finditer(text)]

    def voice(match: re.Match[str]) -> str:
        in_face = any(start <= match.start() < end for start, end in faces)
        return match.group() if in_face else laugh

    return _REPEATED_LAUGH_RE.sub("[laugh]", _WRITTEN_LAUGH_RE.sub(voice, text))


def sanitize_for_tts(text: str, *, collapse_ws: bool = True) -> str:
    """Remove light kaomoji for speakable TTS text. Emoji is kept as-is."""
    if not text:
        return ""
    out = _KAOMOJI_RE.sub("", text)
    if collapse_ws:
        out = _WS_RE.sub(" ", out)
        out = re.sub(r" +([,.;:!?、。！？])", r"\1", out)
        out = out.strip()
    return out


# Drawn as emoji although they are older than the emoji blocks. Notes and plain stars
# are left out: they are ordinary marks in subtitles.
_EMOJI_RE = re.compile(
    "[\U0001f000-\U0001faff\u231a\u231b\u23e9-\u23fa\u25fd\u25fe\u2b1b\u2b1c\u2600-\u2604\u2607-\u2668\u2670-\u27bf\u2b50\u2b55\ufe0f]"
)


def has_emoji(text: str) -> bool:
    return _EMOJI_RE.search(text) is not None


def strip_emoticons_enabled_text(text: str, *, enabled: bool) -> str:
    if not enabled:
        return text
    return sanitize_for_tts(text)


def tts_speak_text(text: str, *, enabled: bool) -> str:
    """Text actually sent to TTS / used in TTS cache key.

    If stripping yields empty, fall back to original so the cue still speaks.
    SRT cue text must remain unchanged by the caller.
    """
    if not enabled:
        return text
    cleaned = sanitize_for_tts(text)
    if cleaned.strip():
        return cleaned
    return text
