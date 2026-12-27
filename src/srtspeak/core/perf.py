"""Small privacy-conscious performance logging helpers."""

from __future__ import annotations

import json
import sys
from typing import Any


_enabled = False


def set_perf_logging(enabled: bool) -> None:
    """The CLI shows performance events only with ``--verbose``."""
    global _enabled
    _enabled = enabled


def log_perf(**fields: Any) -> None:
    """Write one structured performance event to stderr without source text."""
    if not _enabled:
        return
    try:
        print(
            "[perf] " + json.dumps(fields, ensure_ascii=False, sort_keys=True),
            file=sys.stderr,
            flush=True,
        )
    except (OSError, TypeError, ValueError):
        # Diagnostics must never interrupt the actual translation/build.
        pass
