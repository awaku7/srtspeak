"""Fish Audio voices: text to speech, the account's voices and registered ones.

A voice ID of the form ``fish:<Fish Audio voice ID>`` selects this service, so
Grok and Fish Audio voices can be mixed within one SRT.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
import wave
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from srtspeak.core import tts_xai
from srtspeak.core.http_retry import TRANSPORT_ERRORS
from srtspeak.core.speech_tags import INLINE_SPEECH_TAG_RE, SPEECH_STYLES
from srtspeak.core.tts_xai import TtsError, _http_get_json, _http_post_bytes
from srtspeak.core.util import DEFAULT_WORK_DIR, has_wav_audio
from srtspeak.core.voices import FISH_PREFIX, VoiceOption, voice_gender
from srtspeak.i18n import _

API_BASE = "https://api.fish.audio"
TTS_URL = f"{API_BASE}/v1/tts"
MODELS_URL = f"{API_BASE}/model"

# The API bills an unknown model name as another paid model, so only these are sent.
FREE_MODEL = "s3-pro-free"
FISH_MODELS = ("s3-pro", FREE_MODEL)
DEFAULT_FISH_MODEL = "s3-pro"
SAMPLE_RATE = 44_100  # the highest rate for WAV
USD_PER_MILLION_BYTES = {"s3-pro": 15.0, FREE_MODEL: 0.0}

# The GUI reads and writes this file in the folder it was started from.
DEFAULT_FISH_VOICES_FILE = Path("fish_voices.json")

_VOICE_ID_RE = re.compile(r"[0-9a-f]{32}")
_VOICE_ID_IN_TEXT_RE = re.compile(
    r"(?<![0-9a-z])[0-9a-f]{32}(?![0-9a-z])", re.IGNORECASE
)
_MAX_PAGES = 10
SEARCH_PAGE_SIZE = 30
SAMPLE_DIR = DEFAULT_WORK_DIR / "voice_preview"
_MAX_SAMPLE_BYTES = 20_000_000

# Same name and meaning in both services.
_SHARED_STYLES = frozenset({"whisper", "emphasis", "soft", "fast", "slow"})
_STYLE_DIRECTIONS = {
    "loud": "speaking loudly",
    "build-intensity": "with growing intensity",
    "decrease-intensity": "with fading intensity",
    "higher-pitch": "in a higher pitch",
    "lower-pitch": "in a lower pitch",
    "sing-song": "in a sing-song tone",
    "singing": "singing",
}
_INLINE_DIRECTIONS = {
    "pause": "break",
    "long-pause": "long-break",
    "breath": "takes a breath",
    "inhale": "inhales",
    "exhale": "exhales",
    "sigh": "sighing",
    "laugh": "laughing",
    "chuckle": "chuckling",
    "giggle": "giggling",
    "cry": "sobbing",
    "hum-tune": "humming a tune",
    "tsk": "tsk",
    "tongue-click": "clicks tongue",
    "lip-smack": "smacks lips",
}
_STYLE_TAG_RE = re.compile(rf"<(/?)({'|'.join(SPEECH_STYLES)})>", re.IGNORECASE)


class FishVoicesError(ValueError):
    """The file of registered voices cannot be used."""


def find_voice_id(text: str) -> str | None:
    """Return ``fish:<ID>`` from an ID or the address of a voice page."""
    match = _VOICE_ID_IN_TEXT_RE.search(text)
    return f"{FISH_PREFIX}{match.group().lower()}" if match else None


def _raw_voice_id(voice_id: str) -> str:
    """Return the ID without its prefix; raise when its form is wrong."""
    raw = voice_id.strip().lower().removeprefix(FISH_PREFIX)
    if not _VOICE_ID_RE.fullmatch(raw):
        raise ValueError(
            _("This is not a Fish Audio voice ID: {voice_id}").format(voice_id=voice_id)
        )
    return raw


def check_voice_id(voice_id: str) -> None:
    """Raise when Fish Audio could not have a voice of this ID."""
    _raw_voice_id(voice_id)


def has_only_symbols(text: str) -> bool:
    """Return True for text such as "♪" or "……".

    Directions are left out: ``[laughing]`` alone makes a sound.
    """
    plain = _STYLE_TAG_RE.sub("", text)
    return "[" not in plain and not any(char.isalnum() for char in plain)


def check_model(model: str) -> str:
    if model not in FISH_MODELS:
        raise ValueError(_("unknown Fish Audio model: {model}").format(model=model))
    return model


def to_fish_text(text: str) -> str:
    """Rewrite xAI speech tags that Fish Audio does not have as directions."""

    def style(match: re.Match[str]) -> str:
        closing, name = match.group(1), match.group(2).lower()
        if name in _SHARED_STYLES:
            return f"<{closing}{name}>"
        if not closing:
            return f"[{_STYLE_DIRECTIONS[name]}] "
        # A direction has no end mark; say so only when more words follow.
        rest = _STYLE_TAG_RE.sub("", text[match.end() :])
        return " [normal voice] " if INLINE_SPEECH_TAG_RE.sub("", rest).strip() else ""

    result = _STYLE_TAG_RE.sub(style, text)
    # Only now: the texts of the directions are not tags themselves.
    return INLINE_SPEECH_TAG_RE.sub(
        lambda match: f"[{_INLINE_DIRECTIONS[match.group()[1:-1].lower()]}]", result
    ).strip()


def split_speed(model: str, speed: float) -> tuple[float, float]:
    """Return the speed to ask the API for and the tempo to apply to its audio.

    The free model only accepts the normal speed, so ffmpeg changes it afterwards.
    """
    return (1.0, speed) if model == FREE_MODEL else (speed, 1.0)


def estimate_fish_cost_usd(texts: Iterable[str], model: str) -> float:
    size = sum(len(text.encode("utf-8")) for text in texts)
    return size / 1_000_000 * USD_PER_MILLION_BYTES[model]


def build_request_body(
    *,
    text: str,
    voice_id: str,
    language_code: str,
    tts_speed: float = 1.0,
    text_normalization: bool = True,
) -> dict[str, Any]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("empty text")
    if len(cleaned) > 15_000:
        raise ValueError("text exceeds 15000 characters")
    body: dict[str, Any] = {
        "text": cleaned,
        "reference_id": _raw_voice_id(voice_id),
        # Without it, Japanese written only in kanji is read as Chinese.
        "language": language_code,
        "normalize": bool(text_normalization),
        "format": "wav",
        "sample_rate": SAMPLE_RATE,
    }
    if tts_speed != 1.0:
        body["prosody"] = {"speed": float(tts_speed)}
    return body


def _with_real_sizes(data: bytes) -> bytes:
    """Rewrite a WAV sent while it was made, whose header has no real length."""
    position, channels, rate = 12, 0, 0
    while position + 8 <= len(data):
        name = data[position : position + 4]
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        start = position + 8
        if name == b"fmt ":
            fields = data[start : start + 16]
            channels = int.from_bytes(fields[2:4], "little")
            rate = int.from_bytes(fields[4:8], "little")
            if fields[:2] != b"\x01\x00" or fields[14:16] != b"\x10\x00":
                return data  # not 16-bit PCM; ffmpeg converts it later
        elif name == b"data":
            if not channels or not rate:
                return data
            pcm = data[start:]
            if 0 < size <= len(pcm):
                return data  # the length is right
            frame = channels * 2
            pcm = pcm[: len(pcm) // frame * frame]
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as out:
                out.setnchannels(channels)
                out.setsampwidth(2)
                out.setframerate(rate)
                out.writeframes(pcm)
            return buffer.getvalue()
        position = start + size + size % 2
    return data


def _silence() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(bytes(2 * SAMPLE_RATE // 5))  # 0.2 seconds
    return buffer.getvalue()


# Stored in place of the speech of a text that cannot be spoken.
SILENCE = _silence()


def is_silence(path: Path) -> bool:
    """Return True when *path*, maybe from the cache, stands for no speech."""
    return path.stat().st_size == len(SILENCE) and path.read_bytes() == SILENCE


def _explain(exc: TtsError, *, model: str = "") -> TtsError:
    """Add what to do to errors that the user can solve."""
    not_found = _("This voice was not found on Fish Audio.")
    hints = {
        401: _("The Fish Audio API key is not accepted. Check FISH_API_KEY."),
        402: (
            _(
                "Fish Audio refused the free model s3-pro-free. The free offer may have "
                "ended, or the API key has reached its spending limit. Check your account "
                "on the Fish Audio website."
            )
            if model == FREE_MODEL
            else _(
                "Fish Audio has no API credit for this model, or the API key has reached "
                "its spending limit. Check your account on the Fish Audio website, or "
                "choose the model s3-pro-free."
            )
        ),
        403: _("This Fish Audio API key may not do this. Check its permissions."),
        404: not_found,
    }
    hint = hints.get(exc.status or 0)
    if exc.status == 400 and "reference not found" in str(exc).lower():
        hint = not_found
    text = f"Fish Audio: {exc}"
    return TtsError(f"{hint}\n{text}" if hint else text, status=exc.status)


def synthesize_fish_to_file(
    *,
    text: str,
    voice_id: str,
    language_code: str,
    api_key: str,
    out_path: Path | str,
    model: str = DEFAULT_FISH_MODEL,
    tts_speed: float = 1.0,
    text_normalization: bool = True,
) -> Path:
    """Synthesize *text*, already in Fish Audio's form, as a 44.1 kHz WAV."""
    check_model(model)
    body = build_request_body(
        text=text,
        voice_id=voice_id,
        language_code=language_code,
        tts_speed=split_speed(model, tts_speed)[0],
        text_normalization=text_normalization,
    )
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        data, status = _http_post_bytes(
            TTS_URL, api_key=api_key, body=body, extra_headers={"model": model}
        )
    except TtsError as exc:
        if exc.status == 400 and "no speakable content" in str(exc).lower():
            path.write_bytes(SILENCE)  # only symbols such as "♪"
            return path
        raise _explain(exc, model=model) from exc
    if not has_wav_audio(data):
        raise TtsError("Fish Audio returned no usable audio", status=status)
    path.write_bytes(_with_real_sizes(data))
    return path


