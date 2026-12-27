"""Shared data models (no secrets)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from srtspeak.core.fish_audio import DEFAULT_FISH_MODEL, check_model
from srtspeak.core.xai_responses import (
    DEFAULT_GROK_MODEL,
    DEFAULT_REASONING_EFFORT,
    REASONING_EFFORTS,
)


@dataclass(frozen=True)
class BuildConfig:
    srt_path: Path
    lang: str
    language_code: str
    out_dir: Path
    provider: str = "xai_grok"
    voice_id: str = "leo"
    tts_model: str | None = None
    fish_model: str = DEFAULT_FISH_MODEL  # for voices named fish:<ID>
    sample_rate: int = 48000
    codec: str = "wav"
    tts_speed: float = 1.0
    text_normalization: bool = True
    fit: str = "force"
    short_mode: str = "pad"
    max_speed: float | None = None
    limit: int | None = None
    dry_run: bool = False
    keep_raw: bool = True
    also_mp3: bool = False
    target_lufs: float | None = None
    strip_emoticons: bool = True
    ja_yomi: bool = True
    jobs: int = 1
    parallel_requests: int = 2
    tail_pad_ms: int = 0
    base_wav: Path | None = None
    readings_path: Path | None = None
    work_dir: Path | None = None
    no_cache: bool = False

    def validate(self) -> None:
        if self.jobs != 1:
            raise ValueError("jobs must be 1 in MVP")
        check_model(self.fish_model)
        if not 1 <= self.parallel_requests <= 4:
            raise ValueError("parallel_requests must be between 1 and 4")
        if self.short_mode not in ("pad", "stretch"):
            raise ValueError(f"invalid short_mode: {self.short_mode}")
        if self.fit not in ("force",):
            raise ValueError(f"invalid fit: {self.fit}")
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        if (
            isinstance(self.tts_speed, bool)
            or not isinstance(self.tts_speed, (int, float))
            or not math.isfinite(float(self.tts_speed))
            or not 0.7 <= float(self.tts_speed) <= 1.5
        ):
            raise ValueError("tts_speed must be between 0.7 and 1.5")
        if self.max_speed is not None and not (
            math.isfinite(self.max_speed) and self.max_speed >= 1.0
        ):
            raise ValueError("max_speed must be 1 or more")
        if self.tail_pad_ms < 0:
            raise ValueError("tail_pad_ms must be >= 0")
        if self.limit is not None and self.limit < 1:
            raise ValueError("limit must be >= 1")
        if self.target_lufs is not None and not -36.0 <= self.target_lufs <= -5.0:
            raise ValueError("target_lufs must be between -36 and -5 LUFS")



@dataclass(frozen=True)
class TranslateConfig:
    """SRT multilingual translate (no secrets). Separate from BuildConfig."""

    srt_path: Path
    source_lang: str
    targets: list[str]
    out_dir: Path
    work_dir: Path | None = None
    model: str = DEFAULT_GROK_MODEL
    batch_size: int = 20
    parallel_requests: int = 4  # max concurrent API calls over all targets
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    glossary_path: Path | None = None
    length_mode: str = "hint"  # off|hint|enforce|report-only
    on_empty: str = "fail"  # fail|keep-source
    limit: int | None = None
    dry_run: bool = False
    fail_fast: bool = False
    prompt_version: int = 1
    naming: str = "stem"  # stem | gran_tenku
    heartbeat_s: float = 1.5  # API response wait progress pulse; 0 = off
    no_cache: bool = False  # ignore existing caches; still write fresh

    def validate(self) -> None:
        if not self.targets:
            raise ValueError("targets must contain at least one language")
        if self.batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if not 1 <= self.parallel_requests <= 4:
            raise ValueError("parallel_requests must be between 1 and 4")
        if self.heartbeat_s < 0:
            raise ValueError("heartbeat_s must be >= 0")
        if self.length_mode not in ("off", "hint", "enforce", "report-only"):
            raise ValueError(f"invalid length_mode: {self.length_mode}")
        if self.reasoning_effort not in REASONING_EFFORTS:
            raise ValueError(f"invalid reasoning_effort: {self.reasoning_effort}")
        if self.on_empty not in ("fail", "keep-source"):
            raise ValueError(f"invalid on_empty: {self.on_empty}")
        if self.limit is not None and self.limit < 1:
            raise ValueError("limit must be >= 1")
        if self.naming not in ("stem", "gran_tenku"):
            raise ValueError(f"invalid naming: {self.naming}")
