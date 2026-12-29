"""Short cached voice samples for the GUI voice picker."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from srtspeak.core.cache import cache_key_hex
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.fish_audio import (
    DEFAULT_FISH_MODEL,
    split_speed,
    synthesize_fish_to_file,
)
from srtspeak.core.fish_audio import SAMPLE_RATE as FISH_SAMPLE_RATE
from srtspeak.core.pipeline import _normalize_wav
from srtspeak.core.tts_xai import synthesize_to_file
from srtspeak.core.util import DEFAULT_WORK_DIR, is_audio_file
from srtspeak.core.voices import is_fish_voice

PREVIEW_DIR = DEFAULT_WORK_DIR / "voice_preview"
PREVIEW_SAMPLE_RATE = 48000

# "Hello. I will read your subtitles in this voice." per API language code.
# Japanese is written in hiragana, like the text a build sends after ja_yomi.
PREVIEW_TEXTS: dict[str, str] = {
    "ja": "こんにちは。このこえで、じまくをよみあげます。",
    "en": "Hello. I will read your subtitles in this voice.",
    "pt-BR": "Olá. Vou ler as suas legendas com esta voz.",
    "pt-PT": "Olá. Vou ler as suas legendas com esta voz.",
    "es": "Hola. Leeré tus subtítulos con esta voz.",
    "fr": "Bonjour. Je lirai vos sous-titres avec cette voix.",
    "de": "Hallo. Ich lese Ihre Untertitel mit dieser Stimme vor.",
    "it": "Ciao. Leggerò i tuoi sottotitoli con questa voce.",
    "ko": "안녕하세요. 이 목소리로 자막을 읽어 드리겠습니다.",
    "zh": "你好。我会用这个声音朗读你的字幕。",
    "hi": "नमस्ते। आपके सबटाइटल इस आवाज़ में पढ़े जाएँगे।",
    "ar": "مرحبًا. سأقرأ ترجماتك بهذا الصوت.",
    "ru": "Здравствуйте. Этим голосом будут озвучены ваши субтитры.",
    "tr": "Merhaba. Altyazılarınızı bu sesle okuyacağım.",
    "nl": "Hallo. Ik lees je ondertitels voor met deze stem.",
    "pl": "Dzień dobry. Przeczytam napisy tym głosem.",
    "sv": "Hej. Jag läser upp dina undertexter med den här rösten.",
    "id": "Halo. Saya akan membacakan subtitle Anda dengan suara ini.",
    "vi": "Xin chào. Tôi sẽ đọc phụ đề của bạn bằng giọng này.",
    "th": "สวัสดี เสียงนี้จะใช้อ่านคำบรรยายของคุณ",
}

# Fish Audio gets the subtitles as written, without ja_yomi.
FISH_JA_TEXT = "こんにちは。この声で、字幕を読み上げます。"


@dataclass(frozen=True)
class PreviewRequest:
    voice_id: str
    language_code: str
    tts_speed: float = 1.0
    fish_model: str = DEFAULT_FISH_MODEL

    @property
    def is_fish(self) -> bool:
        return is_fish_voice(self.voice_id)

    @property
    def speeds(self) -> tuple[float, float]:
        """The speed for the API and the tempo to apply to its audio."""
        speed = round(self.tts_speed, 2)
        return split_speed(self.fish_model, speed) if self.is_fish else (speed, 1.0)

    @property
    def text(self) -> str:
        if self.is_fish and self.language_code == "ja":
            return FISH_JA_TEXT
        return PREVIEW_TEXTS.get(self.language_code, PREVIEW_TEXTS["en"])


def preview_path(request: PreviewRequest, *, directory: Path = PREVIEW_DIR) -> Path:
    key = cache_key_hex(
        provider=f"fish_audio/{request.fish_model}" if request.is_fish else "xai_grok",
        voice_id=request.voice_id,
        language_code=request.language_code,
        text=request.text,
        sample_rate=FISH_SAMPLE_RATE if request.is_fish else PREVIEW_SAMPLE_RATE,
        codec="wav",
        tts_speed=request.speeds[0],
        text_normalization=True,
    )
    tempo = request.speeds[1]
    return Path(directory) / (f"{key}.wav" if tempo == 1.0 else f"{key}_x{tempo:g}.wav")


def cached_preview(
    request: PreviewRequest, *, directory: Path = PREVIEW_DIR
) -> Path | None:
    """Return the sample when it can be played without an API request."""
    path = preview_path(request, directory=directory)
    return path if is_audio_file(path) else None


def ensure_preview(
    request: PreviewRequest, *, api_key: str, directory: Path = PREVIEW_DIR
) -> Path:
    """Return the sample, synthesizing it (paid) only when it is not cached."""
    cached = cached_preview(request, directory=directory)
    if cached is not None:
        return cached
    path = preview_path(request, directory=directory)
    tempo = request.speeds[1]
    normal: Path | None = None
    if tempo != 1.0:
        ffmpeg = resolve_ffmpeg().ffmpeg  # before the request
        normal = ensure_preview(
            replace(request, tts_speed=1.0), api_key=api_key, directory=directory
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(handle)
    tmp = Path(tmp_name)
    try:
        if normal is not None:
            tmp.unlink()
            tmp = tmp.with_suffix(".tmp.wav")  # ffmpeg goes by the suffix
            _normalize_wav(
                normal, tmp, sample_rate=FISH_SAMPLE_RATE, ffmpeg=ffmpeg, tempo=tempo
            )
        elif request.is_fish:
            synthesize_fish_to_file(
                text=request.text,
                voice_id=request.voice_id,
                language_code=request.language_code,
                api_key=api_key,
                out_path=tmp,
                model=request.fish_model,
                tts_speed=request.speeds[0],
            )
        else:
            synthesize_to_file(
                text=request.text,
                voice_id=request.voice_id,
                language_code=request.language_code,
                api_key=api_key,
                out_path=tmp,
                sample_rate=PREVIEW_SAMPLE_RATE,
                tts_speed=request.speeds[0],
            )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path
