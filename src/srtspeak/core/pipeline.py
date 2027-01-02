"""Build pipeline and dry-run (shared by CLI/GUI)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import threading
import wave
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from srtspeak.core.cache import cache_key_hex, cache_path
from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.fish_audio import (
    SAMPLE_RATE as FISH_SAMPLE_RATE,
    check_voice_id,
    estimate_fish_cost_usd,
    SILENCE,
    has_only_symbols,
    is_silence,
    split_speed,
    synthesize_fish_to_file,
    to_fish_text,
)
from srtspeak.core.fit import atempo_chain, force_fit_wav
from srtspeak.core.languages import normalize_language_code
from srtspeak.core.models import BuildConfig
from srtspeak.core.parallel import run_parallel_requests
from srtspeak.core.progress import ProgressCallback, ProgressEvent, emit
from srtspeak.core.readings import load_readings, reading_replacer
from srtspeak.core.report import estimate_cost_usd, track_filename, write_json
from srtspeak.core.ja_yomi import apply_ja_yomi, init_ja_yomi_log
from srtspeak.core.speech_profiles import (
    CueSpeechProfile,
    effective_tts_speed,
    effective_voice_id,
    load_speech_profiles,
    prepare_tts_text,
)
from srtspeak.core.speech_tags import INLINE_SPEECH_TAG_RE, strip_tags
from srtspeak.core.srt_parser import Cue, apply_limit, parse_srt, read_srt_text
from srtspeak.core.timeline import write_timeline_wav
from srtspeak.core.text_sanitize import (
    has_emoji,
    tts_speak_text,
    voice_written_laughs,
)
from srtspeak.core.tts_xai import (
    NoAudioError,
    TtsError as TtsError,
    synthesize_to_file,
)
from srtspeak.core.util import (
    DEFAULT_WORK_DIR,
    ensure_dir,
    is_audio_file,
    open_wav_read,
    wav_duration_ms,
)
from srtspeak.core.voices import (
    builtin_voice_ids,
    is_fish_voice,
    resolve_voice_id,
    validate_voice_id,
)
from srtspeak.i18n import _

# Held while the editor makes the speech of one cue (see cue_preview.py).
preview_lock = threading.Lock()


def _wait_for_preview(token: CancellationToken) -> None:
    """Let a preview finish, so that its paid result is found in the cache."""
    while not preview_lock.acquire(timeout=0.1):
        token.check()
    preview_lock.release()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _work_lang_dir(config: BuildConfig) -> Path:
    base = config.work_dir if config.work_dir is not None else DEFAULT_WORK_DIR
    return Path(base) / config.lang


def _out_lang_dir(config: BuildConfig) -> Path:
    return Path(config.out_dir)


def _use_tts_text(
    cues: list[Cue], profiles: dict[int, CueSpeechProfile]
) -> tuple[list[Cue], dict[int, CueSpeechProfile]]:
    """Move TTS-only text into the cues so later steps treat it like any text.

    The Japanese yomi pass then converts what is spoken, not the unused subtitle.
    """
    spoken = {
        index: text
        for index, profile in profiles.items()
        # <i> and the like are removed from subtitles when they are read.
        if (text := strip_tags(profile.tts_text or "", keep_speech_tags=True).strip())
    }
    return (
        [replace(c, text=spoken[c.index]) if c.index in spoken else c for c in cues],
        {index: replace(p, tts_text=None) for index, p in profiles.items()},
    )


def _apply_readings(cues: list[Cue], config: BuildConfig) -> tuple[list[Cue], int]:
    """Put the registered readings into the text; also return how many cues changed.

    This comes before the Japanese yomi pass, which would hide the kanji. Before both,
    "www" in Japanese text becomes a laugh.
    """
    if config.lang == "ja" and config.strip_emoticons:
        cues = [replace(cue, text=voice_written_laughs(cue.text)) for cue in cues]
    if config.readings_path is None:
        return cues, 0
    entries = load_readings(config.readings_path).get(
        normalize_language_code(config.language_code), {}
    )
    replace_words = reading_replacer(entries)
    result = [replace(cue, text=replace_words(cue.text)) for cue in cues]
    return result, sum(old != new for old, new in zip(cues, result))


def _base_wav_format(path: Path) -> tuple[int, int, int]:
    """Return (channels, sample rate, sample width); reject unusable files early."""
    try:
        with open_wav_read(path) as wav_file:
            return (
                wav_file.getnchannels(),
                wav_file.getframerate(),
                wav_file.getsampwidth(),
            )
    except (OSError, EOFError, wave.Error) as exc:
        raise ValueError(f"cannot read the base WAV {path}: {exc}") from exc


def _cue_tts_settings(
    cue: Cue,
    config: BuildConfig,
    profiles: dict[int, CueSpeechProfile],
    *,
    voice_id: str,
) -> tuple[str, float, str]:
    """Return the text, speed and voice to synthesize for one cue."""
    profile = profiles.get(cue.index)
    text = prepare_tts_text(
        cue.text,
        profile,
        strip_emoticons=bool(config.strip_emoticons),
    )
    speed = effective_tts_speed(profile, config.tts_speed)
    cue_voice = effective_voice_id(profile, voice_id)
    if is_fish_voice(cue_voice):
        text = to_fish_text(text)
    return text, speed, cue_voice


def _split_speed(
    config: BuildConfig, speed: float, voice_id: str
) -> tuple[float, float]:
    """Return the speed for the API and the tempo to apply to its audio."""
    if is_fish_voice(voice_id):
        return split_speed(config.fish_model, speed)
    return speed, 1.0


def _tts_cache_key(config: BuildConfig, text: str, speed: float, voice_id: str) -> str:
    fish = is_fish_voice(voice_id)
    return cache_key_hex(
        provider=f"fish_audio/{config.fish_model}" if fish else config.provider,
        voice_id=voice_id,
        language_code=config.language_code,
        text=text,
        sample_rate=FISH_SAMPLE_RATE if fish else config.sample_rate,
        codec=config.codec,
        tts_speed=_split_speed(config, speed, voice_id)[0],
        text_normalization=config.text_normalization,
    )


def _is_never_spoken(text: str) -> bool:
    """Return True for text such as "……？", which no voice can read.

    Emoji are left to the service, which may turn them into a sound.
    """
    return has_only_symbols(text) and not has_emoji(text)


def _no_audio_message(exc: NoAudioError, cue: Cue, text: str) -> str:
    short = text if len(text) <= 60 else f"{text[:60]}…"
    return "\n".join(
        (
            _("Cue {number} got no audio: “{text}”").format(
                number=cue.index, text=" ".join(short.split())
            ),
            str(exc),
            _(
                "Try again: cues that are done are used again at no cost. If it stops "
                "at the same cue, change its text in the SRT editor."
            ),
        )
    )


def _synthesize_cue(
    config: BuildConfig,
    cue: Cue,
    *,
    text: str,
    speed: float,
    voice_id: str,
    out_path: Path,
    api_key: str,
    fish_api_key: str,
) -> None:
    """Send the text of *cue* to the service that has the voice.

    A cue of symbols only, such as "♪", is silent and is not sent. The audio still
    needs the tempo of ``_split_speed``.
    """
    # Without faces: "(T_T)……" has letters, but only "……" is sent.
    words = tts_speak_text(cue.text, enabled=bool(config.strip_emoticons))
    if _is_never_spoken(words):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(SILENCE)
        return
    try:
        _request_speech(
            config,
            text=text,
            speed=speed,
            voice_id=voice_id,
            out_path=out_path,
            api_key=api_key,
            fish_api_key=fish_api_key,
        )
    except NoAudioError as exc:
        # A missing laugh or sigh is no reason to stop.
        if not has_only_symbols(INLINE_SPEECH_TAG_RE.sub("", words)):
            raise NoAudioError(
                _no_audio_message(exc, cue, text), status=exc.status
            ) from exc
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(SILENCE)


def _request_speech(
    config: BuildConfig,
    *,
    text: str,
    speed: float,
    voice_id: str,
    out_path: Path,
    api_key: str,
    fish_api_key: str,
) -> None:
    if is_fish_voice(voice_id):
        synthesize_fish_to_file(
            text=text,
            voice_id=voice_id,
            language_code=config.language_code,
            api_key=fish_api_key,
            out_path=out_path,
            model=config.fish_model,
            tts_speed=speed,
            text_normalization=config.text_normalization,
        )
        return
    synthesize_to_file(
        text=text,
        voice_id=voice_id,
        language_code=config.language_code,
        api_key=api_key,
        out_path=out_path,
        sample_rate=config.sample_rate,
        codec=config.codec,
        tts_speed=speed,
        text_normalization=config.text_normalization,
    )


def _split_by_service(
    cues: list[Cue], profiles: dict[int, CueSpeechProfile], voice_id: str
) -> tuple[list[Cue], list[Cue]]:
    """Return the cues read by Grok and those read by Fish Audio.

    Raises ValueError for an ID that Fish Audio cannot have.
    """
    grok: list[Cue] = []
    fish: list[Cue] = []
    for cue in cues:
        voice = effective_voice_id(profiles.get(cue.index), voice_id)
        if not is_fish_voice(voice):
            grok.append(cue)
            continue
        try:
            check_voice_id(voice)
        except ValueError as exc:
            raise ValueError(
                _("Cue {number}: {detail}").format(number=cue.index, detail=exc)
            ) from exc
        fish.append(cue)
    return grok, fish


def _merge_cues(cues: list[Cue], changed: list[Cue]) -> list[Cue]:
    by_index = {cue.index: cue for cue in changed}
    return [by_index.get(cue.index, cue) for cue in cues]


def _silence_notices(silent: list[int]) -> list[str]:
    if not silent:
        return []
    numbers = ", ".join(map(str, silent[:10])) + (", …" if len(silent) > 10 else "")
    return [
        _(
            "{n} cues are silent because they have no words to read (cue {numbers})."
        ).format(n=len(silent), numbers=numbers)
    ]


def required_api_keys(
    srt_path: Path, voice_id: str, *, limit: int | None = None
) -> list[str]:
    """Return the names of the API keys that the voices of a build need.

    Reads the SRT and its speech settings, so it raises what a build would raise.
    """
    cues = apply_limit(parse_srt(read_srt_text(srt_path)[0]), limit)
    grok, fish = _split_by_service(
        cues, load_speech_profiles(srt_path), resolve_voice_id(voice_id)
    )
    names = ["XAI_API_KEY"] if grok else []
    return [*names, "FISH_API_KEY"] if fish else names


def _source_output_names(srt_path: Path, lang: str) -> tuple[str, str, str]:
    """Return (artifact token, track stem, stable path-based source ID)."""
    source_path = Path(srt_path)
    source_stem = source_path.stem or "srt"
    canonical_path = os.path.normcase(str(source_path.expanduser().resolve()))
    source_id = hashlib.sha256(canonical_path.encode("utf-8")).hexdigest()[:12]

    track_stem = source_stem
    lang_suffix = f"_{lang}"
    if track_stem.casefold().endswith(lang_suffix.casefold()):
        track_stem = track_stem[: -len(lang_suffix)]

    return f"{source_stem}_{source_id}", f"{track_stem}_{source_id}", source_id


def _write_build_report(
    out_dir: Path, source_token: str, report: dict[str, Any], *, suffix: str = ""
) -> None:
    """Write the report of this input and the report of the latest run.

    *suffix* keeps the record of complete audio when a run made something else.
    """
    write_json(out_dir / f"report_{source_token}{suffix}.json", report)
    write_json(out_dir / "report.json", report)


def _normalize_wav(
    src: Path,
    dst: Path,
    *,
    sample_rate: int,
    ffmpeg: str,
    tempo: float = 1.0,
) -> None:
    """Convert to mono 16-bit; *tempo* changes the speed but not the pitch."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    filters = ",".join(f"atempo={stage:.10g}" for stage in atempo_chain(tempo))
    args = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        *(["-filter:a", filters] if tempo != 1.0 else []),
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffmpeg normalize failed: {err[:500]}")


