"""Multilingual SRT translation (timing-lock, language-only delta).

Uses xAI Responses REST structured JSON, same pattern as ja_yomi.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import queue
import re
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.languages import normalize_language_code
from srtspeak.core.models import TranslateConfig
from srtspeak.core.perf import log_perf
from srtspeak.core.progress import ProgressEvent
from srtspeak.core.report import write_json
from srtspeak.core.speech_profiles import speech_profile_path
from srtspeak.core.speech_tags import strip_tags
from srtspeak.core.srt_parser import (
    Cue,
    apply_limit,
    format_srt,
    parse_srt,
    read_srt_text,
)
from srtspeak.core.speech_length import (
    chars_per_second,
    matching_chars,
    max_matching_chars,
    spoken_seconds,
    without_tags,
)
from srtspeak.core.util import DEFAULT_WORK_DIR
from srtspeak.core.xai_responses import (
    DEFAULT_REASONING_EFFORT,
    ResponsesAPIError,
    request_responses_text,
)
from srtspeak.i18n import _

ProgressCb = Callable[[ProgressEvent], None]
ChatFn = Callable[..., dict[str, Any]]

_NEWLINE_RE = re.compile(r"\r\n?|[\u2028\u2029]")
_BLANK_LINES_RE = re.compile(r"\n(?:[^\S\n]*\n)+")
# Number and times of a cue: as text they would start a new cue in the SRT.
_CUE_HEADER_RE = re.compile(
    r"^(?:[^\S\n]*\d+[^\S\n]*\n)?[^\S\n]*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->.*$",
    re.MULTILINE,
)


class TranslateError(ValueError):
    """Translation pipeline failure."""


class TranslateBatchError(TranslateError):
    """One request failed, also after the retry of an unusable response."""

    def __init__(
        self, batch: int, total: int, indexes: Sequence[int], detail: str
    ) -> None:
        super().__init__(
            _("request {batch}/{total} (cue {indexes}) failed: {detail}").format(
                batch=batch,
                total=total,
                indexes=_index_list(indexes),
                detail=detail,
            )
        )


def _index_list(indexes: Sequence[int], limit: int = 10) -> str:
    text = ", ".join(str(index) for index in indexes[:limit])
    return f"{text}, …" if len(indexes) > limit else text


_TIMEOUT_S = 300

_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "cues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["index", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["cues"],
    "additionalProperties": False,
}

# chars/sec heuristics (design §4.4)
_SAFETY = 0.85


def budget_chars(window_ms: int, language_code: str, *, safety: float = _SAFETY) -> int:
    """Estimate max characters for a cue window."""
    cps = chars_per_second(language_code)
    raw = (max(window_ms, 0) / 1000.0) * cps * safety
    return max(8, math.floor(raw))


def _clean_translation(text: object) -> str:
    """Return text that is safe inside one SRT cue; empty when nothing is left."""
    if not isinstance(text, str):
        return ""
    cleaned = strip_tags(_NEWLINE_RE.sub("\n", text), keep_speech_tags=True)
    cleaned = _BLANK_LINES_RE.sub("\n", _CUE_HEADER_RE.sub("", cleaned)).strip()
    return cleaned if strip_tags(cleaned, keep_speech_tags=False).strip() else ""


def _read_response(
    result: object, batch: Sequence[Cue], *, allow_empty: bool
) -> tuple[dict[int, str], str | None]:
    """Return the translations by cue index, and why they cannot be used."""
    entries = result.get("cues") if isinstance(result, dict) else None
    entries = entries if isinstance(entries, list) else []
    # A cue whose words became nothing but [sigh] has lost its translation.
    spoken = {cue.index for cue in batch if without_tags(cue.text)}
    texts: dict[int, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            index = int(entry["index"])
        except (KeyError, TypeError, ValueError):
            continue
        text = _clean_translation(entry.get("text"))
        texts[index] = "" if index in spoken and not without_tags(text) else text
    if len(entries) != len(batch):
        return texts, _("the response has {got} cues instead of {expected}").format(
            got=len(entries), expected=len(batch)
        )
    missing = [cue.index for cue in batch if cue.index not in texts]
    if missing:
        return texts, _("the response lacks cue {indexes}").format(
            indexes=_index_list(missing)
        )
    empty = [cue.index for cue in batch if not texts[cue.index]]
    if empty and not allow_empty:
        return texts, _("the translation of cue {indexes} is empty").format(
            indexes=_index_list(empty)
        )
    return texts, None


def _length_goal(cue: Cue, source_lang: str, target: str) -> tuple[int, int]:
    """Return (ideal, maximum) characters: as long to say as the source, and
    short enough for the display time."""
    window = budget_chars(cue.window_ms, target)
    ideal = min(matching_chars(cue.text, source_lang, target), window)
    return ideal, min(window, max_matching_chars(ideal))


def speech_length_ratio(
    src: Sequence[Cue], out: Sequence[Cue], source_lang: str, target: str
) -> float | None:
    """Estimated spoken time of the translation divided by that of the source."""
    source = sum(spoken_seconds(cue.text, source_lang) for cue in src)
    if source <= 0:
        return None
    return round(sum(spoken_seconds(cue.text, target) for cue in out) / source, 2)


def validate_structure_lock(src: Sequence[Cue], out: Sequence[Cue]) -> None:
    """Assert language-only delta: count/index/ms identical."""
    if len(out) != len(src):
        raise TranslateError(
            f"cue count mismatch: out={len(out)} src={len(src)}"
        )
    for a, b in zip(src, out):
        if a.index != b.index:
            raise TranslateError(
                f"index mismatch: src={a.index} out={b.index}"
            )
        if a.start_ms != b.start_ms or a.end_ms != b.end_ms:
            raise TranslateError(
                f"timing mismatch at index {a.index}: "
                f"src=[{a.start_ms},{a.end_ms}) out=[{b.start_ms},{b.end_ms})"
            )


def quality_warnings(
    src: Sequence[Cue],
    out: Sequence[Cue],
    *,
    identical_ratio_warn: float = 0.25,
) -> list[str]:
    """Soft quality checks (structure already locked)."""
    warnings: list[str] = []
    if len(src) != len(out):
        return warnings
    empty_idx: list[int] = []
    identical_idx: list[int] = []
    for a, b in zip(src, out):
        bt = (b.text or "").strip()
        at = (a.text or "").strip()
        if not bt:
            empty_idx.append(a.index)
        elif bt == at and without_tags(at):  # [laugh] alone stays as it is
            identical_idx.append(a.index)
    n = max(len(src), 1)
    if empty_idx:
        msg = _("the translation of cue {indexes} is empty").format(
            indexes=_index_list(empty_idx)
        )
        warnings.append(msg)
    if identical_idx:
        ratio = len(identical_idx) / n
        if ratio >= identical_ratio_warn or len(identical_idx) >= 3:
            msg = _(
                "{count} of {total} cues are the same as the source (cue {indexes})"
            ).format(
                count=len(identical_idx), total=n, indexes=_index_list(identical_idx)
            )
            warnings.append(msg)
    return warnings


def length_warnings(out: Sequence[Cue], target: str) -> list[str]:
    """Report cues whose translation is too long for their display time."""
    over = [
        cue.index
        for cue in out
        if len(without_tags(cue.text or "")) > budget_chars(cue.window_ms, target)
    ]
    if not over:
        return []
    return [
        _(
            "{count} of {total} cues are too long for their display time (cue {indexes})"
        ).format(count=len(over), total=len(out), indexes=_index_list(over))
    ]


def merge_translated_cues(
    src: Sequence[Cue],
    translated: dict[int, str],
    *,
    on_empty: str = "fail",
) -> list[Cue]:
    """Build output cues from source structure + translated texts."""
    missing = [c.index for c in src if c.index not in translated]
    if missing:
        raise TranslateError(f"missing translated index: {missing[:10]}")
    out: list[Cue] = []
    for cue in src:
        text = translated[cue.index]
        # Also for cached text, which older versions stored as received.
        cleaned = _clean_translation(text)
        if not cleaned:
            if on_empty == "keep-source":
                out.append(cue)
                continue
            raise TranslateError(
                _("the translation of cue {indexes} is empty").format(
                    indexes=cue.index
                )
            )
        if len(cleaned) > 15_000:
            raise TranslateError(
                f"text exceeds 15000 characters at index {cue.index}"
            )
        out.append(replace(cue, text=cleaned))
    validate_structure_lock(src, out)
    return out


def _cache_file_token(target: str, out_name: str) -> str:
    """Stable file token from output SRT path pieces (target dir + file name)."""
    tgt = _target_dir_name(target)
    # Windows-safe single path segment
    safe = out_name.replace("\\", "_").replace("/", "_").replace(":", "_")
    return f"{tgt}__{safe}.json"


def _load_out_cache(path: Path) -> dict[str, dict[str, str]]:
    """Load index -> {{src, tgt}} cache keyed by output file name."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, dict[str, str]] = {}
    for k, v in data.items():
        if str(k).startswith("_"):
            continue
        if isinstance(v, dict):
            src = v.get("src")
            tgt = v.get("tgt")
            if isinstance(src, str) and isinstance(tgt, str):
                out[str(k)] = {"src": src, "tgt": tgt}
        elif isinstance(v, str):
            # legacy flat value without src — not reusable safely
            continue
    return out


