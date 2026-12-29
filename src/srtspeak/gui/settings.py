"""Load and save GUI settings without trusting the file contents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SETTINGS_VERSION = 2

_NUMBER = (int, float)
_TYPES: dict[str, Any] = {
    "srt_path": str,
    "language_code": str,
    "voice_id": str,
    "fish_model": str,
    "out_dir": str,
    "base_wav": str,
    "volume_target_lufs": _NUMBER,
    "target_lufs": _NUMBER,
    "volume_files": list,
    "build_parallel_requests": int,
    "tts_speed": _NUMBER,
    "limit": int,
    "dry_run": bool,
    "ja_yomi": bool,
    "strip_emoticons": bool,
    "no_cache": bool,
    "build_details_open": bool,
    "tr_details_open": bool,
    "tr_srt_path": str,
    "tr_source_lang": str,
    "tr_targets": list,
    "tr_out_dir": str,
    "tr_glossary": str,
    "tr_length_mode": str,
    "tr_reasoning_effort": str,
    "tr_limit": int,
    "tr_batch_size": int,
    "tr_parallel_requests": int,
    "tr_dry_run": bool,
    "tr_fail_fast": bool,
    "tr_no_cache": bool,
    "tr_naming": str,
    "active_tab": str,
    "last_browse_dir": str,
    "settings_version": int,
}


def _is_valid(key: str, value: object) -> bool:
    expected = _TYPES.get(key)
    if expected is None:
        return True
    if isinstance(value, bool):
        return expected is bool
    if isinstance(value, int) and abs(value) > 1_000_000:
        return False  # would overflow a spin box
    return isinstance(value, expected)


def load_settings(path: Path) -> dict[str, Any]:
    """Return usable settings; ignore a broken file or values of a wrong type."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    settings = {key: value for key, value in data.items() if _is_valid(key, value)}
    if settings.get("settings_version", 1) < 2:
        # Version 1 always stored the slow defaults of that time; use the new ones.
        old = (
            settings.get("tr_batch_size", 8),
            settings.get("tr_parallel_requests", 2),
        )
        if old == (8, 2):
            settings.pop("tr_batch_size", None)
            settings.pop("tr_parallel_requests", None)
    return settings


def save_settings(path: Path, data: dict[str, Any]) -> None:
    """Write atomically; settings are a convenience, so ignore write errors."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(
            json.dumps(
                {**data, "settings_version": SETTINGS_VERSION},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp.replace(path)
    except OSError:
        pass
