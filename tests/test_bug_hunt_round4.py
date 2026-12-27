"""Regression tests for the issues #78 to #86."""

from __future__ import annotations

import json
import signal
import wave
from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import ja_yomi, pipeline
from srtspeak.core.cancel import CancellationToken
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.models import BuildConfig, TranslateConfig
from srtspeak.core.pipeline import loudness_notice
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt
from srtspeak.core.srt_translate import _clean_translation, run_translate


def _ffmpeg_missing() -> bool:
    try:
        resolve_ffmpeg()
    except Exception:  # noqa: BLE001
        return True
    return False


needs_ffmpeg = pytest.mark.skipif(_ffmpeg_missing(), reason="ffmpeg not available")


def _srt(path: Path, texts: list[str]) -> Path:
    cues = [Cue(i, (i - 1) * 1000, i * 1000, t) for i, t in enumerate(texts, 1)]
    path.write_text(format_srt(cues), encoding="utf-8")
    return path


# ----- #78 / #85 command line ------------------------------------------------


@pytest.mark.parametrize(
    "option",
    [
        ("--limit", "0"),
        ("--tts-speed", "9"),
        ("--target-lufs", "5"),
        ("--max-speed", "0.5"),
        ("--tail-pad-ms", "-1"),
    ],
)
@pytest.mark.parametrize("command", ["build", "dry-run"])
def test_wrong_values_are_explained(
    tmp_path: Path, option: tuple[str, str], command: str, capsys
) -> None:
    srt = _srt(tmp_path / "a_en.srt", ["a"])
    with (
        patch.object(cli, "resolve_api_key", return_value="k"),
        pytest.raises(SystemExit) as caught,
    ):
        cli.main([command, "--srt", str(srt), *option])
    assert caught.value.code == 2
    assert option[0].strip("-").replace("-", "_") in capsys.readouterr().err


@pytest.mark.parametrize("command", ["build", "translate"])
def test_missing_key_without_a_terminal(
    tmp_path: Path, command: str, monkeypatch, capsys
) -> None:
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    srt = _srt(tmp_path / "a_en.srt", ["a"])
    args = [command, "--srt", str(srt), *(["--to", "fr"] if command != "build" else [])]
    with (
        patch("srtspeak.core.secrets.load_api_key_secure", return_value=None),
        patch("srtspeak.cli.getpass.getpass", side_effect=EOFError),
    ):
        assert cli.main(args) == 2
    assert "XAI_API_KEY is not set" in capsys.readouterr().err


def test_ctrl_c_works_while_asking_for_the_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_CANCEL", CancellationToken())
    srt = _srt(tmp_path / "a_en.srt", ["a"])
    before = signal.getsignal(signal.SIGINT)
    seen: list[object] = []

    def ask(_prompt: str) -> str:
        seen.append(signal.getsignal(signal.SIGINT))
        raise KeyboardInterrupt

    try:
        with (
            patch("srtspeak.core.secrets.load_api_key_secure", return_value=None),
            patch("srtspeak.cli.getpass.getpass", ask),
        ):
            assert cli.main(["build", "--srt", str(srt)]) == 130
    finally:
        signal.signal(signal.SIGINT, before)
    assert seen == [signal.default_int_handler]


# ----- #79 / #80 cancelled builds and their records ---------------------------