def _save_out_cache(
    path: Path,
    cache: dict[str, dict[str, str]],
    *,
    out_name: str,
    target: str,
    source: Path,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, object] = {
        "_version": 2,
        "_out_name": out_name,
        "_target": normalize_language_code(target),
        "_source": str(Path(source).resolve()),
    }
    for k, v in cache.items():
        if str(k).startswith("_"):
            continue
        if isinstance(v, dict) and "src" in v and "tgt" in v:
            payload[str(k)] = {"src": v["src"], "tgt": v["tgt"]}
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _with_suffix(file_name: str, suffix: str) -> str:
    path = Path(file_name)
    return f"{path.stem}{suffix}{path.suffix}"


def _belongs_to_other_source(cache_path: Path, source: Path) -> bool:
    """Return True when this output name was last used for another existing SRT."""
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        other = Path(data["_source"])
        # A moved or deleted source no longer needs its translation protected.
        return other.is_file() and not other.samefile(source)
    except (OSError, ValueError, KeyError, TypeError):
        return False


class _OutputFiles:
    """Choose where to write, so that no work of the user is overwritten.

    A translation may be replaced only while it is exactly what this app wrote and
    has no speech settings, which would no longer match the new text.
    """

    def __init__(self, folder: Path, cache_path: Path) -> None:
        self._folder = folder
        self._cache_path = cache_path
        self._record = cache_path.with_name(cache_path.stem + ".written.json")
        try:
            data = json.loads(self._record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self._written: dict[str, str] = data if isinstance(data, dict) else {}

    @staticmethod
    def _read(path: Path) -> str | None:
        """Return the text with LF, or None when it is not readable text."""
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None

    @staticmethod
    def _digest(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def adopt(self, name: str, source: Sequence[Cue]) -> None:
        """Recognize a file of an older version, which kept no record.

        Call this before translating: the file must be exactly the cached
        translation with the times of *source*, or it may have been edited.
        """
        text = self._read(self._folder / name)
        if text is None or name in self._written:
            return
        cache = _load_out_cache(self._cache_path)
        try:
            cues = parse_srt(text, fix_overlap=False)
            validate_structure_lock(source, cues)
            if format_srt(cues) != text:  # e.g. <i>, which parsing drops
                return
        except ValueError:
            return
        for cue in cues:
            entry = cache.get(str(cue.index))
            if entry is None or cue.text not in (
                _clean_translation(entry["tgt"]),
                entry["src"],  # kept because the translation was empty
            ):
                return
        self._written[name] = self._digest(text)

    def write(self, base: str, token: str, suffix: str, text: str) -> tuple[Path, bool]:
        """Write ``{base}_{token}{suffix}.srt``; return the path used and whether
        another file was left alone for it."""
        number = 0
        while True:
            extra = "" if number == 0 else "_new" if number == 1 else f"_new{number}"
            path = self._folder / f"{base}{extra}_{token}{suffix}.srt"
            current = self._read(path)
            if current == text:
                break
            replaceable = not path.exists() or (
                current is not None
                and self._written.get(path.name) == self._digest(current)
            )
            if replaceable and not speech_profile_path(path).exists():
                path.write_text(text, encoding="utf-8", newline="\n")
                break
            number += 1
        self._written[path.name] = self._digest(text)
        # Without the record the file is only kept once too often.
        with contextlib.suppress(OSError):
            write_json(self._record, self._written)
        return path, number > 0


def _load_glossary(path: Path | None) -> dict[str, Any]:
    from srtspeak.core.translate_glossary import GlossaryError, load_glossary

    try:
        return load_glossary(path)
    except GlossaryError as exc:
        raise TranslateError(str(exc)) from exc


def _glossary_hash(glossary: dict[str, Any]) -> str:
    if not glossary:
        return ""
    raw = json.dumps(glossary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _glossary_prompt_block(glossary: dict[str, Any], target_lang: str) -> str:
    if not glossary:
        return ""
    lines: list[str] = []
    tone = glossary.get("tone")
    if tone:
        lines.append(f"Tone: {tone}")
    dnt = glossary.get("do_not_translate") or []
    if isinstance(dnt, str):
        dnt = [dnt]
    if dnt:
        lines.append("Do not translate: " + ", ".join(str(x) for x in dnt))
    terms = glossary.get("terms") or []
    for t in terms:
        if not isinstance(t, dict):
            continue
        src = t.get("source", "")
        if t.get("keep"):
            lines.append(f'- "{src}" => keep "{t["keep"]}"')
            continue
        # prefer target-specific, then en, then any
        values = {str(k).lower().replace("_", "-"): v for k, v in t.items()}
        wanted = target_lang.lower()
        tgt_val = values.get(wanted) or values.get(wanted.split("-")[0])
        if tgt_val:
            lines.append(f'- "{src}" => "{tgt_val}"')
    if not lines:
        return ""
    return "Glossary:\n" + "\n".join(lines)


def default_chat_fn(
    items: list[dict[str, Any]],
    *,
    target_lang: str,
    source_lang: str,
    api_key: str,
    model: str,
    glossary: dict[str, Any] | None = None,
    length_mode: str = "off",
    context_items: list[dict[str, Any]] | None = None,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> dict[str, Any]:
    """Call Grok Responses with structured JSON (index+text only)."""
    glossary = glossary or {}
    gloss_block = _glossary_prompt_block(glossary, target_lang)
    length_note = ""
    if length_mode in ("hint", "enforce"):
        length_note = (
            "7. The translation is read aloud in the time of the original. "
            "target_chars is the length that takes as long to say as the source: "
            "stay close to it by choosing shorter or fuller wording. "
            "Never exceed max_chars. Speech tags do not count. Do not drop key facts or add new ones.\n"
        )
    system = (
        f"You translate subtitle cues from {source_lang} to {target_lang}.\n"
        "Rules:\n"
        "1. Output ONLY the translation for each cue text. No commentary.\n"
        "2. Keep the same number of items and the same index values.\n"
        "3. Do not merge or split cues.\n"
        "4. Prefer glossary terms when provided.\n"
        "5. Subtitle style: concise, match source tone.\n"
        "6. Do not invent HTML tags. Keep speech tags in brackets, such as [pause] "
        "or [sigh], unchanged at the matching place.\n"
        f"{length_note}"
        f"{gloss_block}"
    ).strip()
    user_payload: dict[str, Any] = {"cues": items}
    if context_items:
        user_payload["context_previous"] = context_items
    try:
        text = request_responses_text(
            api_key=api_key,
            model=model,
            input=[
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False),
                },
            ],
            schema_name="translated_cues",
            schema=_JSON_SCHEMA,
            strict=True,
            temperature=0.2,
            max_output_tokens=32000,
            timeout=_TIMEOUT_S,
            reasoning_effort=reasoning_effort,
        )
        result = json.loads(text)
        if not isinstance(result, dict):
            raise TypeError("expected a JSON object")
        return result
    except ResponsesAPIError as exc:
        raise TranslateError(f"Grok Responses API error: {exc}") from exc
    except (json.JSONDecodeError, ValueError) as exc:
        raise TranslateError(f"Grok Responses output parse failed: {exc}") from exc


def _normalize_targets(
    targets: Sequence[str], source_lang: str
) -> tuple[list[str], list[str]]:
    """Return (normalized targets, skipped same-as-source)."""
    out: list[str] = []
    skipped: list[str] = []
    seen: set[str] = set()
    src_norm = normalize_language_code(source_lang)
    for t in targets:
        code = normalize_language_code(t)
        if code in seen:
            raise TranslateError(f"duplicate target language: {code}")
        seen.add(code)
        if code == src_norm:
            skipped.append(code)
            continue
        out.append(code)
    return out, skipped


def _target_dir_name(target: str) -> str:
    """Directory/file token for a target; keep BCP-47 (pt-BR ≠ pt-PT)."""
    return normalize_language_code(target)


def _output_srt_name(cfg: TranslateConfig, target: str, source_stem: str) -> str:
    token = _target_dir_name(target)
    if cfg.naming == "gran_tenku":
        return f"GRAN_TENKU_{token}.srt"
    return f"{source_stem}_{token}.srt"


def _emit(
    cb: ProgressCb,
    *,
    percent: float,
    stage: str,
    current: int,
    total: int,
    message: str = "",
    lang: str | None = None,
) -> None:
    cb(
        ProgressEvent(
            percent=round(max(0.0, min(100.0, percent)), 4),
            stage=stage,
            current=current,
            total=total,
            message=message,
            lang=lang,
        )
    )



def _measure_chat_call(
    call: Callable[[], dict[str, Any]],
    *,
    operation: str,
    target: str,
    model: str,
    batch: str,
    items: list[dict[str, Any]],
    gate: Callable[[], contextlib.AbstractContextManager[None]] = contextlib.nullcontext,
) -> tuple[dict[str, Any], float]:
    """Time one model request and log counts only (never subtitle text)."""
    # Wait for a free request slot first, so the time is only the request itself.
    with gate():
        started = time.perf_counter()
        status = "ok"
        error_type: str | None = None
        try:
            result = call()
        except BuildCancelled:
            status = "cancelled"
            raise
        except Exception as exc:
            status = "error"
            error_type = type(exc).__name__
            raise
        finally:
            elapsed = time.perf_counter() - started
            event: dict[str, Any] = {
                "event": "api_call",
                "operation": operation,
                "target": target,
                "model": model,
                "batch": batch,
                "cue_count": len(items),
                "cue_chars": sum(len(str(item.get("text", ""))) for item in items),
                "elapsed_s": round(elapsed, 3),
                "status": status,
            }
            if error_type:
                event["error_type"] = error_type
            log_perf(**event)
    return result, elapsed


class _RequestSlots:
    """Limit requests in flight over all targets."""

    def __init__(self, count: int, cancel_token: CancellationToken | None) -> None:
        self._slots = threading.BoundedSemaphore(count)
        self._cancel_token = cancel_token

    @contextlib.contextmanager
    def hold(self, abandoned: threading.Event) -> Iterator[None]:
        """Wait for a slot; never start a request nobody waits for any more."""

        def check() -> None:
            if self._cancel_token is not None:
                self._cancel_token.check()
            if abandoned.is_set():
                raise BuildCancelled("translation target stopped")

        while not self._slots.acquire(timeout=0.1):
            check()
        try:
            check()
            yield
        finally:
            self._slots.release()


def _run_parallel_chat_queue(
    plans: list[dict[str, Any]],
    *,
    max_workers: int,
    gate: Callable[[], contextlib.AbstractContextManager[None]],
    chat_fn: ChatFn,
    target: str,
    source_lang: str,
    api_key: str,
    model: str,
    glossary: dict[str, Any],
    length_mode: str,
    progress_cb: ProgressCb,
    heartbeat_s: float,
    total_batches: int,
    current_percent: Callable[[], float],
    current_completed: Callable[[], int],
    on_submit: Callable[[dict[str, Any]], None],
    on_result: Callable[
        [dict[str, Any], dict[str, Any] | None, float, BaseException | None], None
    ],
    cancel_token: CancellationToken | None,
) -> None:
    """Keep a bounded set of requests busy; handle results as soon as they arrive."""
    results: queue.Queue[
        tuple[dict[str, Any], dict[str, Any] | None, float, BaseException | None]
    ] = queue.Queue()
    plan_iter = iter(plans)
    active = 0
    last_submitted = 0

    def _run_plan(plan: dict[str, Any]) -> None:
        batch_number = int(plan["batch_number"])
        items = plan["items"]
        call = partial(
            chat_fn,
            items,
            target_lang=target,
            source_lang=source_lang,
            api_key=api_key,
            model=model,
            glossary=glossary,
            length_mode=length_mode,
            context_items=plan["context_items"] or None,
        )
        try:
            raw, elapsed = _measure_chat_call(
                call,
                gate=gate,
                operation="translate",
                target=target,
                model=model,
                batch=f"{batch_number}/{total_batches}",
                items=items,
            )
            results.put((plan, raw, elapsed, None))
        except BaseException as exc:  # noqa: BLE001 — report every worker completion
            results.put((plan, None, 0.0, exc))

    def _fill_workers() -> None:
        nonlocal active, last_submitted
        while active < max_workers:
            try:
                plan = next(plan_iter)
            except StopIteration:
                return
            on_submit(plan)
            threading.Thread(
                target=_run_plan,
                args=(plan,),
                name=f"translate-batch-{plan['batch_number']}",
                daemon=True,
            ).start()
            active += 1
            last_submitted = int(plan["batch_number"])

    _fill_workers()
    wait_s = max(0.05, float(heartbeat_s) if heartbeat_s > 0 else 0.1)
    started = time.perf_counter()
    last_pulse = started
    while active:
        if cancel_token is not None:
            cancel_token.check()
        try:
            plan, raw, elapsed, error = results.get(timeout=wait_s)
        except queue.Empty:
            now = time.perf_counter()
            if heartbeat_s > 0 and now - last_pulse >= heartbeat_s:
                elapsed = now - started
                frac = 1.0 - (1.0 / (1.0 + elapsed / 45.0))
                pct = min(99.0, current_percent() + 4.0 * frac)
                _emit(
                    progress_cb,
                    percent=pct,
                    stage="translate",
                    current=min(current_completed() + 1, total_batches),
                    total=total_batches,
                    message=(
                        f"{target} batches through {last_submitted}/{total_batches} "
                        f"waiting for API response... {int(elapsed)}s"
                    ),
                    lang=target,
                )
                last_pulse = now
            continue

        active -= 1
        if cancel_token is not None:
            cancel_token.check()
        if error is None and raw is not None:
            _fill_workers()
        on_result(plan, raw, elapsed, error)


def _chat_with_heartbeat(
    chat_fn: ChatFn,
    items: list[dict[str, Any]],
    *,
    target_lang: str,
    source_lang: str,
    api_key: str,
    model: str,
    glossary: dict[str, Any] | None,
    length_mode: str,
    context_items: list[dict[str, Any]] | None,
    progress_cb: ProgressCb,
    heartbeat_s: float,
    percent: float,
    current_batch: int,
    total_batches: int,
    done_base: int,
    processed: int,
    total_all: int,
    cancel_token: CancellationToken | None,
) -> dict[str, Any]:
    """Run chat_fn; when heartbeat_s > 0, pulse waiting progress on a side thread."""
    base_msg = f"{target_lang} batch {current_batch}/{total_batches}"
    if heartbeat_s <= 0:
        return chat_fn(
            items,
            target_lang=target_lang,
            source_lang=source_lang,
            api_key=api_key,
            model=model,
            glossary=glossary,
            length_mode=length_mode,
            context_items=context_items,
        )

    result_box: dict[str, Any] = {}
    error_box: list[BaseException] = []

    def _runner() -> None:
        try:
            result_box["raw"] = chat_fn(
                items,
                target_lang=target_lang,
                source_lang=source_lang,
                api_key=api_key,
                model=model,
                glossary=glossary,
                length_mode=length_mode,
                context_items=context_items,
            )
        except BaseException as exc:  # noqa: BLE001 — re-raised after join
            error_box.append(exc)

    worker = threading.Thread(target=_runner, name="translate-chat", daemon=True)
    worker.start()
    started = time.monotonic()
    interval = max(0.05, float(heartbeat_s))
    while worker.is_alive():
        if cancel_token is not None:
            # A cancellation leaves the daemon worker and propagates to caller.
            cancel_token.check()
        worker.join(timeout=interval)
        if not worker.is_alive():
            break
        elapsed = time.monotonic() - started
        # slight asymptotic bump within the current cue-slot (cap +4%)
        frac = 1.0 - (1.0 / (1.0 + elapsed / 45.0))
        pct = min(99.0, percent + 4.0 * frac)
        _emit(
            progress_cb,
            percent=pct,
            stage="translate",
            current=current_batch,
            total=total_batches,
            message=f"{base_msg} waiting for API response... {int(elapsed)}s",
            lang=target_lang,
        )

    if error_box:
        raise error_box[0]
    raw = result_box.get("raw")
    if not isinstance(raw, dict):
        raise TranslateError("chat response must be an object")
    return raw

def _translate_one_target(
    *,
    src_cues: list[Cue],
    cfg: TranslateConfig,
    target: str,
    source_lang: str,
    api_key: str,
    glossary: dict[str, Any],
    gloss_hash: str,
    out_name: str,
    work_root: Path,
    progress_cb: ProgressCb,
    cancel_token: CancellationToken | None,
    chat_fn: ChatFn,
    report_done: Callable[[int], int],
    gate: Callable[[], contextlib.AbstractContextManager[None]],
    total_all: int,
) -> dict[str, Any]:
    del gloss_hash  # retained at call site for report; entry key is out file + src text
    stage_started = time.perf_counter()
    cache_path = work_root / _cache_file_token(target, out_name)
    # Keep the other entries even when they are not used: a trial of the first cues
    # must not discard paid-for translations.
    cache = _load_out_cache(cache_path)

    translated_map: dict[int, str] = {}
    pending: list[Cue] = []
    for cue in src_cues:
        key = str(cue.index)
        entry = None if cfg.no_cache else cache.get(key)
        if (
            entry is not None
            and entry.get("src") == cue.text
            and _clean_translation(entry.get("tgt"))
        ):
            translated_map[cue.index] = entry["tgt"]
        else:
            pending.append(cue)

    processed = len(src_cues) - len(pending)
    total_batches = math.ceil(len(pending) / cfg.batch_size) if pending else 0
    api_calls = 0
    api_seconds = 0.0
    compress_calls = 0
    log_perf(
        event="stage_start",
        stage="translate",
        target=target,
        model=cfg.model,
        cue_count=len(src_cues),
        cache_hits=processed,
        api_cues=len(pending),
        batch_size=cfg.batch_size,
        parallel_requests=cfg.parallel_requests,
        batches=total_batches,
        no_cache=cfg.no_cache,
    )
    _emit(
        progress_cb,
        percent=report_done(processed) / max(total_all, 1) * 100.0,
        stage="translate",
        current=report_done(processed),
        total=total_all,
        message=f"cache hit {processed}/{len(src_cues)}",
        lang=target,
    )

    batch_size = cfg.batch_size
    pos_map = {cue.index: i for i, cue in enumerate(src_cues)}
    batch_plans: list[dict[str, Any]] = []
    for bi in range(0, len(pending), batch_size):
        batch = pending[bi : bi + batch_size]
        ctx: list[dict[str, Any]] = []
        if batch:
            pos = pos_map.get(batch[0].index, 0)
            for j in range(max(0, pos - 2), pos):
                cue = src_cues[j]
                ctx.append({"index": cue.index, "text": cue.text})

        items: list[dict[str, Any]] = []
        for cue in batch:
            item: dict[str, Any] = {"index": cue.index, "text": cue.text}
            if cfg.length_mode in ("hint", "enforce"):
                item["target_chars"], item["max_chars"] = _length_goal(
                    cue, source_lang, target
                )
            items.append(item)
        batch_plans.append(
            {
                "batch": batch,
                "items": items,
                "context_items": ctx,
                "batch_number": bi // batch_size + 1,
                "indexes": [cue.index for cue in batch],
            }
        )

    completed_batches = 0

    def _process_batch_response(
        plan: dict[str, Any], result: dict[str, Any], elapsed: float
    ) -> None:
        nonlocal processed, api_calls, api_seconds, compress_calls, completed_batches
        batch = plan["batch"]
        items = plan["items"]
        batch_number = int(plan["batch_number"])
        batch_indexes = plan["indexes"]
        api_calls += 1
        api_seconds += elapsed

        index_map, problem = _read_response(
            result, batch, allow_empty=cfg.on_empty == "keep-source"
        )
        if problem:
            batch_pct = report_done(processed) / max(total_all, 1) * 100.0
            try:
                api_calls += 1
                retry_result, retry_elapsed = _measure_chat_call(
                    partial(
                        _chat_with_heartbeat,
                        chat_fn,
                        items,
                        target_lang=target,
                        source_lang=source_lang,
                        api_key=api_key,
                        model=cfg.model,
                        glossary=glossary,
                        length_mode=cfg.length_mode,
                        context_items=plan["context_items"] or None,
                        progress_cb=progress_cb,
                        heartbeat_s=float(getattr(cfg, "heartbeat_s", 1.5) or 0.0),
                        percent=batch_pct,
                        current_batch=batch_number,
                        total_batches=total_batches,
                        done_base=0,
                        processed=processed,
                        total_all=total_all,
                        cancel_token=cancel_token,
                    ),
                    gate=gate,
                    operation="translate_retry",
                    target=target,
                    model=cfg.model,
                    batch=f"{batch_number}/{total_batches}",
                    items=items,
                )
                api_seconds += retry_elapsed
            except BuildCancelled:
                raise
            except Exception as exc:
                raise TranslateBatchError(
                    batch_number, total_batches, batch_indexes, str(exc)
                ) from exc
            index_map, problem = _read_response(retry_result, batch, allow_empty=True)
            if problem:
                raise TranslateBatchError(
                    batch_number, total_batches, batch_indexes, problem
                )

        too_long: list[dict[str, Any]] = []
        if cfg.length_mode == "enforce":
            for cue in batch:
                goal, max_c = _length_goal(cue, source_lang, target)
                if len(without_tags(index_map[cue.index])) > max_c:
                    too_long.append(
                        {
                            "index": cue.index,
                            "text": index_map[cue.index],
                            "target_chars": goal,
                            "max_chars": max_c,
                        }
                    )
        if too_long:
            if cancel_token is not None:
                cancel_token.check()
            indexes = [item["index"] for item in too_long]
            _emit(
                progress_cb,
                percent=report_done(processed) / max(total_all, 1) * 100.0,
                stage="translate_compress",
                current=report_done(processed),
                total=total_all,
                message=f"{target} compress index {', '.join(map(str, indexes))}",
                lang=target,
            )
            compress_calls += 1
            api_calls += 1
            comp, comp_elapsed = _measure_chat_call(
                partial(
                    chat_fn,
                    too_long,
                    target_lang=target,
                    source_lang=source_lang,
                    api_key=api_key,
                    model=cfg.model,
                    glossary=glossary,
                    length_mode="enforce",
                    context_items=None,
                ),
                gate=gate,
                operation="translate_compress",
                target=target,
                model=cfg.model,
                batch=f"{batch_number}/{total_batches}",
                items=too_long,
            )
            api_seconds += comp_elapsed
            for entry in comp.get("cues") or []:
                shorter = _clean_translation(entry.get("text"))
                if entry.get("index") in indexes and without_tags(shorter):
                    index_map[entry["index"]] = shorter

        for cue in batch:
            text = index_map[cue.index]
            translated_map[cue.index] = text
            cache[str(cue.index)] = {"src": cue.text, "tgt": text.strip()}
            processed += 1

        completed_batches += 1
        _save_out_cache(
            cache_path, cache, out_name=out_name, target=target, source=cfg.srt_path
        )
        _emit(
            progress_cb,
            percent=report_done(processed) / max(total_all, 1) * 100.0,
            stage="translate",
            current=completed_batches,
            total=total_batches,
            message=f"{target} batch {batch_number}/{total_batches} done",
            lang=target,
        )

    parallel_requests = cfg.parallel_requests
    heartbeat_s = float(getattr(cfg, "heartbeat_s", 1.5) or 0.0)
    if parallel_requests == 1:
        for plan in batch_plans:
            if cancel_token is not None:
                cancel_token.check()
            batch_number = int(plan["batch_number"])
            batch_pct = report_done(processed) / max(total_all, 1) * 100.0
            _emit(
                progress_cb,
                percent=batch_pct,
                stage="translate",
                current=batch_number,
                total=total_batches,
                message=f"{target} batch {batch_number}/{total_batches}",
                lang=target,
            )
            try:
                result, elapsed = _measure_chat_call(
                    partial(
                        _chat_with_heartbeat,
                        chat_fn,
                        plan["items"],
                        target_lang=target,
                        source_lang=source_lang,
                        api_key=api_key,
                        model=cfg.model,
                        glossary=glossary,
                        length_mode=cfg.length_mode,
                        context_items=plan["context_items"] or None,
                        progress_cb=progress_cb,
                        heartbeat_s=heartbeat_s,
                        percent=batch_pct,
                        current_batch=batch_number,
                        total_batches=total_batches,
                        done_base=0,
                        processed=processed,
                        total_all=total_all,
                        cancel_token=cancel_token,
                    ),
                    gate=gate,
                    operation="translate",
                    target=target,
                    model=cfg.model,
                    batch=f"{batch_number}/{total_batches}",
                    items=plan["items"],
                )
            except BuildCancelled:
                raise
            except Exception as exc:
                raise TranslateBatchError(
                    batch_number, total_batches, plan["indexes"], str(exc)
                ) from exc
            _process_batch_response(plan, result, elapsed)
    elif batch_plans:
        def _on_submit(plan: dict[str, Any]) -> None:
            batch_number = int(plan["batch_number"])
            _emit(
                progress_cb,
                percent=report_done(processed) / max(total_all, 1) * 100.0,
                stage="translate",
                current=min(completed_batches + 1, total_batches),
                total=total_batches,
                message=f"{target} batch {batch_number}/{total_batches}",
                lang=target,
            )

        def _on_result(
            plan: dict[str, Any],
            result: dict[str, Any] | None,
            elapsed: float,
            error: BaseException | None,
        ) -> None:
            batch_number = int(plan["batch_number"])
            if error is not None:
                if isinstance(error, BuildCancelled):
                    raise error
                raise TranslateBatchError(
                    batch_number, total_batches, plan["indexes"], str(error)
                ) from error
            if result is None:
                raise TranslateBatchError(
                    batch_number,
                    total_batches,
                    plan["indexes"],
                    _("the API returned no result"),
                )
            _process_batch_response(plan, result, elapsed)

        _run_parallel_chat_queue(
            batch_plans,
            max_workers=parallel_requests,
            gate=gate,
            chat_fn=chat_fn,
            target=target,
            source_lang=source_lang,
            api_key=api_key,
            model=cfg.model,
            glossary=glossary,
            length_mode=cfg.length_mode,
            progress_cb=progress_cb,
            heartbeat_s=heartbeat_s,
            total_batches=total_batches,
            current_percent=lambda: report_done(processed) / max(total_all, 1) * 100.0,
            current_completed=lambda: completed_batches,
            on_submit=_on_submit,
            on_result=_on_result,
            cancel_token=cancel_token,
        )

    _save_out_cache(
        cache_path, cache, out_name=out_name, target=target, source=cfg.srt_path
    )
    out_cues = merge_translated_cues(
        src_cues, translated_map, on_empty=cfg.on_empty
    )
    warnings = quality_warnings(src_cues, out_cues)
    if cfg.length_mode in ("enforce", "report-only"):
        warnings += length_warnings(out_cues, target)
    wall_seconds = time.perf_counter() - stage_started
    log_perf(
        event="stage_summary",
        stage="translate",
        target=target,
        parallel_requests=cfg.parallel_requests,
        cache_hits=len(src_cues) - len(pending),
        api_cues=len(pending),
        api_calls=api_calls,
        compress_calls=compress_calls,
        api_seconds=round(api_seconds, 3),
        wall_seconds=round(wall_seconds, 3),
        non_api_seconds=round(max(0.0, wall_seconds - api_seconds), 3),
    )
    return {
        "cues": out_cues,
        "cache_hits": len(src_cues) - len(pending),
        "api_cues": len(pending),
        "parallel_requests": cfg.parallel_requests,
        "api_calls": api_calls,
        "api_seconds": round(api_seconds, 3),
        "wall_seconds": round(wall_seconds, 3),
        "compress_calls": compress_calls,
        "warnings": warnings,
        "speech_length_ratio": speech_length_ratio(
            src_cues, out_cues, source_lang, target
        ),
    }


def run_translate(
    config: TranslateConfig,
    *,
    api_key: str,
    progress_cb: ProgressCb,
    cancel_token: CancellationToken | None = None,
    chat_fn: ChatFn | None = None,
) -> dict[str, Any]:
    """Run multi-target SRT translation. ``progress_cb`` is required."""
    if progress_cb is None:
        # Allow explicit quiet callers; production CLI/GUI always pass a real cb.
        def progress_cb(_ev: ProgressEvent) -> None:
            return None
    config.validate()
    if not api_key and not config.dry_run:
        raise TranslateError("api_key is required")

    run_started = time.perf_counter()
    send = chat_fn or partial(
        default_chat_fn, reasoning_effort=config.reasoning_effort
    )
    request_lock = threading.Lock()
    request_count = 0

    def chat(*args: Any, **kwargs: Any) -> dict[str, Any]:
        # Counted here so that requests of failed targets are included.
        nonlocal request_count
        with request_lock:
            request_count += 1
        return send(*args, **kwargs)

    source_lang = normalize_language_code(config.source_lang)
    targets, skipped = _normalize_targets(config.targets, source_lang)
    if not targets and not skipped:
        raise TranslateError("no target languages")
    if not targets and skipped:
        raise TranslateError(
            f"all targets skipped (same as source): {skipped}"
        )

    text, srt_encoding = read_srt_text(config.srt_path)
    src_cues = parse_srt(text, fix_overlap=False, keep_speech_tags=False)
    total_cues = len(src_cues)
    src_cues = apply_limit(src_cues, config.limit)
    limit_suffix = (
        f"_first{config.limit}"
        if config.limit is not None and config.limit < total_cues
        else ""
    )
    if not src_cues:
        raise TranslateError("no cues after limit")

    glossary = _load_glossary(config.glossary_path)
    gloss_hash = _glossary_hash(glossary)

    # Cache files named after output SRT (stable across re-runs / cwd).
    work_root = Path(config.work_dir or DEFAULT_WORK_DIR) / "translate" / "by_out"
    work_root.mkdir(parents=True, exist_ok=True)
    out_root = Path(config.out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    total_all = len(targets) * len(src_cues)
    done_base = 0
    source_stem = config.srt_path.stem
    target_results: dict[str, Any] = {}
    ok_n = 0
    fail_n = 0

    _emit(
        progress_cb,
        percent=0.0,
        stage="translate",
        current=0,
        total=total_all,
        message="start",
        lang=None,
    )

    if config.dry_run:
        # estimate only
        for tgt in targets:
            over = 0
            chars = 0
            for c in src_cues:
                chars += len(c.text)
                b = budget_chars(c.window_ms, tgt)
                # rough: assume translation ~ same length * 1.1 for en from ja
                if int(len(without_tags(c.text)) * 1.1) > b:
                    over += 1
            target_results[tgt] = {
                "ok": True,
                "dry_run": True,
                "path": None,
                "cues": len(src_cues),
                "source_chars": chars,
                "budget_over_estimate": over,
                "batches": math.ceil(len(src_cues) / config.batch_size),
            }
            ok_n += 1
            done_base += len(src_cues)
            _emit(
                progress_cb,
                percent=done_base / max(total_all, 1) * 100.0,
                stage="translate",
                current=done_base,
                total=total_all,
                message=f"{tgt} dry-run",
                lang=tgt,
            )
        report_path = out_root / "translate_report.json"
        report = {
            "status": "dry_run",
            "source_lang": source_lang,
            "source_path": str(config.srt_path),
            "source_encoding": srt_encoding,
            "out_dir": str(out_root),
            "report_path": str(report_path),
            "cue_count": len(src_cues),
            "skipped_targets": skipped,
            "targets": target_results,
            "summary": {
                "ok": ok_n,
                "failed": fail_n,
                "skipped": len(skipped),
            },
        }
        write_json(report_path, report)
        _emit(
            progress_cb,
            percent=100.0,
            stage="translate",
            current=total_all,
            total=total_all,
            message="done",
        )
        return report

    done: dict[str, int] = {}
    progress_lock = threading.Lock()
    highest_percent = 0.0
    user_progress = progress_cb

    def shared_progress(event: ProgressEvent) -> None:
        # Targets run side by side; keep the overall percentage from going back.
        nonlocal highest_percent
        with progress_lock:
            highest_percent = max(highest_percent, event.percent)
            user_progress(replace(event, percent=highest_percent))

    slots = _RequestSlots(config.parallel_requests, cancel_token)
    stop = threading.Event()

    def run_target(tgt: str) -> dict[str, Any] | None:
        if cancel_token is not None:
            cancel_token.check()
        if stop.is_set():
            return None

        def report_done(count: int) -> int:
            done[tgt] = count
            return sum(list(done.values()))

        abandoned = threading.Event()
        try:
            tgt_dir = out_root / _target_dir_name(tgt)
            tgt_dir.mkdir(parents=True, exist_ok=True)
            out_name = _output_srt_name(config, tgt, source_stem)
            notes: list[str] = []
            names = {out_name, _with_suffix(out_name, limit_suffix)}
            if any((tgt_dir / name).is_file() for name in names) and _belongs_to_other_source(
                work_root / _cache_file_token(tgt, out_name), config.srt_path
            ):
                canonical = os.path.normcase(str(Path(config.srt_path).resolve()))
                source_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
                taken = out_name
                out_name = f"{source_stem}_{source_id}_{_target_dir_name(tgt)}.srt"
                notes.append(
                    _(
                        "{taken} is the translation of another SRT, so this one was "
                        "saved as {name}"
                    ).format(taken=taken, name=out_name)
                )
            # The cache is shared with a run over all cues.
            first_choice = _with_suffix(out_name, limit_suffix)
            outputs = _OutputFiles(
                tgt_dir, work_root / _cache_file_token(tgt, out_name)
            )
            outputs.adopt(first_choice, src_cues)
            one = _translate_one_target(
                src_cues=src_cues,
                cfg=config,
                target=tgt,
                source_lang=source_lang,
                api_key=api_key,
                glossary=glossary,
                gloss_hash=gloss_hash,
                out_name=out_name,
                work_root=work_root,
                progress_cb=shared_progress,
                cancel_token=cancel_token,
                chat_fn=chat,
                report_done=report_done,
                gate=partial(slots.hold, abandoned),
                total_all=total_all,
            )
            out_cues: list[Cue] = one["cues"]
            # write + re-parse verify
            _emit(
                shared_progress,
                percent=report_done(len(src_cues)) / max(total_all, 1) * 100.0,
                stage="translate_write",
                current=sum(list(done.values())),
                total=total_all,
                message=f"write {first_choice}",
                lang=tgt,
            )
            srt_text = format_srt(out_cues)
            token = _target_dir_name(tgt)
            out_path, kept = outputs.write(
                out_name.removesuffix(f"_{token}.srt"), token, limit_suffix, srt_text
            )
            if kept:
                notes.append(
                    _(
                        "{taken} was edited or has speech settings, so it was kept. "
                        "The new translation was saved as {name}"
                    ).format(taken=first_choice, name=out_path.name)
                )
            reparsed = parse_srt(out_path.read_text(encoding="utf-8"), fix_overlap=False)
            validate_structure_lock(src_cues, reparsed)
            result = {
                "ok": True,
                "path": str(out_path),
                "cues": len(out_cues),
                "cache_hits": one["cache_hits"],
                "api_cues": one["api_cues"],
                "parallel_requests": one["parallel_requests"],
                "api_calls": one["api_calls"],
                "api_seconds": one["api_seconds"],
                "wall_seconds": one["wall_seconds"],
                "compress_calls": one["compress_calls"],
                "speech_length_ratio": one["speech_length_ratio"],
                "warnings": notes + list(one.get("warnings") or []),
                "errors": [],
            }
        except BuildCancelled:
            stop.set()
            raise
        except Exception as exc:  # noqa: BLE001
            if config.fail_fast:
                stop.set()
            err_s = str(exc)
            detail: dict[str, Any] = {"message": err_s}
            if isinstance(exc, TranslateBatchError):
                detail["kind"] = "batch_failure"
            result = {
                "ok": False,
                "path": None,
                "cues": 0,
                "warnings": [],
                "errors": [err_s],
                "error_detail": detail,
            }
        finally:
            abandoned.set()
        overall = report_done(len(src_cues))
        _emit(
            shared_progress,
            percent=overall / max(total_all, 1) * 100.0,
            stage="translate",
            current=min(overall, total_all),
            total=total_all,
            message=f"{tgt} finished",
            lang=tgt,
        )
        return result

    # "Stop at the first failure" needs one target at a time.
    workers = 1 if config.fail_fast else min(len(targets), config.parallel_requests)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {tgt: executor.submit(run_target, tgt) for tgt in targets}
    for tgt, future in futures.items():
        result = future.result()
        if result is None:
            continue
        target_results[tgt] = result
        if result["ok"]:
            ok_n += 1
        else:
            fail_n += 1

    status = "ok" if fail_n == 0 else ("partial" if ok_n else "error")
    warn_n = 0
    for info in target_results.values():
        if isinstance(info, dict):
            warn_n += len(info.get("warnings") or [])
    if warn_n and status == "ok":
        status = "ok_with_warnings"
    report_path = out_root / "translate_report.json"
    report = {
        "status": status,
        "source_lang": source_lang,
        "source_path": str(config.srt_path),
        "source_encoding": srt_encoding,
        "out_dir": str(out_root),
        "report_path": str(report_path),
        "elapsed_seconds": round(time.perf_counter() - run_started, 1),
        "cue_count": len(src_cues),
        "skipped_targets": skipped,
        "targets": target_results,
        "summary": {
            "ok": ok_n,
            "failed": fail_n,
            "skipped": len(skipped),
            "api_calls": request_count,
            "warnings": warn_n,
        },
    }
    write_json(report_path, report)
    _emit(
        progress_cb,
        percent=100.0,
        stage="translate",
        current=total_all,
        total=total_all,
        message="done",
    )
    return report
