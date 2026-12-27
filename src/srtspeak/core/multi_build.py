"""Build the audio of several SRTs, usually one per language, in one go."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.ffmpeg_resolve import FFmpegNotFoundError
from srtspeak.core.models import BuildConfig
from srtspeak.core.pipeline import BuildService
from srtspeak.core.progress import ProgressCallback, ProgressEvent


def run_builds(
    configs: list[BuildConfig],
    *,
    api_key: str,
    fish_api_key: str,
    progress_cb: ProgressCallback | None = None,
    cancel_token: CancellationToken | None = None,
) -> dict[str, Any]:
    """Build each SRT; one that fails does not stop the others.

    Every entry of ``builds`` has ``status`` and either ``report`` or ``error``.
    SRTs that were not reached have the status ``skipped``.
    """
    token = cancel_token or CancellationToken()
    builds: list[dict[str, Any]] = [
        {"srt_path": str(config.srt_path), "lang": config.lang, "status": "skipped"}
        for config in configs
    ]
    cancelled = False
    for number, (config, entry) in enumerate(zip(configs, builds)):

        def progress(event: ProgressEvent, number: int = number) -> None:
            if progress_cb is not None:
                percent = (number * 100 + event.percent) / len(configs)
                progress_cb(replace(event, percent=percent))

        try:
            token.check()
            report = BuildService(
                config,
                api_key=api_key,
                fish_api_key=fish_api_key,
                progress_cb=progress,
                cancel_token=token,
            ).run()
        except BuildCancelled:
            cancelled = True
            entry["status"] = "cancelled"
            break
        except Exception as exc:  # noqa: BLE001 - reported for this SRT
            entry.update(status="error", error=str(exc) or type(exc).__name__)
            if isinstance(exc, FFmpegNotFoundError):
                break  # the others would fail for the same reason
            continue
        entry.update(status=str(report.get("status")), report=report)
        if entry["status"] == "cancelled":
            cancelled = True
            break

    done = [e for e in builds if "report" in e and e["status"] != "cancelled"]
    if cancelled:
        status = "cancelled"
    elif len(done) < len(builds):
        status = "partial" if done else "error"
    else:
        status = "dry_run" if all(c.dry_run for c in configs) else "ok"
    return {"status": status, "builds": builds}