def _voice_from_api(item: Any) -> VoiceOption | None:
    if not isinstance(item, dict):
        return None
    voice_id = find_voice_id(str(item.get("_id") or ""))
    if voice_id is None or item.get("type", "tts") != "tts":
        return None
    if item.get("state", "trained") != "trained":
        return None  # still being made, or failed
    raw_tags = item.get("tags")
    tags = [str(tag).lower() for tag in raw_tags] if isinstance(raw_tags, list) else []
    return VoiceOption(
        voice_id=voice_id,
        name=" ".join(str(item.get("title") or "").split()) or voice_id,
        description="",
        tags=tuple(tags),
    )


def _get(url: str, api_key: str) -> Any:
    try:
        return _http_get_json(url, api_key=api_key)
    except TtsError as exc:
        raise _explain(exc) from exc


def fetch_my_voices(*, api_key: str) -> list[VoiceOption]:
    """Return the finished voices of the account that owns the key."""
    voices: dict[str, VoiceOption] = {}
    for page in range(1, _MAX_PAGES + 1):
        query = urllib.parse.urlencode(
            {"self": "true", "page_size": 100, "page_number": page}
        )
        data = _get(f"{MODELS_URL}?{query}", api_key)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise TtsError("Fish Audio: unexpected voices response")
        for item in items:
            voice = _voice_from_api(item)
            if voice is not None:
                voices[voice.voice_id] = voice
        if len(items) < 100:
            break
    return list(voices.values())


