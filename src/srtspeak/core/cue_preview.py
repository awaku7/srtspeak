"""What a build would make of single cues: their audio and how fast it gets."""

from __future__ import annotations

import os
import tempfile
import wave
from dataclasses import dataclass, replace
from pathlib import Path

from srtspeak.core.cache import cache_path
from srtspeak.core.cancel import CancellationToken
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.fish_audio import is_silence
from srtspeak.core.fit import force_fit_wav
from srtspeak.core.ja_yomi import apply_ja_yomi, cached_ja_yomi
from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import (
    _apply_readings,
    _cue_tts_settings,
    _normalize_wav,
    _split_by_service,
    _split_speed,
    _store_in_cache,
    _synthesize_cue,
    _tts_cache_key,
    _use_tts_text,
    _work_lang_dir,
    preview_lock,
)
from srtspeak.core.speech_length import LENGTH_TOLERANCE, spoken_seconds
from srtspeak.core.speech_profiles import CueSpeechProfile
from srtspeak.core.srt_parser import Cue
from srtspeak.core.text_sanitize import tts_speak_text
from srtspeak.core.util import is_audio_file, open_wav_read, wav_duration_ms
from srtspeak.core.voices import resolve_voice_id
from srtspeak.i18n import _

FIT_TOLERANCE_MS = 10  # as in a build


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


@dataclass(frozen=True)
class SpeechEstimate:
    """How long the speech of a cue takes, compared with the time it has."""

    seconds: float
    window_ms: int
    measured: bool  # from speech that exists already, else from the text

    @property
    def ratio(self) -> float:
        return self.seconds * 1000 / self.window_ms

    @property
    def too_fast(self) -> bool:
        return self.ratio > LENGTH_TOLERANCE


def _cached_seconds(path: Path) -> float | None:
    """Return the length of cached speech, or None when there is none."""
    if not is_audio_file(path):
        return None
    try:
        with open_wav_read(path) as wav:
            frames, rate = wav.getnframes(), wav.getframerate()
            size = wav.getnchannels() * wav.getsampwidth()
    except (OSError, EOFError, wave.Error):
        return None
    # The API may send a WAV whose header has no real length.
    return min(frames, path.stat().st_size // size) / rate


def estimate_speech(
    config: BuildConfig, items: list[tuple[Cue, CueSpeechProfile]]
) -> list[SpeechEstimate]:
    """Estimate the speech of cues without any request."""
    voice_id = resolve_voice_id(config.voice_id)
    work_dir = _work_lang_dir(config)
    # The numbers only connect cues and profiles here.
    cues, profiles = _use_tts_text(
        [replace(cue, index=n) for n, (cue, _profile) in enumerate(items)],
        {n: profile for n, (_cue, profile) in enumerate(items)},
    )
    cues, _count = _apply_readings(cues, config)
    grok = {cue.index for cue in _split_by_service(cues, profiles, voice_id)[0]}
    yomi = (
        cached_ja_yomi([cue for cue in cues if cue.index in grok], work_dir)
        if config.ja_yomi and config.lang == "ja"
        else {}
    )
    result = []
    for cue in cues:
        spoken = tts_speak_text(cue.text, enabled=config.strip_emoticons)
        _text, speed, voice = _cue_tts_settings(
            cue, config, profiles, voice_id=voice_id
        )
        seconds = None
        if cue.index not in yomi or yomi[cue.index] is not None:
            as_sent = replace(cue, text=yomi.get(cue.index) or cue.text)
            key = _tts_cache_key(
                config,
                *_cue_tts_settings(as_sent, config, profiles, voice_id=voice_id),
            )
            seconds = _cached_seconds(cache_path(work_dir, key))
            if seconds is not None:
                seconds /= _split_speed(config, speed, voice)[1]
        measured = seconds is not None
        if seconds is None:
            seconds = spoken_seconds(spoken, config.language_code) / speed
        result.append(SpeechEstimate(seconds, cue.window_ms, measured))
    return result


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
    # One at a time: a second request for the same cue then finds the paid result.
    with preview_lock:
        token.check()
        cues, profiles = _use_tts_text([cue], {cue.index: profile} if profile else {})
        cues, _count = _apply_readings(cues, config)
        grok, _fish = _split_by_service(cues, profiles, voice_id)
        name, key = ("XAI_API_KEY", api_key) if grok else ("FISH_API_KEY", fish_api_key)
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
                    cues[0],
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
            tempo = _split_speed(config, speed, cue_voice)[1]
            if tempo != 1.0:
                stem += f"_x{tempo:g}"
            speech = directory / f"{stem}.wav"
            if not is_audio_file(speech):
                wav = Path(tmp) / "speech.wav"
                _normalize_wav(
                    cached,
                    wav,
                    sample_rate=config.sample_rate,
                    ffmpeg=ffmpeg,
                    tempo=tempo,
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
            return CuePreview(
                fitted, result.duration_ms, result.window_ms, result.silent
            )
