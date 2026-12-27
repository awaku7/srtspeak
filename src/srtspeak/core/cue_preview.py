"""Make the audio of one cue exactly as a build would, for listening."""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from srtspeak.core.cache import cache_path
from srtspeak.core.cancel import CancellationToken
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.fish_audio import is_silence
from srtspeak.core.fit import force_fit_wav
from srtspeak.core.ja_yomi import apply_ja_yomi
from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import (
    _apply_readings,
    _cue_tts_settings,
    _normalize_wav,
    _split_by_service,
    _store_in_cache,
    _synthesize_cue,
    _tts_cache_key,
    _use_tts_text,
    _work_lang_dir,
)
from srtspeak.core.speech_profiles import CueSpeechProfile
from srtspeak.core.srt_parser import Cue
from srtspeak.core.util import is_audio_file, wav_duration_ms
from srtspeak.core.voices import resolve_voice_id
from srtspeak.i18n import _

FIT_TOLERANCE_MS = 10  # as in a build

# One at a time: a second request for the same cue then finds the paid result.
_lock = threading.Lock()


@dataclass(frozen=True)
class CuePreview:
    path: Path
    duration_ms: float  # of the speech before it is fitted
    window_ms: int
    silent: bool = False

    @property
    def speedup(self) -> float:
        """How much faster than spoken it plays to end in time; 1.0 if it fits."""
        if self.duration_ms <= self.window_ms + FIT_TOLERANCE_MS:
            return 1.0
        return self.duration_ms / self.window_ms


def make_cue_preview(
    config: BuildConfig,
    cue: Cue,
    profile: CueSpeechProfile | None,
    *,
    api_key: str,
    fish_api_key: str,
    cancel_token: CancellationToken | None = None,
) -> CuePreview:
    """Return audio for *cue*; paid results go into the cache that builds use.

    ``config.no_cache`` is ignored: listening again must not cost again.
    """
    token = cancel_token or CancellationToken()
    ffmpeg = resolve_ffmpeg().ffmpeg  # before any paid request
    voice_id = resolve_voice_id(config.voice_id)
    work_dir = _work_lang_dir(config)
    with _lock:
        token.check()
        cues, profiles = _use_tts_text([cue], {cue.index: profile} if profile else {})
        cues, _count = _apply_readings(cues, config)
        grok, _fish = _split_by_service(cues, profiles, voice_id)
        name, key = (
            ("XAI_API_KEY", api_key) if grok else ("FISH_API_KEY", fish_api_key)
        )
        if not key.strip():
            raise ValueError(_("{name} is not set").format(name=name))
        work_dir.mkdir(parents=True, exist_ok=True)
        if grok:
            cues = apply_ja_yomi(
                cues,
                enabled=config.ja_yomi,
                lang=config.lang,
                api_key=api_key,
                work_dir=work_dir,
                cancel_token=token,
            )
        token.check()
        text, speed, cue_voice = _cue_tts_settings(
            cues[0], config, profiles, voice_id=voice_id
        )
        tts_key = _tts_cache_key(config, text, speed, cue_voice)
        cached = cache_path(work_dir, tts_key)
        directory = work_dir / "cue_preview"
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            if not is_audio_file(cached):
                raw = Path(tmp) / "raw.wav"
                _synthesize_cue(
                    config,
                    text=text,
                    speed=speed,
                    voice_id=cue_voice,
                    out_path=raw,
                    api_key=api_key,
                    fish_api_key=fish_api_key,
                )
                _store_in_cache(raw, cached)
            # A new name for new audio: Windows locks the file that is playing.
            stem = f"{tts_key[:32]}_{cached.stat().st_mtime_ns}"
            speech = directory / f"{stem}.wav"
            if not is_audio_file(speech):
                wav = Path(tmp) / "speech.wav"
                _normalize_wav(
                    cached, wav, sample_rate=config.sample_rate, ffmpeg=ffmpeg
                )
                os.replace(wav, speech)
            result = CuePreview(
                path=speech,
                duration_ms=wav_duration_ms(speech),
                window_ms=cue.window_ms,
                silent=is_silence(cached),
            )
            if result.speedup == 1.0:
                return result
            fitted = directory / f"{stem}_{cue.window_ms}.wav"
            if not is_audio_file(fitted):
                wav = Path(tmp) / "fitted.wav"
                force_fit_wav(
                    speech,
                    wav,
                    window_ms=cue.window_ms,
                    sample_rate=config.sample_rate,
                    tolerance_ms=FIT_TOLERANCE_MS,
                    ffmpeg_path=ffmpeg,
                    max_speed=config.max_speed,
                )
                os.replace(wav, fitted)
            return CuePreview(fitted, result.duration_ms, result.window_ms, result.silent)
