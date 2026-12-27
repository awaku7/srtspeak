"""SRT parser (stdlib only).

User-facing anomaly messages use English gettext msgids (see ``srtspeak.i18n``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from srtspeak.core.speech_tags import has_removable_tags, strip_tags
from srtspeak.i18n import _


_TS_RE = re.compile(
    r"(?P<h>\d{1,2}):(?P<m>\d{2}):(?P<s>\d{2})[,.](?P<ms>\d{1,3})"
)
_ARROW_RE = re.compile(r"\s*-->\s*")


# A blank line, or the number and times of the next cue when it is missing.
_BLOCK_BREAK_RE = re.compile(
    r"\n\s*\n+|\n(?=[ \t]*\d+[ \t]*\n[ \t]*\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}\s*-->)"
)


class SrtParseError(ValueError):
    """SRT parse failure. ``issues`` holds individual problem strings."""

    def __init__(self, issues: str | list[str]) -> None:
        if isinstance(issues, str):
            issue_list = [issues]
        else:
            issue_list = [str(x) for x in issues if str(x).strip()]
        if not issue_list:
            issue_list = [_("unknown parse error")]
        self.issues: list[str] = issue_list
        super().__init__(self._format())

    def _format(self) -> str:
        if len(self.issues) == 1:
            return _("SRT parse error: {detail}").format(detail=self.issues[0])
        lines = [_("SRT parse error: the following problems were found:")]
        for i, issue in enumerate(self.issues, 1):
            lines.append(f"  {i}. {issue}")
        return "\n".join(lines)


class SrtEncodingError(ValueError):
    """SRT file could not be decoded with supported encodings."""


# Decode order: UTF-8 first, then Japanese legacy (Windows SJIS ≈ cp932).
SRT_TEXT_ENCODINGS: tuple[str, ...] = (
    "utf-8-sig",
    "utf-8",
    "cp932",
    "shift_jis",
    "euc_jp",
)


_KANA_RE = re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff]")
_KANJI_RUN_RE = re.compile(r"[\u3400-\u9fff]+")
_MIXED_WORD_RE = re.compile(r"[A-Za-z][\u3400-\u9fff]|[\u3400-\u9fff][A-Za-z]")
_HALF_KANA_RE = re.compile(r"[\uff66-\uff9f]")
_HALF_KANA_WORD_RE = re.compile(r"[\uff66-\uff9f]{3}")


def _looks_japanese(text: str, encoding: str) -> bool:
    """Tell Japanese from other languages misread as *encoding*.

    Real subtitles practically always contain kana. The rules after that are for
    short files without any.
    """
    if _PRIVATE_USE_RE.search(text):
        return False
    if _KANA_RE.search(text):
        return True
    kanji = _KANJI_RUN_RE.findall(text)
    if encoding == "euc_jp":
        # Chinese (GBK) and Korean (EUC-KR) look the same without kana.
        return not kanji and not _HALF_KANA_RE.search(text)
    # Accented Western letters turn into rare (JIS level 2) kanji or single
    # half-width kana, and curly quotes into one kanji inside a word.
    if any(not 0x88 <= c.encode("cp932")[0] <= 0x97 for run in kanji for c in run):
        return False
    if _HALF_KANA_RE.search(text) and not _HALF_KANA_WORD_RE.search(text):
        return False
    return any(len(run) > 1 for run in kanji) or not _MIXED_WORD_RE.search(text)


def read_srt_text(path: str | Path) -> tuple[str, str]:
    """Read SRT file bytes and decode with encoding fallback.

    UTF-16 is recognized by its byte order mark. Otherwise the order is
    ``utf-8-sig`` → ``utf-8`` → ``cp932`` → ``shift_jis`` → ``euc_jp``.
    Legacy results are accepted only when they look like Japanese, because these
    encodings also "decode" most Western, Chinese and Korean files into garbage.
    Returns ``(text, encoding_name)``. Writers stay UTF-8.

    Raises:
        FileNotFoundError: path missing
        SrtEncodingError: no supported encoding worked
    """
    p = Path(path)
    data = p.read_bytes()
    if not data:
        return "", "utf-8"

    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass  # reported below

    for enc in SRT_TEXT_ENCODINGS:
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc.startswith("utf-8") or _looks_japanese(text, enc):
            return text, enc

    raise SrtEncodingError(
        _(
            "The character encoding of the SRT is not supported. Save the file as "
            "UTF-8 and try again: {path}"
        ).format(path=str(p))
    )


@dataclass(frozen=True)
class Cue:
    index: int
    start_ms: int
    end_ms: int
    text: str

    @property
    def window_ms(self) -> int:
        return self.end_ms - self.start_ms


def _ms_to_ts(ms: int) -> str:
    if ms < 0:
        ms = 0
    h, rem = divmod(ms, 3_600_000)
    mi, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    return f"{h:02d}:{mi:02d}:{s:02d},{milli:03d}"


def parse_timestamp_ms(value: str) -> int:
    m = _TS_RE.fullmatch(value.strip())
    if not m:
        raise SrtParseError(
            _("invalid timestamp: {value} (expected HH:MM:SS,mmm or HH:MM:SS.mmm)").format(
                value=repr(value)
            )
        )
    h = int(m.group("h"))
    mi = int(m.group("m"))
    s = int(m.group("s"))
    if mi >= 60 or s >= 60:
        raise SrtParseError(
            _(
                "invalid timestamp: {value} "
                "(minute and second fields must be below 60)"
            ).format(value=repr(value))
        )
    ms_raw = m.group("ms")
    # pad/truncate to milliseconds
    ms = int((ms_raw + "000")[:3])
    return ((h * 60 + mi) * 60 + s) * 1000 + ms


def _split_blocks(text: str) -> list[str]:
    # normalize newlines, strip BOM already handled by caller encoding
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    return _BLOCK_BREAK_RE.split(normalized)


def _parse_block(
    block: str, block_no: int, *, keep_speech_tags: bool
) -> tuple[Cue | None, list[str]]:
    """Parse one block. Success: (Cue, []); failure: (None, issues)."""
    issues: list[str] = []
    lines = [ln for ln in block.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return None, []

    # index
    try:
        index = int(lines[0].strip())
    except ValueError:
        issues.append(
            _("block {block_no}: cue index is not a number: {value}").format(
                block_no=block_no,
                value=repr(lines[0]),
            )
        )
        return None, issues

    if index < 1:
        issues.append(
            _(
                "block {block_no}: cue index must be a positive integer: {value}"
            ).format(block_no=block_no, value=index)
        )
        return None, issues

    label = _("cue {index}").format(index=index)

    if len(lines) < 2:
        issues.append(
            _("{label}: missing timing line").format(label=label)
        )
        return None, issues

    timing = lines[1].strip()
    parts = _ARROW_RE.split(timing)
    if len(parts) != 2:
        issues.append(
            _("{label}: invalid timing line: {timing} (expected start --> end)").format(
                label=label,
                timing=repr(timing),
            )
        )
        return None, issues

    start_ms: int | None = None
    end_ms: int | None = None
    try:
        start_ms = parse_timestamp_ms(parts[0].strip())
    except SrtParseError as exc:
        detail = exc.issues[0] if exc.issues else str(exc)
        issues.append(
            _("{label}: start {detail}").format(label=label, detail=detail)
        )

    end_token = parts[1].strip().split()[0] if parts[1].strip() else ""
    try:
        end_ms = parse_timestamp_ms(end_token)
    except SrtParseError as exc:
        detail = exc.issues[0] if exc.issues else str(exc)
        issues.append(
            _("{label}: end {detail}").format(label=label, detail=detail)
        )

    if start_ms is not None and end_ms is not None and end_ms <= start_ms:
        issues.append(
            _(
                "{label}: end time is not after start time "
                "({start} → {end}, non-positive duration)"
            ).format(
                label=label,
                start=_ms_to_ts(start_ms),
                end=_ms_to_ts(end_ms),
            )
        )

    text_lines = lines[2:]
    text = "\n".join(ln.strip() for ln in text_lines).strip()
    # remove simple HTML-ish tags often found in SRT
    text = strip_tags(text, keep_speech_tags=keep_speech_tags).strip()
    if not strip_tags(text, keep_speech_tags=False).strip():
        issues.append(_("{label}: text is empty").format(label=label))
    elif len(text) > 15_000:
        issues.append(
            _("{label}: text exceeds 15000 characters ({n} characters)").format(
                label=label,
                n=len(text),
            )
        )

    if issues:
        return None, issues

    assert start_ms is not None and end_ms is not None
    return (
        Cue(index=index, start_ms=start_ms, end_ms=end_ms, text=text),
        [],
    )


def parse_srt(
    source: str, *, fix_overlap: bool = True, keep_speech_tags: bool = True
) -> list[Cue]:
    """Parse SRT text into cues. Anomalies raise :class:`SrtParseError`.

    Collect as many issues as practical into ``issues``.
    HTML-like tags are removed; xAI speech tags stay unless *keep_speech_tags*
    is false (translation and glossary work on plain subtitle text).
    """
    cues: list[Cue] = []
    issues: list[str] = []

    blocks = _split_blocks(source)
    for block_no, block in enumerate(blocks, 1):
        cue, block_issues = _parse_block(
            block, block_no, keep_speech_tags=keep_speech_tags
        )
        if block_issues:
            issues.extend(block_issues)
            continue
        if cue is not None:
            cues.append(cue)

    seen_indices: set[int] = set()
    duplicate_indices: set[int] = set()
    for cue in cues:
        if cue.index in seen_indices:
            duplicate_indices.add(cue.index)
        seen_indices.add(cue.index)
    for index in sorted(duplicate_indices):
        issues.append(_("duplicate cue index: {index}").format(index=index))

    if not cues and not issues:
        raise SrtParseError(
            _("no cues found in SRT (empty file or invalid format)")
        )

    if not cues and issues:
        raise SrtParseError(issues)

    if issues:
        raise SrtParseError(issues)

    # Shift later cues forward when duration survives; reject fully-contained cues.
    if fix_overlap:
        ordered = sorted(cues, key=lambda c: (c.start_ms, c.index))
        fixed: list[Cue] = []
        for cue in ordered:
            if not fixed:
                fixed.append(cue)
                continue
            prev = fixed[-1]
            if cue.start_ms < prev.end_ms:
                if cue.end_ms <= prev.end_ms:
                    raise SrtParseError(
                        _(
                            "cues {a} and {b} overlap in time: [{sa},{ea}) and "
                            "[{sb},{eb}) (half-open [start,end); adjacent is allowed)"
                        ).format(
                            a=prev.index,
                            b=cue.index,
                            sa=prev.start_ms,
                            ea=prev.end_ms,
                            sb=cue.start_ms,
                            eb=cue.end_ms,
                        )
                    )
                new_start = prev.end_ms
                new_end = cue.end_ms
                fixed.append(replace(cue, start_ms=new_start, end_ms=new_end))
            else:
                fixed.append(cue)
        fixed.sort(key=lambda c: c.index)
        return fixed
    return cues


def has_dropped_formatting(source: str) -> bool:
    """Return True when parsing drops tags such as ``<i>`` or cue positions."""
    for block in _split_blocks(source):
        lines = block.strip("\n").split("\n")
        if len(lines) < 2:
            continue
        timing = _ARROW_RE.split(lines[1].strip())
        if len(timing) == 2 and len(timing[1].split()) > 1:
            return True
        if has_removable_tags("\n".join(lines[2:])):
            return True
    return False


def apply_limit(cues: list[Cue], limit: int | None) -> list[Cue]:
    if limit is None:
        return list(cues)
    if limit < 1:
        raise ValueError(_("limit must be >= 1"))
    return list(cues[:limit])

def format_timestamp_ms(ms: int) -> str:
    """Format milliseconds as ``HH:MM:SS,mmm`` (SRT comma style)."""
    return _ms_to_ts(ms)


def format_srt(cues: list[Cue]) -> str:
    """Serialize cues to SRT text (LF, trailing newline).

    Timing values are taken only from ``Cue`` fields (language-only delta safe).
    """
    if not cues:
        raise ValueError(_("no cues to format"))
    blocks: list[str] = []
    for cue in cues:
        if not cue.text or not str(cue.text).strip():
            raise ValueError(
                _("cue {index}: text is empty").format(index=cue.index)
            )
        nl = chr(10)
        block = (
            f"{cue.index}{nl}"
            f"{_ms_to_ts(cue.start_ms)} --> {_ms_to_ts(cue.end_ms)}{nl}"
            f"{cue.text.strip()}{nl}"
        )
        blocks.append(block)
    return (chr(10).join(blocks) + chr(10))
