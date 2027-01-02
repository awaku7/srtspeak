"""xAI Grok unary TTS client (stdlib urllib only)."""

from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from srtspeak.core.http_retry import TRANSPORT_ERRORS, send_with_retry
from srtspeak.core.util import has_wav_audio
from srtspeak.core.voices import VoiceOption, normalize_voice_id, voice_gender
from srtspeak.i18n import _

API_BASE = "https://api.x.ai/v1"
TTS_URL = f"{API_BASE}/tts"
VOICES_URL = f"{API_BASE}/tts/voices"

CONNECT_TIMEOUT_S = 30.0
READ_TIMEOUT_S = 180.0
# Waits before asking again when a successful answer holds no audio.
EMPTY_AUDIO_RETRY_S = (1.0, 2.0)


class TtsError(RuntimeError):
    """TTS HTTP or validation failure."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class NoAudioError(TtsError):
    """The service reported success but sent no audio."""


@dataclass(frozen=True)
class TtsRequest:
    text: str
    voice_id: str
    language_code: str
    sample_rate: int = 48000
    codec: str = "wav"
    tts_speed: float = 1.0
    text_normalization: bool = True


def build_tts_request_body(
    *,
    text: str,
    voice_id: str,
    language_code: str,
    sample_rate: int = 48000,
    codec: str = "wav",
    tts_speed: float = 1.0,
    text_normalization: bool = True,
) -> dict[str, Any]:
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("empty text")
    if len(cleaned) > 15_000:
        raise ValueError("text exceeds 15000 characters")
    if (
        isinstance(tts_speed, bool)
        or not isinstance(tts_speed, (int, float))
        or not math.isfinite(float(tts_speed))
        or not 0.7 <= float(tts_speed) <= 1.5
    ):
        raise ValueError("tts_speed must be between 0.7 and 1.5")
    return {
        "text": cleaned,
        "voice_id": normalize_voice_id(voice_id),
        "language": language_code,
        "speed": float(tts_speed),
        "text_normalization": bool(text_normalization),
        "output_format": {
            "codec": codec,
            "sample_rate": int(sample_rate),
        },
    }


def _auth_headers(api_key: str) -> dict[str, str]:
    key = api_key.strip()
    if not key:
        raise TtsError("empty api key", status=None)
    return {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "*/*",
    }


def _urlopen(req: urllib.request.Request, *, timeout: float) -> Any:
    return urllib.request.urlopen(req, timeout=timeout)


def _read_error_body(exc: urllib.error.HTTPError) -> str:
    try:
        data = exc.read()
        if not data:
            return ""
        text = data.decode("utf-8", errors="replace")
        # never echo secrets; body should not contain key but strip auth-ish tokens
        return text[:500]
    except OSError:
        return ""


def _http_post_bytes(
    url: str,
    *,
    api_key: str,
    body: dict[str, Any],
    timeout: float = READ_TIMEOUT_S,
    extra_headers: dict[str, str] | None = None,
) -> tuple[bytes, int]:
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {**_auth_headers(api_key), **(extra_headers or {})}

    def _send() -> tuple[bytes, int]:
        req = urllib.request.Request(
            url,
            data=payload,
            headers=headers,
            method="POST",
        )
        with _urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode())
            data = resp.read()
        if status != 200:
            raise TtsError(f"TTS unexpected status {status}", status=status)
        if not data:
            raise NoAudioError("TTS empty body", status=status)
        return data, status

    try:
        return send_with_retry(_send)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        detail = _read_error_body(exc)
        msg = f"TTS HTTP {status}"
        if detail:
            msg = f"{msg}: {detail}"
        raise TtsError(msg, status=status) from exc
    except urllib.error.URLError as exc:
        raise TtsError(f"TTS network error: {exc.reason}") from exc
    except TRANSPORT_ERRORS as exc:
        raise TtsError(f"TTS network error: {exc}") from exc


def request_wav(
    url: str,
    *,
    api_key: str,
    body: dict[str, Any],
    service: str,
    extra_headers: dict[str, str] | None = None,
) -> tuple[bytes, int]:
    """POST *body* and return WAV data; ask again when it holds no audio."""
    for delay in (*EMPTY_AUDIO_RETRY_S, None):
        try:
            data, status = _http_post_bytes(
                url, api_key=api_key, body=body, extra_headers=extra_headers
            )
        except NoAudioError as exc:  # not even a header
            data, status = b"", exc.status or 200
        if has_wav_audio(data):
            return data, status
        if delay is not None:
            time.sleep(delay)
    raise NoAudioError(
        _("{service} sent no audio, although it reported success.").format(
            service=service
        ),
        status=status,
    )


def _http_get_json(
    url: str,
    *,
    api_key: str,
    timeout: float = CONNECT_TIMEOUT_S,
) -> Any:
    headers = _auth_headers(api_key)
    # GET should not force Content-Type application/json body
    headers = {
        "Authorization": headers["Authorization"],
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", None) or resp.getcode())
            raw = resp.read()
            if status != 200:
                raise TtsError(f"voices HTTP {status}", status=status)
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = _read_error_body(exc)
        raise TtsError(
            f"voices HTTP {exc.code}" + (f": {detail}" if detail else ""),
            status=int(exc.code),
        ) from exc
    except urllib.error.URLError as exc:
        raise TtsError(f"voices network error: {exc.reason}") from exc
    except (*TRANSPORT_ERRORS, ValueError) as exc:
        raise TtsError(f"voices response unusable: {exc}") from exc


def synthesize_to_file(
    *,
    text: str,
    voice_id: str,
    language_code: str,
    api_key: str,
    out_path: Path | str,
    sample_rate: int = 48000,
    codec: str = "wav",
    tts_speed: float = 1.0,
    text_normalization: bool = True,
) -> tuple[Path, dict[str, Any]]:
    """POST /v1/tts and write raw audio bytes to *out_path*."""
    body = build_tts_request_body(
        text=text,
        voice_id=voice_id,
        language_code=language_code,
        sample_rate=sample_rate,
        codec=codec,
        tts_speed=tts_speed,
        text_normalization=text_normalization,
    )
    if codec == "wav":
        data, status = request_wav(TTS_URL, api_key=api_key, body=body, service="xAI")
    else:
        data, status = _http_post_bytes(TTS_URL, api_key=api_key, body=body)
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path, {"status": status, "bytes": len(data), "url": TTS_URL}


def fetch_voices(*, api_key: str) -> list[VoiceOption]:
    """GET /v1/tts/voices and return normalized VoiceOption list."""
    data = _http_get_json(VOICES_URL, api_key=api_key)
    items: list[Any]
    if isinstance(data, dict):
        items = data.get("voices") or data.get("data") or []
    elif isinstance(data, list):
        items = data
    else:
        raise TtsError("unexpected voices response shape")
    out: list[VoiceOption] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        vid = item.get("voice_id") or item.get("id") or item.get("name")
        if not vid:
            continue
        name = str(item.get("name") or vid)
        desc = str(item.get("description") or item.get("desc") or "")
        tags_raw = item.get("tags") or item.get("labels") or ()
        if isinstance(tags_raw, dict):
            tags = tuple(str(k) for k in tags_raw)
        elif isinstance(tags_raw, (list, tuple)):
            tags = tuple(str(t) for t in tags_raw)
        else:
            tags = ()
        out.append(
            VoiceOption(
                voice_id=normalize_voice_id(str(vid)),
                name=name,
                description=desc,
                tags=tags,
            )
        )
    if not out:
        raise TtsError("voices list empty")
    return out


def merge_voice_catalog(
    builtin: list[VoiceOption],
    live: list[VoiceOption] | None,
) -> list[VoiceOption]:
    """Use live entries, filling metadata omitted by the API from builtins."""
    by_id: dict[str, VoiceOption] = {v.voice_id: v for v in builtin}
    if live:
        for voice in live:
            previous = by_id.get(voice.voice_id)
            if previous is None:
                by_id[voice.voice_id] = voice
                continue
            name = voice.name
            if name.casefold() == voice.voice_id.casefold():
                name = previous.name
            tags = voice.tags or previous.tags
            gender = voice_gender(previous)
            if gender is not None and voice_gender(voice) is None and voice.tags:
                tags = (gender, *tags)
            by_id[voice.voice_id] = VoiceOption(
                voice_id=voice.voice_id,
                name=name,
                description=voice.description or previous.description,
                tags=tags,
            )
    return sorted(by_id.values(), key=lambda v: v.voice_id)