def fetch_voice(voice_id: str, *, api_key: str) -> VoiceOption:
    """Look one voice up, to learn its name and that it can be used."""
    voice = _voice_from_api(_get(f"{MODELS_URL}/{_raw_voice_id(voice_id)}", api_key))
    if voice is None:
        raise TtsError(_("This voice cannot be used for reading text aloud."))
    return voice


@dataclass(frozen=True)
class FoundVoice:
    """A public voice with what helps to choose it."""

    voice: VoiceOption
    languages: tuple[str, ...]
    uses: int
    about: str
    sample_url: str


def _found_voice(item: Any) -> FoundVoice | None:
    voice = _voice_from_api(item)
    if voice is None:
        return None
    languages = item.get("languages")
    uses = item.get("task_count")
    samples = item.get("samples")
    urls = [
        str(sample.get("audio") or "")
        for sample in (samples if isinstance(samples, list) else [])
        if isinstance(sample, dict)
    ]
    return FoundVoice(
        voice=voice,
        languages=tuple(map(str, languages)) if isinstance(languages, list) else (),
        uses=uses if isinstance(uses, int) else 0,
        about=" ".join(str(item.get("description") or "").split())[:500],
        sample_url=next((url for url in urls if url.startswith("https://")), ""),
    )


def search_voices(
    *,
    api_key: str,
    text: str = "",
    language: str = "",
    gender: str = "",
    sort_by: str = "score",
    licensed: bool = False,
    page: int = 1,
) -> tuple[list[FoundVoice], bool]:
    """Search the public voices; also return whether there are more pages."""
    query: dict[str, Any] = {
        "page_size": SEARCH_PAGE_SIZE,
        "page_number": page,
        "sort_by": sort_by,
    }
    if text:
        query["title"] = text  # also matches the description and tags
    if language:
        query["language"] = language
    if gender:
        query["tag"] = gender
    if licensed:
        query["licensed"] = "true"
    data = _get(f"{MODELS_URL}?{urllib.parse.urlencode(query)}", api_key)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise TtsError("Fish Audio: unexpected voices response")
    more = data.get("has_more")
    if not isinstance(more, bool):
        more = len(items) >= SEARCH_PAGE_SIZE
    found = [voice for voice in map(_found_voice, items) if voice is not None]
    return found, more


