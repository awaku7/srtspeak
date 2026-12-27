"""Bounded parallel execution for billable API requests."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from typing import TypeVar

from srtspeak.core.cancel import CancellationToken

T = TypeVar("T")
R = TypeVar("R")


def run_parallel_requests(
    items: Iterable[T],
    worker: Callable[[T], R],
    *,
    max_workers: int,
    on_result: Callable[[T, R], None],
    on_salvage: Callable[[T, R], None],
    cancel_token: CancellationToken | None = None,
) -> None:
    """Run *worker* for each item; stop sending requests on cancel or failure.

    *on_result* runs in the calling thread as results arrive. Once cancelled or
    failed, queued items are never started. Requests already in flight cannot be
    recalled, so they are awaited and handed to *on_salvage*, which should store
    the paid-for result. The original exception is then re-raised.
    """
    stop = threading.Event()

    def _guarded(item: T) -> tuple[bool, R | None]:
        if stop.is_set() or (cancel_token is not None and cancel_token.cancelled):
            return False, None
        try:
            return True, worker(item)
        except BaseException:
            # Set here so other workers stop before the caller sees the error.
            stop.set()
            raise

    executor = ThreadPoolExecutor(max_workers=max_workers)
    futures: dict[Future[tuple[bool, R | None]], T] = {}
    handled: set[Future[tuple[bool, R | None]]] = set()
    try:
        for item in items:
            futures[executor.submit(_guarded, item)] = item
        for future in as_completed(futures):
            if cancel_token is not None:
                cancel_token.check()
            started, result = future.result()
            if not started:
                continue
            handled.add(future)
            on_result(futures[future], result)  # type: ignore[arg-type]
        if cancel_token is not None:
            cancel_token.check()
    except BaseException:
        stop.set()
        executor.shutdown(wait=True, cancel_futures=True)
        for future, item in futures.items():
            if future in handled or future.cancelled() or future.exception():
                continue
            started, result = future.result()
            if started:
                # A failed save must not hide the original error.
                with contextlib.suppress(Exception):
                    on_salvage(item, result)  # type: ignore[arg-type]
        raise
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
