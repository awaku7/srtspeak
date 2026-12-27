"""Shared retry policy for the HTTP requests to xAI and Fish Audio."""

from __future__ import annotations

import http.client
import time
import urllib.error
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")

MAX_RETRIES = 3
RETRY_BACKOFF_S = (1.0, 2.0, 4.0)
# Workers cannot be cancelled while sleeping, so keep server-requested waits short.
MAX_RETRY_AFTER_S = 10.0
# The server may already have billed a request whose response timed out.
MAX_READ_TIMEOUT_RETRIES = 1
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

# Transport failures besides HTTPError (URLError and TimeoutError are OSErrors).
TRANSPORT_ERRORS = (OSError, http.client.HTTPException)


def _retry_delay(attempt: int, exc: Exception) -> float:
    backoff = RETRY_BACKOFF_S[min(attempt, len(RETRY_BACKOFF_S) - 1)]
    headers = exc.headers if isinstance(exc, urllib.error.HTTPError) else None
    try:
        requested = float(headers.get("Retry-After")) if headers else 0.0
    except (TypeError, ValueError):
        requested = 0.0  # absent, or an HTTP date
    return max(backoff, min(requested, MAX_RETRY_AFTER_S))


def send_with_retry(send: Callable[[], T], *, max_retries: int = MAX_RETRIES) -> T:
    """Call *send*, retrying temporary failures; re-raise the last error."""
    attempt = 0
    read_timeouts = 0
    while True:
        try:
            return send()
        except TRANSPORT_ERRORS as exc:
            if attempt >= max_retries:
                raise
            if isinstance(exc, urllib.error.HTTPError):
                if exc.code not in RETRYABLE_STATUS:
                    raise
                delay = _retry_delay(attempt, exc)
                exc.close()
            else:
                if isinstance(exc, TimeoutError):
                    read_timeouts += 1
                    if read_timeouts > MAX_READ_TIMEOUT_RETRIES:
                        raise
                delay = _retry_delay(attempt, exc)
        time.sleep(delay)
        attempt += 1
