"""User-defined readings: words that are spoken in another way than written.

The file keeps one list per language: ``{"ja": {"高野山": "こうやさん"}}``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from srtspeak.core.languages import normalize_language_code
from srtspeak.core.speech_tags import INLINE_SPEECH_TAG_RE, SPEECH_STYLES
from srtspeak.i18n import _

# The GUI reads and writes this file in the folder it was started from.
DEFAULT_READINGS_FILE = Path("readings.json")

Readings = dict[str, dict[str, str]]

_TAG = rf"{INLINE_SPEECH_TAG_RE.pattern}|</?(?:{'|'.join(SPEECH_STYLES)})>"

# Scripts written without spaces, or (Korean) with endings attached to a word.
_UNSPACED = (
    r"\u0e00-\u0eff\u1000-\u109f\u1100-\u11ff\u1780-\u17ff\u3005-\u3007"
    r"\u3040-\u30ff\u3130-\u318f\u31f0-\u31ff\u3400-\u9fff\uac00-\ud7af"
    r"\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff"
)
# A letter, digit or combining mark of a script that separates words by spaces.
_SPACED = rf"(?:[^\W{_UNSPACED}]|[\u0300-\u036f\u064b-\u065f\u0900-\u0963])"


class ReadingsError(ValueError):
    """The file of readings, or one of its entries, cannot be used."""


def _shape_error(path: Path) -> ReadingsError:
    return ReadingsError(
        _(
            "The readings file must look like "
            '{{"ja": {{"written": "spoken"}}}}: {path}'
        ).format(path=path)
    )


def check_entries(entries: Mapping[str, str]) -> dict[str, str]:
    """Return trimmed entries; raise when one is empty or given twice."""
    result: dict[str, str] = {}
    seen: set[str] = set()
    for word, reading in entries.items():
        written, spoken = " ".join(word.split()), " ".join(reading.split())
        if not written or not spoken:
            raise ReadingsError(
                _("Enter both the word and its reading: {word}").format(
                    word=written or spoken or "—"
                )
            )
        if written.casefold() in seen:
            raise ReadingsError(
                _("The word is registered twice: {word}").format(word=written)
            )
        seen.add(written.casefold())
        result[written] = spoken
    return result


def load_readings(path: Path) -> Readings:
    """Return the entries by language code."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise ReadingsError(
            _("The readings file was not found: {path}").format(path=path)
        ) from exc
    except (OSError, ValueError) as exc:
        raise ReadingsError(
            _("The readings file cannot be read: {path} ({error})").format(
                path=path, error=exc
            )
        ) from exc
    if not isinstance(data, dict):
        raise _shape_error(path)
    readings: Readings = {}
    for language, entries in data.items():
        if not isinstance(entries, dict) or not all(
            isinstance(reading, str) for reading in entries.values()
        ):
            raise _shape_error(path)
        code = normalize_language_code(language)
        # "pt" and "pt-BR" are the same language.
        readings[code] = check_entries({**readings.get(code, {}), **entries})
    return readings


def save_readings(path: Path, readings: Mapping[str, Mapping[str, str]]) -> None:
    data = {code: dict(entries) for code, entries in readings.items() if entries}
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def reading_replacer(entries: Mapping[str, str]) -> Callable[[str], str]:
    """Return a function that puts the readings into a text.

    The longest word wins, replaced text is not searched again, and speech tags
    stay as they are. "Go" does not match inside "Google", but words of scripts
    without spaces match anywhere: "高野山" is found in "高野山駅".
    """
    if not entries:
        return lambda text: text
    words = sorted(entries, key=len, reverse=True)
    patterns = []
    for word in words:
        pattern = r"\s+".join(re.escape(part) for part in word.split())
        if re.match(_SPACED, word[0]):
            pattern = rf"(?<!{_SPACED}){pattern}"
        if re.match(_SPACED, word[-1]):
            pattern = rf"{pattern}(?!{_SPACED})"
        patterns.append(f"({pattern})")
    regex = re.compile("|".join([_TAG, *patterns]), re.IGNORECASE)

    def spoken(match: re.Match[str]) -> str:
        if match.lastindex is None:
            return match.group()  # a speech tag
        return entries[words[match.lastindex - 1]]

    return lambda text: regex.sub(spoken, text)
