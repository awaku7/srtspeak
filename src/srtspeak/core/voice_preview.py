"""Short cached voice samples for the GUI voice picker."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from srtspeak.core.cache import cache_key_hex
from srtspeak.core.tts_xai import synthesize_to_file
from srtspeak.core.util import DEFAULT_WORK_DIR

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


@dataclass(frozen=True)
class PreviewRequest:
    voice_id: str
    language_code: str
    tts_speed: float = 1.0

    @property
    def text(self) -> str:
        return PREVIEW_TEXTS.get(self.language_code, PREVIEW_TEXTS["en"])


def preview_path(request: PreviewRequest, *, directory: Path = PREVIEW_DIR) -> Path:
    key = cache_key_hex(
        provider="xai_grok",
        voice_id=request.voice_id,
        language_code=request.language_code,
        text=request.text,
        sample_rate=PREVIEW_SAMPLE_RATE,
        codec="wav",
        tts_speed=round(request.tts_speed, 2),
        text_normalization=True,
    )
    return Path(directory) / f"{key}.wav"


def cached_preview(
    request: PreviewRequest, *, directory: Path = PREVIEW_DIR
) -> Path | None:
    """Return the sample when it can be played without an API request."""
    path = preview_path(request, directory=directory)
    return path if path.is_file() and path.stat().st_size > 0 else None


def ensure_preview(
    request: PreviewRequest, *, api_key: str, directory: Path = PREVIEW_DIR
) -> Path:
    """Return the sample, synthesizing it (paid) only when it is not cached."""
    cached = cached_preview(request, directory=directory)
    if cached is not None:
        return cached
    path = preview_path(request, directory=directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    os.close(handle)
    tmp = Path(tmp_name)
    try:
        synthesize_to_file(
            text=request.text,
            voice_id=request.voice_id,
            language_code=request.language_code,
            api_key=api_key,
            out_path=tmp,
            sample_rate=PREVIEW_SAMPLE_RATE,
            tts_speed=round(request.tts_speed, 2),
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path
