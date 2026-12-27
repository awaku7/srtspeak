"""Retry policy shared by the TTS and Responses clients."""

from __future__ import annotations

import http.client
import io
import json
import urllib.error
from collections.abc import Callable
from email.message import Message
from typing import Any
from unittest.mock import patch

import pytest

from srtspeak.core.tts_xai import TtsError, _http_post_bytes
from srtspeak.core.xai_responses import ResponsesAPIError, request_responses_text

OK_BODY = json.dumps(
    {
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "ok"}],
            }
        ]
    }
).encode()


class _Response:
    status = 200

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return OK_BODY


def _http_error(code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(
        "https://x.invalid", code, "x", headers, io.BytesIO(b"detail")
    )


def _tts() -> Any:
    return _http_post_bytes("https://x.invalid", api_key="k", body={})


def _responses(**kwargs: Any) -> Any:
    return request_responses_text(api_key="k", model="m", input="x", **kwargs)


def _call(
    request: Callable[[], Any], effects: list[Any]
) -> tuple[Any, int, list[float]]:
    """Return (result or raised error, attempts, sleeps)."""
    with (
        patch("urllib.request.urlopen", side_effect=effects) as urlopen,
        patch("time.sleep") as sleep,
    ):
        try:
            result = request()
        except (TtsError, ResponsesAPIError) as exc:
            result = exc
    return result, urlopen.call_count, [c.args[0] for c in sleep.call_args_list]


clients = pytest.mark.parametrize("request_fn", [_tts, _responses])


@clients
@pytest.mark.parametrize(
    "make_error",
    [
        lambda: _http_error(429),
        lambda: _http_error(502),
        lambda: urllib.error.URLError("down"),
        lambda: ConnectionResetError("reset"),
        lambda: http.client.IncompleteRead(b""),
        lambda: TimeoutError("read timed out"),
    ],
)
def test_temporary_failure_is_retried(request_fn: Any, make_error: Any) -> None:
    result, attempts, sleeps = _call(request_fn, [make_error(), _Response()])
    assert not isinstance(result, Exception)
    assert (attempts, sleeps) == (2, [1.0])


@clients
def test_gives_up_after_three_retries_with_status(request_fn: Any) -> None:
    result, attempts, sleeps = _call(request_fn, [_http_error(429) for _ in range(9)])
    assert isinstance(result, (TtsError, ResponsesAPIError))
    assert result.status == 429
    assert "detail" in str(result)
    assert (attempts, sleeps) == (4, [1.0, 2.0, 4.0])


@clients
def test_permanent_error_is_not_retried(request_fn: Any) -> None:
    result, attempts, _ = _call(request_fn, [_http_error(401)])
    assert isinstance(result, (TtsError, ResponsesAPIError))
    assert (result.status, attempts) == (401, 1)


@clients
def test_read_timeout_is_retried_only_once(request_fn: Any) -> None:
    result, attempts, _ = _call(request_fn, [TimeoutError("slow")] * 9)
    assert isinstance(result, (TtsError, ResponsesAPIError))
    assert attempts == 2


@pytest.mark.parametrize(
    ("header", "delay"), [("5", 5.0), ("600", 10.0), ("0", 1.0), ("bad date", 1.0)]
)
def test_retry_after_is_honored_up_to_a_cap(header: str, delay: float) -> None:
    _, _, sleeps = _call(_tts, [_http_error(429, header), _Response()])
    assert sleeps == [delay]


def test_responses_retries_can_be_disabled() -> None:
    result, attempts, _ = _call(lambda: _responses(max_retries=0), [_http_error(429)])
    assert isinstance(result, ResponsesAPIError)
    assert attempts == 1