# MPEG audio layer III supports only these sampling rates and at most two channels.
_MP3_RATES = frozenset({8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000})


def _limit_suffix(limit: int | None, total: int) -> str:
    """Name a trial of the first cues apart from the complete result."""
    return f"_first{limit}" if limit is not None and limit < total else ""


_YOMI_SHARE = 0.15  # of the overall progress when readings are requested


class _YomiProgress:
    """Show the reading pass as the first part of one overall progress."""

    def __init__(self, progress_cb: ProgressCallback) -> None:
        self._progress_cb = progress_cb
        self._used = False

    def yomi(self, event: ProgressEvent) -> None:
        self._used = True
        self._progress_cb(replace(event, percent=event.percent * _YOMI_SHARE))

    def rest(self, event: ProgressEvent) -> None:
        if self._used:
            percent = 100 * _YOMI_SHARE + event.percent * (1 - _YOMI_SHARE)
            event = replace(event, percent=percent)
        self._progress_cb(event)


def _base_wav_notices(config: BuildConfig, cues: list[Cue]) -> list[str]:
    """Report narration that would be cut off at the end of the base WAV."""
    if not config.base_wav:
        return []
    base_ms = wav_duration_ms(config.base_wav)
    cut = [cue.index for cue in cues if cue.end_ms > base_ms + 10]
    if not cut:
        return []
    numbers = ", ".join(map(str, cut[:10])) + (", …" if len(cut) > 10 else "")
    return [
        _(
            "The base WAV is shorter than the SRT. The narration of {n} cues is cut "
            "off (cue {numbers})."
        ).format(n=len(cut), numbers=numbers)
    ]