@needs_ffmpeg
def test_other_runs_keep_the_record_of_complete_audio(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["a", "b", "c"])

    def tts(*, out_path: Path, **_kw: object) -> None:
        with wave.open(str(out_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\0\x10" * 4000)

    percents: list[float] = []

    def run(token: CancellationToken | None = None, **kwargs):
        cfg = BuildConfig(
            srt_path=srt,
            lang="en",
            language_code="en",
            out_dir=tmp_path / "out",
            work_dir=tmp_path / "work",
            sample_rate=8000,
            **kwargs,
        )
        if cfg.dry_run:
            return pipeline.dry_run_build(cfg)

        def progress(event) -> None:
            percents.append(event.percent)
            if token is not None and event.stage == "fit" and event.current == 1:
                token.cancel()

        with patch.object(pipeline, "synthesize_to_file", tts):
            return pipeline.run_build(
                cfg, api_key="k", progress_cb=progress, cancel_token=token
            )

    run()
    (record,) = (tmp_path / "out").glob("report_*.json")
    before = record.read_bytes()
    run(dry_run=True)
    run(dry_run=True, limit=1)
    run(limit=2)
    percents.clear()
    assert run(CancellationToken())["status"] == "cancelled"
    assert max(percents) < 100
    assert record.read_bytes() == before
    names = {p.stem.removeprefix(record.stem) for p in record.parent.glob("report_*")}
    assert names == {"", "_dry_run", "_first1_dry_run", "_first2", "_partial"}
    latest = json.loads((tmp_path / "out/report.json").read_text(encoding="utf-8"))
    assert latest["status"] == "cancelled"


# ----- #81 / #82 / #83 translation responses -----------------------------------


@pytest.mark.parametrize(
    ("received", "clean"),
    [
        ("a", "a"),
        (None, ""),
        (5, ""),
        ("<i></i>", ""),
        (r"{\an8}<i>Hi</i>", "Hi"),
        ("a\r\n\r\nb", "a\nb"),
        ("5\n00:00:01,000 --> 00:00:02,000\nx", "x"),
        ("In\n2024", "In\n2024"),
    ],
)
def test_clean_translation(received: object, clean: str) -> None:
    assert _clean_translation(received) == clean


class Chat:
    """Answer with *responses* first, then correctly."""

    def __init__(self, *responses: list[tuple[int, object]]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def __call__(self, items, **_kw):
        self.calls += 1
        rows = (
            self.responses.pop(0)
            if self.responses
            else [(i["index"], "ok") for i in items]
        )
        return {"cues": [{"index": index, "text": text} for index, text in rows]}


def _translate(tmp_path: Path, chat: Chat, **kwargs):
    srt = tmp_path / "talk.srt"
    if not srt.exists():
        _srt(srt, ["一", "二"])
    cfg = TranslateConfig(
        srt_path=srt,
        source_lang="ja",
        targets=["en"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        **kwargs,
    )
    return run_translate(
        cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=chat
    )["targets"]["en"]


@pytest.mark.parametrize("parallel", [1, 2])
@pytest.mark.parametrize(
    "bad",
    [
        [(1, "a"), (1, "b")],
        [(1, "a"), (9, "b")],
        [(1, "a")],
        [(1, "a"), (2, None)],
        [(1, "a"), (2, "<i></i>")],
        [(1, "a"), ("x", "b")],
    ],
)
def test_unusable_response_is_requested_once_more(
    tmp_path: Path, bad: list, parallel: int
) -> None:
    chat = Chat(bad)
    info = _translate(tmp_path, chat, parallel_requests=parallel)
    assert info["ok"], info["errors"]
    assert (chat.calls, info["api_calls"]) == (2, 2)
    cues = parse_srt(Path(info["path"]).read_text(encoding="utf-8"))
    assert [c.text for c in cues] == ["ok", "ok"]


def test_cue_that_stays_empty_is_reported_and_tried_again(tmp_path: Path) -> None:
    empty: list[tuple[int, object]] = [(1, "one"), (2, "<b></b>")]
    info = _translate(tmp_path, Chat(empty, empty))
    assert info["errors"] == ["the translation of cue 2 is empty"]

    sent: list[int] = []

    def chat(items, **_kw):
        sent.extend(i["index"] for i in items)
        return {"cues": [{"index": i["index"], "text": "two"} for i in items]}

    assert _translate(tmp_path, chat)["ok"]  # type: ignore[arg-type]
    assert sent == [2]


def test_empty_translation_can_keep_the_source(tmp_path: Path) -> None:
    chat = Chat([(1, "one"), (2, "")])
    info = _translate(tmp_path, chat, on_empty="keep-source")
    assert chat.calls == 1
    cues = parse_srt(Path(info["path"]).read_text(encoding="utf-8"))
    assert [c.text for c in cues] == ["one", "二"]


def test_error_after_the_retry_names_request_and_reason(tmp_path: Path) -> None:
    bad: list[tuple[int, object]] = [(1, "a"), (1, "b")]
    info = _translate(tmp_path, Chat(bad, bad))
    assert info["errors"] == [
        "request 1/1 (cue 1, 2) failed: the response lacks cue 2"
    ]
    assert info["error_detail"]["kind"] == "batch_failure"


@pytest.mark.parametrize("text", [None, 5])
def test_unusable_yomi_keeps_the_original(tmp_path: Path, text: object) -> None:
    cues = [Cue(1, 0, 1000, "漢字")]
    with patch.object(
        ja_yomi, "_call_chat_json", return_value={"cues": [{"index": 1, "text": text}]}
    ):
        assert (
            ja_yomi.apply_ja_yomi(
                cues, enabled=True, lang="ja", api_key="k", work_dir=tmp_path
            )
            == cues
        )


# ----- #84 loudness -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("actual", "reported"),
    [(-14.9, False), (-13.2, False), (-19.7, True), (None, False)],
)
def test_missed_loudness_is_reported(actual: float | None, reported: bool) -> None:
    notice = loudness_notice({"target_lufs": -14.0, "output_lufs": actual})
    assert bool(notice) is reported
    if notice:
        assert "-19.7" in notice and "-14" in notice