def fetch_sample(url: str, *, directory: Path = SAMPLE_DIR) -> Path:
    """Return the public sample of a voice, downloading it once.

    It is on another server, so the API key is not sent.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https":
        raise TtsError(_("The sample cannot be downloaded: {error}").format(error=url))
    suffix = Path(parts.path).suffix.lower()
    if suffix not in (".mp3", ".wav", ".opus", ".ogg", ".m4a", ".flac"):
        suffix = ".mp3"
    # Without the query, which may hold a signature that changes.
    name = hashlib.sha256(f"{parts.netloc}{parts.path}".encode()).hexdigest()
    path = Path(directory) / f"fish_{name[:32]}{suffix}"
    if path.is_file() and path.stat().st_size:
        return path
    request = urllib.request.Request(url, headers={"User-Agent": "srtspeak"})
    try:
        with tts_xai._urlopen(request, timeout=tts_xai.CONNECT_TIMEOUT_S) as response:
            data = response.read(_MAX_SAMPLE_BYTES + 1)
        if not 0 < len(data) <= _MAX_SAMPLE_BYTES:
            raise OSError(f"{len(data)} bytes")
        path.parent.mkdir(parents=True, exist_ok=True)
        # A stopped download may still be running for the same voice.
        handle, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        os.close(handle)
        tmp = Path(tmp_name)
        try:
            tmp.write_bytes(data)
            try:
                tmp.replace(path)
            except PermissionError:
                if not path.is_file():  # else Windows is playing the other one
                    raise
        finally:
            tmp.unlink(missing_ok=True)
    except TRANSPORT_ERRORS as exc:
        raise TtsError(
            _("The sample cannot be downloaded: {error}").format(error=exc)
        ) from exc
    return path


def load_fish_voices(path: Path = DEFAULT_FISH_VOICES_FILE) -> list[VoiceOption]:
    """Return the registered voices; an absent file means none."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise FishVoicesError(
            _("The file of Fish Audio voices cannot be read: {path} ({error})").format(
                path=path, error=exc
            )
        ) from exc
    entries = data.get("voices") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        entries = [None]
    voices: dict[str, VoiceOption] = {}
    for entry in entries:
        voice_id = (
            find_voice_id(str(entry.get("id") or ""))
            if isinstance(entry, dict)
            else None
        )
        if voice_id is None:
            raise FishVoicesError(
                _("The file of Fish Audio voices has an unusable entry: {path}").format(
                    path=path
                )
            )
        gender = entry.get("gender")
        voices[voice_id] = VoiceOption(
            voice_id=voice_id,
            name=" ".join(str(entry.get("name") or "").split()) or voice_id,
            description="",
            tags=(gender,) if gender in ("male", "female") else (),
        )
    return list(voices.values())


def save_fish_voices(
    voices: Iterable[VoiceOption], path: Path = DEFAULT_FISH_VOICES_FILE
) -> None:
    entries = []
    for voice in voices:
        entry = {"id": _raw_voice_id(voice.voice_id), "name": voice.name}
        gender = voice_gender(voice)
        if gender is not None:
            entry["gender"] = gender
        entries.append(entry)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps({"voices": entries}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def registered_voices(gender: str | None = None) -> list[VoiceOption]:
    """Registered voices for a list; ones of unknown gender are always included."""
    try:
        voices = load_fish_voices()
    except FishVoicesError:
        return []  # the dialog that edits the file tells what is wrong
    if gender in (None, "all"):
        return voices
    return [voice for voice in voices if voice_gender(voice) in (None, gender)]


def voice_name(voice_id: str) -> str:
    """Return the registered name of a Fish Audio voice, else the ID."""
    if voice_id.startswith(FISH_PREFIX):
        for voice in registered_voices():
            if voice.voice_id == voice_id:
                return voice.name
    return voice_id