def _maybe_mp3(
    wav_path: Path,
    mp3_path: Path,
    *,
    ffmpeg: str,
    sample_rate: int = 48000,
    channels: int = 1,
) -> None:
    if sample_rate not in _MP3_RATES:
        sample_rate = 48000
    args = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(wav_path),
        "-ac",
        str(min(channels, 2)),
        "-ar",
        str(sample_rate),
        "-c:a",
        "libmp3lame",
        "-b:a",
        "128k",
        str(mp3_path),
    ]
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffmpeg mp3 failed: {err[:500]}")


def _loudnorm_stats(output: str) -> dict[str, Any]:
    """Extract the JSON stats emitted by FFmpeg's loudnorm filter."""
    decoder = json.JSONDecoder()
    offset = 0
    while (start := output.find("{", offset)) >= 0:
        try:
            data, _end = decoder.raw_decode(output[start:])
        except json.JSONDecodeError:
            offset = start + 1
            continue
        if isinstance(data, dict) and "input_i" in data:
            return data
        offset = start + 1
    raise RuntimeError("ffmpeg loudnorm did not return measurement JSON")


def _finite_float(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _measure_loudness_stats(
    wav_path: Path, *, target_lufs: float, ffmpeg: str
) -> dict[str, Any]:
    filter_base = f"loudnorm=I={target_lufs:g}:TP=-1.5:LRA=11"
    args = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-i",
        str(wav_path),
        "-af",
        f"{filter_base}:print_format=json",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ffmpeg loudness measurement failed: {err[:500]}")
    return _loudnorm_stats(proc.stderr or "")


def measure_loudness(
    wav_path: Path | str,
    *,
    target_lufs: float = -14.0,
    ffmpeg: str | None = None,
) -> dict[str, float | None]:
    """Measure integrated loudness and peak of one WAV file without modifying it."""
    executable = ffmpeg or resolve_ffmpeg().ffmpeg
    stats = _measure_loudness_stats(
        Path(wav_path), target_lufs=target_lufs, ffmpeg=executable
    )
    return {
        "integrated_lufs": _finite_float(stats.get("input_i")),
        "true_peak_dbtp": _finite_float(stats.get("input_tp")),
        "lra_lu": _finite_float(stats.get("input_lra")),
    }


def _normalize_loudness(
    wav_path: Path,
    *,
    output_path: Path | None = None,
    target_lufs: float,
    ffmpeg: str,
    sample_rate: int,
    channels: int,
    sample_width: int = 2,
) -> dict[str, Any]:
    """Measure and normalize the final mixed track using FFmpeg's two-pass mode."""
    pcm_codec = {1: "pcm_u8", 2: "pcm_s16le", 3: "pcm_s24le", 4: "pcm_s32le"}.get(
        sample_width
    )
    if pcm_codec is None:
        raise ValueError(f"unsupported WAV sample width: {sample_width}")

    destination = Path(output_path) if output_path is not None else wav_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    filter_base = f"loudnorm=I={target_lufs:g}:TP=-1.5:LRA=11"
    measure_args = [
        ffmpeg,
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "info",
        "-i",
        str(wav_path),
        "-af",
        f"{filter_base}:print_format=json",
        "-f",
        "null",
        "-",
    ]
    measured = subprocess.run(
        measure_args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if measured.returncode != 0:
        err = (measured.stderr or measured.stdout or "").strip()
        raise RuntimeError(f"ffmpeg loudness measurement failed: {err[:500]}")
    stats = _loudnorm_stats(measured.stderr or "")

    measured_fields = {
        "measured_I": "input_i",
        "measured_TP": "input_tp",
        "measured_LRA": "input_lra",
        "measured_thresh": "input_thresh",
        "offset": "target_offset",
    }
    try:
        numeric_stats = {
            key: float(stats[source]) for key, source in measured_fields.items()
        }
    except (KeyError, TypeError, ValueError):
        numeric_stats = {}
    use_linear_two_pass = bool(numeric_stats) and all(
        math.isfinite(value) for value in numeric_stats.values()
    )
    if use_linear_two_pass:
        second_filter = (
            filter_base
            + ":"
            + ":".join(f"{key}={numeric_stats[key]:.6f}" for key in measured_fields)
            + ":linear=true"
        )
        mode = "linear_two_pass"
    else:
        # Silence or unusable measurements cannot be used for linear gain.
        second_filter = filter_base
        mode = "dynamic_fallback"

    tmp_path = destination.with_name(f"{destination.stem}.loudnorm.tmp.wav")
    args = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "info",
        "-i",
        str(wav_path),
        "-af",
        f"{second_filter}:print_format=json",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        pcm_codec,
        str(tmp_path),
    ]
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(f"ffmpeg loudness normalization failed: {err[:500]}")
        try:
            output_stats = _loudnorm_stats(proc.stderr or "")
        except RuntimeError:
            output_stats = {}
        ffmpeg_mode = output_stats.get("normalization_type")
        if use_linear_two_pass:
            if ffmpeg_mode == "linear":
                mode = "linear_two_pass"
            elif ffmpeg_mode == "dynamic":
                mode = "dynamic_two_pass_fallback"
            else:
                mode = "linear_two_pass_unverified"
        else:
            mode = (
                "dynamic_fallback"
                if ffmpeg_mode == "dynamic"
                else "dynamic_fallback_unverified"
            )
        os.replace(tmp_path, destination)
        return {
            "target_lufs": target_lufs,
            "true_peak_limit_dbtp": -1.5,
            "mode": mode,
            "input_lufs": _finite_float(stats.get("input_i")),
            "input_true_peak_dbtp": _finite_float(stats.get("input_tp")),
            "input_lra_lu": _finite_float(stats.get("input_lra")),
            "ffmpeg_normalization_type": ffmpeg_mode,
            "output_lufs": _finite_float(output_stats.get("output_i")),
            "output_true_peak_dbtp": _finite_float(output_stats.get("output_tp")),
            "output_lra_lu": _finite_float(output_stats.get("output_lra")),
        }
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def loudness_notice(stats: dict[str, Any]) -> str | None:
    """Tell when the target was missed, which protects loud peaks from clipping."""
    target, actual = stats.get("target_lufs"), stats.get("output_lufs")
    if target is None or actual is None or abs(actual - target) <= 1.0:
        return None
    return _(
        "The loudness is {actual:.1f} LUFS instead of {target:g} LUFS. The audio has "
        "loud peaks that would be distorted."
    ).format(actual=actual, target=target)


def normalize_loudness_file(
    wav_path: Path | str,
    output_path: Path | str,
    *,
    target_lufs: float = -14.0,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Normalize one PCM WAV independently and save a separate WAV copy."""
    source = Path(wav_path)
    destination = Path(output_path)
    if destination.suffix.lower() != ".wav":
        raise ValueError("normalized audio output must use a .wav extension")
    with open_wav_read(source) as wav_file:
        channels = wav_file.getnchannels()
        sample_rate = wav_file.getframerate()
        sample_width = wav_file.getsampwidth()
    executable = ffmpeg or resolve_ffmpeg().ffmpeg
    return _normalize_loudness(
        source,
        output_path=destination,
        target_lufs=target_lufs,
        ffmpeg=executable,
        sample_rate=sample_rate,
        channels=channels,
        sample_width=sample_width,
    )


def dry_run_build(
    config: BuildConfig,
    *,
    progress_cb: ProgressCallback | None = None,
    cancel_token: CancellationToken | None = None,
) -> dict[str, Any]:
    """Parse SRT and estimate cost without calling TTS."""
    config.validate()
    if config.base_wav:
        _base_wav_format(config.base_wav)
    source_token, track_stem, source_id = _source_output_names(
        config.srt_path, config.lang
    )
    token = cancel_token or CancellationToken()
    token.check()
    emit(
        progress_cb,
        stage="parse",
        stage_fraction=0.0,
        message="parse srt",
        lang=config.lang,
    )

    text, srt_encoding = read_srt_text(config.srt_path)
    parsed_cues = parse_srt(text)
    speech_profiles = load_speech_profiles(config.srt_path)
    cues, speech_profiles = _use_tts_text(
        apply_limit(parsed_cues, config.limit), speech_profiles
    )
    cues, reading_cues = _apply_readings(cues, config)
    voice_id = resolve_voice_id(config.voice_id)
    grok_cues, fish_cues = _split_by_service(cues, speech_profiles, voice_id)
    init_ja_yomi_log(_work_lang_dir(config))
    cues = _merge_cues(
        cues,
        apply_ja_yomi(
            grok_cues,
            enabled=config.ja_yomi and bool(grok_cues),
            lang=config.lang,
            work_dir=_work_lang_dir(config),
            parallel_requests=config.parallel_requests,
        ),
    )
    token.check()
    emit(
        progress_cb,
        stage="parse",
        stage_fraction=1.0,
        current=len(cues),
        total=len(cues),
        message="parsed",
        lang=config.lang,
    )

    total_chars = 0
    grok_chars = 0
    fish_texts: list[str] = []
    cue_rows: list[dict[str, Any]] = []
    for c in cues:
        speak_text, _speed, cue_voice = _cue_tts_settings(
            c, config, speech_profiles, voice_id=voice_id
        )
        text_chars = len(speak_text.strip())
        total_chars += text_chars
        if is_fish_voice(cue_voice):
            fish_texts.append(speak_text)
        else:
            grok_chars += text_chars
        cue_rows.append(
            {
                "index": c.index,
                "start_ms": c.start_ms,
                "end_ms": c.end_ms,
                "window_ms": c.window_ms,
                "text_chars": text_chars,
                "voice_id": cue_voice,
                "raw_duration_ms": None,
            }
        )

    fish_numbers = {cue.index for cue in fish_cues}
    report: dict[str, Any] = {
        "status": "dry_run",
        "lang": config.lang,
        "language_code": config.language_code,
        "provider": config.provider,
        "voice_id": voice_id,
        "tts_speed": config.tts_speed,
        "source_id": source_id,
        "srt_path": str(config.srt_path),
        "source_encoding": srt_encoding,
        "out_dir": str(config.out_dir),
        "parallel_requests": config.parallel_requests,
        "cue_count": len(cues),
        "processed_count": len(cues),
        "total_chars": total_chars,
        "estimated_cost_usd": estimate_cost_usd(grok_chars)
        + estimate_fish_cost_usd(fish_texts, config.fish_model),
        "fish_model": config.fish_model if fish_texts else None,
        "sample_rate": config.sample_rate,
        "short_mode": config.short_mode,
        "ja_yomi": bool(config.ja_yomi and config.lang == "ja" and grok_cues),
        "strip_emoticons": bool(config.strip_emoticons),
        "readings_path": str(config.readings_path) if config.readings_path else None,
        "reading_cues": reading_cues,
        "fit": config.fit,
        "limit": config.limit,
        "track": track_filename(
            config.lang,
            stem=track_stem,
            suffix=_limit_suffix(config.limit, len(parsed_cues)),
        ),
        "notices": [
            *_base_wav_notices(config, cues),
            # An estimate from the text; a build reports what really happened.
            *_silence_notices(
                [
                    c.index
                    for c in cues
                    if _is_never_spoken(
                        words := tts_speak_text(
                            c.text, enabled=bool(config.strip_emoticons)
                        )
                    )
                    or (c.index in fish_numbers and has_only_symbols(words))
                ]
            ),
        ],
        "cues": cue_rows,
    }

    out_dir = Path(config.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_build_report(
        out_dir,
        source_token,
        report,
        suffix=f"{_limit_suffix(config.limit, len(parsed_cues))}_dry_run",
    )
    emit(
        progress_cb,
        stage="report",
        stage_fraction=1.0,
        message="dry_run done",
        lang=config.lang,
    )
    return report


def _store_in_cache(src: Path, dst: Path) -> None:
    """Copy into the cache atomically so a partial file is never a cache hit."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    # A preview in the editor may store the same speech at the same time.
    tmp = dst.with_name(f"{dst.name}.{threading.get_ident()}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _parallel_synthesize_missing(
    cues: list[Cue],
    config: BuildConfig,
    *,
    voice_id: str,
    api_key: str,
    fish_api_key: str,
    speech_profiles: dict[int, CueSpeechProfile],
    work_dir: Path,
    raw_dir: Path,
    progress_cb: ProgressCallback | None,
    cancel_token: CancellationToken,
) -> dict[str, Path]:
    """Synthesize cache-miss cue groups concurrently; cue timing stays independent.

    Each result is cached on arrival, so a cancelled or failed build can resume
    without paying for it again.
    """
    total = len(cues)
    specs: dict[str, dict[str, Any]] = {}
    cache_hits = 0
    for cue in cues:
        cancel_token.check()
        speak_text, cue_speed, cue_voice = _cue_tts_settings(
            cue, config, speech_profiles, voice_id=voice_id
        )
        key = _tts_cache_key(config, speak_text, cue_speed, cue_voice)
        cpath = cache_path(work_dir, key)
        if not config.no_cache and is_audio_file(cpath):
            cache_hits += 1
            continue
        spec = specs.get(key)
        if spec is None:
            temp_path = raw_dir / f".parallel_{key[:24]}.wav"
            temp_path.unlink(missing_ok=True)
            spec = {
                "cue": cue,
                "text": speak_text,
                "tts_speed": cue_speed,
                "voice_id": cue_voice,
                "temp_path": temp_path,
                "cue_count": 0,
            }
            specs[key] = spec
        spec["cue_count"] += 1

    completed_cues = cache_hits
    emit(
        progress_cb,
        stage="tts",
        stage_fraction=completed_cues / total if total else 1.0,
        current=completed_cues,
        total=total,
        message="tts done" if cache_hits else "tts",
        lang=config.lang,
    )
    if not specs:
        return {}

    def _synthesize(key: str) -> None:
        spec = specs[key]
        _synthesize_cue(
            config,
            spec["cue"],
            text=spec["text"],
            speed=spec["tts_speed"],
            voice_id=spec["voice_id"],
            out_path=spec["temp_path"],
            api_key=api_key,
            fish_api_key=fish_api_key,
        )

    def _cache_result(key: str, _result: None) -> None:
        _store_in_cache(specs[key]["temp_path"], cache_path(work_dir, key))

    def _on_result(key: str, result: None) -> None:
        nonlocal completed_cues
        _cache_result(key, result)
        completed_cues += int(specs[key]["cue_count"])
        emit(
            progress_cb,
            stage="tts",
            stage_fraction=completed_cues / total if total else 1.0,
            current=completed_cues,
            total=total,
            message="tts api",
            lang=config.lang,
        )

    succeeded = False
    try:
        run_parallel_requests(
            specs,
            _synthesize,
            max_workers=config.parallel_requests,
            on_result=_on_result,
            on_salvage=_cache_result,
            cancel_token=cancel_token,
        )
        succeeded = True
        return {key: Path(spec["temp_path"]) for key, spec in specs.items()}
    finally:
        if not succeeded:
            for spec in specs.values():
                try:
                    Path(spec["temp_path"]).unlink(missing_ok=True)
                except OSError:
                    pass


def run_build(
    config: BuildConfig,
    *,
    api_key: str,
    fish_api_key: str = "",
    progress_cb: ProgressCallback | None = None,
    cancel_token: CancellationToken | None = None,
) -> dict[str, Any]:
    """Full pipeline: parse → TTS(+cache) → fit → timeline → report.

    Only the keys named by :func:`required_api_keys` are needed.
    """
    config.validate()
    source_token, track_stem, source_id = _source_output_names(
        config.srt_path, config.lang
    )
    keys = {"XAI_API_KEY": api_key, "FISH_API_KEY": fish_api_key}
    for name in required_api_keys(config.srt_path, config.voice_id, limit=config.limit):
        if not (keys[name] or "").strip():
            raise ValueError(_("{name} is not set").format(name=name))
    # Before any paid request.
    base_format = _base_wav_format(config.base_wav) if config.base_wav else (1, 0, 2)

    token = cancel_token or CancellationToken()
    tools = resolve_ffmpeg()  # also before any paid request
    started_at = _utc_now_iso()
    warnings: list[str] = []

    if config.strip_emoticons:
        warnings.append(
            "strip_emoticons: kaomoji stripped for TTS only; emoji kept (SRT unchanged)"
        )
    voice_id = resolve_voice_id(config.voice_id)
    try:
        if not is_fish_voice(voice_id):
            validate_voice_id(voice_id, known_ids=builtin_voice_ids())
    except ValueError:
        # custom voice: allow only if user explicitly set; still try API later
        warnings.append(f"voice_id {voice_id!r} not in builtin catalog; relying on API")

    emit(
        progress_cb,
        stage="parse",
        stage_fraction=0.0,
        message="parse srt",
        lang=config.lang,
    )
    token.check()

    text, srt_encoding = read_srt_text(config.srt_path)
    parsed_cues = parse_srt(text)
    speech_profiles = load_speech_profiles(config.srt_path)
    cues, speech_profiles = _use_tts_text(
        apply_limit(parsed_cues, config.limit), speech_profiles
    )
    cues, reading_cues = _apply_readings(cues, config)
    track_suffix = _limit_suffix(config.limit, len(parsed_cues))
    grok_cues, fish_cues = _split_by_service(cues, speech_profiles, voice_id)
    use_yomi = config.ja_yomi and config.lang == "ja" and bool(grok_cues)
    if use_yomi:
        warnings.append("ja_yomi: kanji converted to hiragana via xAI Responses API")
    notices = [
        *_base_wav_notices(config, cues),
    ]
    unknown_voices = {
        effective_voice_id(speech_profiles.get(c.index), voice_id) for c in cues
    } - {voice_id, *builtin_voice_ids()}
    for unknown in sorted(v for v in unknown_voices if not is_fish_voice(v)):
        warnings.append(
            f"cue voice_id {unknown!r} not in builtin catalog; relying on API"
        )
    init_ja_yomi_log(_work_lang_dir(config))
    yomi_progress_cb = None
    if progress_cb is not None:
        overall = _YomiProgress(progress_cb)
        yomi_progress_cb, progress_cb = overall.yomi, overall.rest
    _wait_for_preview(token)
    # Fish Audio reads kanji itself, and hiragana would cost more bytes.
    cues = _merge_cues(
        cues,
        apply_ja_yomi(
            grok_cues,
            enabled=use_yomi,
            lang=config.lang,
            api_key=api_key,
            work_dir=_work_lang_dir(config),
            cancel_token=token,
            progress_cb=yomi_progress_cb,
            no_cache=bool(config.no_cache),
            parallel_requests=config.parallel_requests,
        ),
    )
    emit(
        progress_cb,
        stage="parse",
        stage_fraction=1.0,
        current=len(cues),
        total=len(cues),
        message="parsed",
        lang=config.lang,
    )

    if tools.source == "imageio_ffmpeg":
        warnings.append("ffmpeg resolved via imageio-ffmpeg fallback")

    if config.base_wav:
        base_channels, effective_sr, base_sampwidth = base_format
        base_wav_used = config.base_wav
        sw_label = {1: "u8", 2: "s16le", 3: "s24le", 4: "s32le"}.get(
            base_sampwidth, f"{base_sampwidth * 8}bit"
        )
        warnings.append(
            f"base_wav: {config.base_wav.name} ({effective_sr} Hz, "
            f"{base_channels}ch, {sw_label})"
        )
    else:
        effective_sr = config.sample_rate
        base_channels = 1
        base_sampwidth = 2
        base_wav_used = None

    out_dir = ensure_dir(_out_lang_dir(config))
    work_dir = ensure_dir(_work_lang_dir(config))
    raw_dir = ensure_dir(work_dir / "raw" / source_token)
    ensure_dir(work_dir / "cache")
    cues_dir = ensure_dir(out_dir / "cues" / source_token)
    fitted_dir = ensure_dir(out_dir / "fitted" / source_token)

    cue_rows: list[dict[str, Any]] = []
    fitted_paths: dict[int, Path] = {}
    total = len(cues)
    processed = 0
    status = "ok"
    cancelled_at_percent: float | None = None
    loudness_report: dict[str, Any] | None = None
    parallel_tts_paths: dict[str, Path] = {}
    silent_cues: list[int] = []
    fresh_keys: set[str] = set()  # synthesized by this run, not yet consumed

    try:
        if config.parallel_requests > 1:
            parallel_tts_paths = _parallel_synthesize_missing(
                cues,
                config,
                voice_id=voice_id,
                api_key=api_key,
                fish_api_key=fish_api_key,
                speech_profiles=speech_profiles,
                work_dir=work_dir,
                raw_dir=raw_dir,
                progress_cb=progress_cb,
                cancel_token=token,
            )
            fresh_keys = set(parallel_tts_paths)
        for i, cue in enumerate(cues):
            token.check()
            frac = i / total if total else 1.0
            if config.parallel_requests == 1:
                emit(
                    progress_cb,
                    stage="tts",
                    stage_fraction=frac,
                    current=i,
                    total=total,
                    message="tts",
                    cue_index=cue.index,
                    lang=config.lang,
                )

            speak_text, cue_speed, cue_voice = _cue_tts_settings(
                cue, config, speech_profiles, voice_id=voice_id
            )
            key = _tts_cache_key(config, speak_text, cue_speed, cue_voice)
            cpath = cache_path(work_dir, key)
            raw_path = raw_dir / f"{cue.index:04d}.wav"
            cue_out = cues_dir / f"{cue.index:04d}.wav"
            fitted_path = fitted_dir / f"{cue.index:04d}.wav"

            cache_hit = (
                (not config.no_cache) and key not in fresh_keys and is_audio_file(cpath)
            )
            fresh_keys.discard(key)
            if cache_hit:
                shutil.copyfile(cpath, raw_path)
            elif key in parallel_tts_paths:
                shutil.copyfile(parallel_tts_paths[key], raw_path)
            else:
                _synthesize_cue(
                    config,
                    cue,
                    text=speak_text,
                    speed=cue_speed,
                    voice_id=cue_voice,
                    out_path=raw_path,
                    api_key=api_key,
                    fish_api_key=fish_api_key,
                )
                _store_in_cache(raw_path, cpath)

            if is_silence(raw_path):
                silent_cues.append(cue.index)

            # Normalize to mono s16le (base rate) for cues/. The cache keeps the
            # API audio: its key does not include the base WAV rate.
            _normalize_wav(
                raw_path,
                cue_out,
                sample_rate=effective_sr,
                ffmpeg=tools.ffmpeg,
                tempo=_split_speed(config, cue_speed, cue_voice)[1],
            )
            shutil.copyfile(cue_out, raw_path)

            if config.parallel_requests == 1:
                emit(
                    progress_cb,
                    stage="tts",
                    stage_fraction=(i + 1) / total if total else 1.0,
                    current=i + 1,
                    total=total,
                    message="tts done" if cache_hit else "tts api",
                    cue_index=cue.index,
                    lang=config.lang,
                )

            token.check()
            emit(
                progress_cb,
                stage="fit",
                stage_fraction=i / total if total else 1.0,
                current=i,
                total=total,
                message="fit",
                cue_index=cue.index,
                lang=config.lang,
            )

            fit_result = force_fit_wav(
                cue_out,
                fitted_path,
                window_ms=cue.window_ms,
                short_mode=config.short_mode,
                sample_rate=effective_sr,
                tolerance_ms=10,
                ffmpeg_path=tools.ffmpeg,
                max_speed=config.max_speed,
            )
            fitted_paths[cue.index] = fitted_path

            extreme = False
            if fit_result.atempo_filters:
                prod = 1.0
                for a in fit_result.atempo_filters:
                    prod *= a
                if prod > 2.0 or prod < 0.5:
                    extreme = True
            if config.max_speed is not None and fit_result.ratio > config.max_speed:
                extreme = True

            cue_rows.append(
                {
                    "index": cue.index,
                    "start_ms": cue.start_ms,
                    "end_ms": cue.end_ms,
                    "window_ms": cue.window_ms,
                    "text_chars": len(speak_text.strip()),
                    "tts_speed": cue_speed,
                    "voice_id": cue_voice,
                    "raw_duration_ms": fit_result.raw_duration_ms,
                    "fitted_duration_ms": fit_result.fitted_duration_ms,
                    "ratio": fit_result.ratio,
                    "cache_hit": cache_hit,
                    "hard_trim": fit_result.hard_trim,
                    "hard_pad": fit_result.hard_pad,
                    "extreme_speed": extreme,
                    "flags": [],
                }
            )
            processed += 1

            emit(
                progress_cb,
                stage="fit",
                stage_fraction=(i + 1) / total if total else 1.0,
                current=i + 1,
                total=total,
                message="fit done",
                cue_index=cue.index,
                lang=config.lang,
            )

        token.check()
        emit(
            progress_cb,
            stage="timeline",
            stage_fraction=0.0,
            message="timeline",
            lang=config.lang,
        )

        track_name = track_filename(config.lang, stem=track_stem, suffix=track_suffix)
        track_path = out_dir / track_name
        write_timeline_wav(
            out_path=track_path,
            cues=cues,
            fitted_paths=fitted_paths,
            sample_rate=effective_sr,
            tail_pad_ms=config.tail_pad_ms,
            base_wav=base_wav_used,
        )

        if config.target_lufs is not None:
            loudness_report = _normalize_loudness(
                track_path,
                target_lufs=config.target_lufs,
                ffmpeg=tools.ffmpeg,
                sample_rate=effective_sr,
                channels=base_channels,
                sample_width=base_sampwidth,
            )
            missed = loudness_notice(loudness_report)
            if missed:
                notices.append(missed)

        if config.also_mp3:
            mp3_path = out_dir / track_filename(
                config.lang, stem=track_stem, mp3=True, suffix=track_suffix
            )
            _maybe_mp3(
                track_path,
                mp3_path,
                ffmpeg=tools.ffmpeg,
                sample_rate=effective_sr,
                channels=base_channels,
            )

        track_duration_ms = wav_duration_ms(track_path, sample_rate=effective_sr)
        if config.base_wav:
            target_duration_ms = wav_duration_ms(
                base_wav_used, sample_rate=effective_sr
            )
        else:
            target_duration_ms = max(c.end_ms for c in cues) + max(
                0, config.tail_pad_ms
            )
        duration_error_ms = track_duration_ms - target_duration_ms

        emit(
            progress_cb,
            stage="timeline",
            stage_fraction=1.0,
            message="timeline done",
            lang=config.lang,
        )

    except BuildCancelled:
        status = "cancelled"
        from srtspeak.core.progress import overall_percent

        cancelled_at_percent = overall_percent(
            stage="tts" if processed < total else "fit",
            stage_fraction=(processed / total) if total else 0.0,
        )
        # Never replace the complete audio of an earlier run.
        track_path = out_dir / track_filename(
            config.lang, stem=track_stem, suffix=f"{track_suffix}_partial"
        )
        track_duration_ms = None
        if config.base_wav:
            target_duration_ms = wav_duration_ms(
                base_wav_used, sample_rate=effective_sr
            )
        else:
            target_duration_ms = max((c.end_ms for c in cues), default=0) + max(
                0, config.tail_pad_ms
            )
        duration_error_ms = None
        # keep partial fitted if any
        if fitted_paths:
            try:
                write_timeline_wav(
                    out_path=track_path,
                    cues=[c for c in cues if c.index in fitted_paths],
                    fitted_paths=fitted_paths,
                    sample_rate=effective_sr,
                    tail_pad_ms=config.tail_pad_ms,
                    base_wav=base_wav_used,
                )
                track_duration_ms = wav_duration_ms(
                    track_path, sample_rate=effective_sr
                )
                duration_error_ms = (
                    track_duration_ms - target_duration_ms
                    if track_duration_ms is not None
                    else None
                )
            except Exception:
                pass
    finally:
        for temp_path in parallel_tts_paths.values():
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    finished_at = _utc_now_iso()
    report: dict[str, Any] = {
        "status": status,
        "lang": config.lang,
        "language_code": config.language_code,
        "voice_id": voice_id,
        "tts_speed": config.tts_speed,
        "source_id": source_id,
        "provider": config.provider,
        "srt_path": str(config.srt_path),
        "source_encoding": srt_encoding,
        "sample_rate": effective_sr,
        "short_mode": config.short_mode,
        "ja_yomi": use_yomi,
        "fish_model": config.fish_model if fish_cues else None,
        "strip_emoticons": bool(config.strip_emoticons),
        "readings_path": str(config.readings_path) if config.readings_path else None,
        "reading_cues": reading_cues,
        "target_lufs": config.target_lufs,
        "loudness": loudness_report,
        "parallel_requests": config.parallel_requests,
        "base_wav": str(config.base_wav) if config.base_wav else None,
        "fit": config.fit,
        "limit": config.limit,
        "cue_count": total,
        "processed_count": processed,
        "track_path": str(track_path) if track_duration_ms is not None else "",
        "track_duration_ms": track_duration_ms,
        "target_duration_ms": target_duration_ms,
        "duration_error_ms": duration_error_ms,
        "started_at": started_at,
        "finished_at": finished_at,
        "cancelled_at_percent": cancelled_at_percent,
        "warnings": warnings,
        "notices": [*notices, *_silence_notices(silent_cues)],
        "cues": cue_rows,
    }
    _write_build_report(
        out_dir,
        source_token,
        report,
        suffix=f"{track_suffix}_partial" if status == "cancelled" else track_suffix,
    )
    if status != "cancelled":  # leave the progress where it stopped
        emit(
            progress_cb,
            stage="report",
            stage_fraction=1.0,
            message="report done",
            lang=config.lang,
        )
    return report


class BuildService:
    """Facade used by CLI and GUI."""

    def __init__(
        self,
        config: BuildConfig,
        *,
        api_key: str | None = None,
        fish_api_key: str | None = None,
        progress_cb: ProgressCallback | None = None,
        cancel_token: CancellationToken | None = None,
    ) -> None:
        self.config = config
        self.api_key = api_key
        self.fish_api_key = fish_api_key
        self.progress_cb = progress_cb
        self.cancel_token = cancel_token or CancellationToken()

    def run(self) -> dict[str, Any]:
        if self.config.dry_run:
            return dry_run_build(
                self.config,
                progress_cb=self.progress_cb,
                cancel_token=self.cancel_token,
            )
        return run_build(
            self.config,
            api_key=self.api_key or "",
            fish_api_key=self.fish_api_key or "",
            progress_cb=self.progress_cb,
            cancel_token=self.cancel_token,
        )
