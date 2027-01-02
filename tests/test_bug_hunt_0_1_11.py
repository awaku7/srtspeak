"""Regression tests for the issues #49 to #60."""

from __future__ import annotations

import random
import threading
import wave
from pathlib import Path
from unittest.mock import patch

import pytest

from srtspeak import cli
from srtspeak.core import ja_yomi, pipeline, tts_xai
from srtspeak.core.cancel import BuildCancelled, CancellationToken
from srtspeak.core.ffmpeg_resolve import resolve_ffmpeg
from srtspeak.core.languages import guess_lang_from_filename, resolve_language_code
from srtspeak.core.models import BuildConfig, TranslateConfig
from srtspeak.core.speech_tags import has_removable_tags, strip_tags
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt, read_srt_text
from srtspeak.core.srt_translate import run_translate
from srtspeak.core.timeline import _mix_generic
from srtspeak.core.translate_glossary import suggest_glossary
from srtspeak.core.tts_xai import TtsError, build_tts_request_body

RATE = 8000


def _ffmpeg_missing() -> bool:
    try:
        resolve_ffmpeg()
    except Exception:  # noqa: BLE001
        return True
    return False


needs_ffmpeg = pytest.mark.skipif(_ffmpeg_missing(), reason="ffmpeg not available")


def _wav(path: Path, *, rate: int = RATE, channels: int = 1, ms: int = 500) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x10" * (rate * ms // 1000 * channels))
    return path


def _srt(path: Path, texts: list[str]) -> Path:
    cues = [Cue(i, (i - 1) * 1000, i * 1000, t) for i, t in enumerate(texts, 1)]
    path.write_text(format_srt(cues), encoding="utf-8")
    return path


def _good_tts(*, text: str, out_path: Path, **_kw: object) -> None:
    assert text.strip(), "the real client rejects empty text"
    _wav(Path(out_path))


def _build(srt: Path, *, tts=_good_tts, yomi=None, lang="en", run=None, **kwargs):
    root = srt.parent
    cfg = BuildConfig(
        srt_path=srt,
        lang=lang,
        language_code=lang,
        out_dir=root / "out",
        work_dir=root / "work",
        sample_rate=RATE,
        **kwargs,
    )
    with (
        patch.object(pipeline, "synthesize_to_file", tts),
        patch.object(ja_yomi, "_call_chat_json", yomi),
    ):
        return pipeline.run_build(cfg, api_key="k", **(run or {}))


# ----- #49 language of translated files --------------------------------------


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("talk_ja_en.srt", "en"),
        ("talk_en_ja.srt", "ja"),
        ("GRAN_TENKU_japan_fr.srt", "fr"),
        ("日本の旅_en.srt", "en"),
        ("talk_ja_pt-BR.srt", "pt-BR"),
        ("talk_ja_pt-PT.srt", "pt-PT"),
        ("talk_pt.srt", "pt-BR"),
        ("talk_ja_en_edited.srt", "en"),
        ("talk_ja_en_first3.srt", "en"),
        ("talk_ja_en_final.srt", "en"),
        ("japan_trip_de_luxe.srt", "ja"),
    ],
)
def test_language_at_the_end_of_the_name_wins(name: str, code: str) -> None:
    guessed = guess_lang_from_filename(name)
    assert guessed is not None
    assert resolve_language_code(lang=guessed, explicit=None) == code


def test_cli_uses_the_guessed_region(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "talk_ja_pt-PT.srt", ["Olá"])
    with patch.object(cli, "_build_one", return_value={}) as build:
        assert cli.main(["dry-run", "--srt", str(srt)]) == 0
    assert build.call_args.kwargs["lang"] == "pt"
    assert build.call_args.kwargs["language_code"] == "pt-PT"


# ----- #50 / #51 unusable results are not kept ---------------------------------


@pytest.mark.parametrize(
    "data", [b'{"error": "x"}', b"RIFF\x24\0\0\0WAVEfmt data\0\0\0\0"]
)
def test_response_without_audio_is_an_error(tmp_path: Path, data: bytes) -> None:
    with (
        patch.object(tts_xai, "_http_post_bytes", return_value=(data, 200)),
        patch.object(tts_xai, "EMPTY_AUDIO_RETRY_S", ()),
        pytest.raises(TtsError, match="no audio"),
    ):
        tts_xai.synthesize_to_file(
            text="a",
            voice_id="leo",
            language_code="en",
            api_key="k",
            out_path=tmp_path / "a.wav",
        )
    assert not (tmp_path / "a.wav").exists()


@needs_ffmpeg
@pytest.mark.parametrize("parallel", [1, 2])
def test_broken_cache_files_are_replaced(tmp_path: Path, parallel: int) -> None:
    srt = _srt(tmp_path / "a.srt", ["one"])
    _build(srt, parallel_requests=parallel)
    (cached,) = (tmp_path / "work/en/cache").glob("*.wav")
    cached.write_bytes(b"broken")
    report = _build(srt, parallel_requests=parallel)
    assert report["status"] == "ok"
    assert not report["cues"][0]["cache_hit"]


@needs_ffmpeg
def test_empty_yomi_keeps_the_original_text(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["漢字"])
    spoken: list[str] = []

    def tts(*, text: str, out_path: Path, **kw: object) -> None:
        spoken.append(text)
        _good_tts(text=text, out_path=out_path, **kw)

    def yomi(text: str):
        return lambda items, _key: {
            "cues": [{"index": i["index"], "text": text} for i in items]
        }

    _build(srt, lang="ja", tts=tts, yomi=yomi(" "))
    _build(srt, lang="ja", tts=tts, yomi=yomi("かんじ"))
    assert spoken == ["漢字", "かんじ"]


# ----- #52 complete results are not replaced -----------------------------------


@needs_ffmpeg
def test_cancel_and_trial_keep_the_complete_audio(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["a", "b", "c"])
    complete = Path(_build(srt)["track_path"])
    before = complete.read_bytes()

    trial = _build(srt, limit=1)
    assert Path(trial["track_path"]).stem == f"{complete.stem}_first1"

    token = CancellationToken()

    def cancel(event) -> None:
        if event.stage == "fit" and event.current == 1:
            token.cancel()

    cancelled = _build(srt, run={"progress_cb": cancel, "cancel_token": token})
    assert cancelled["status"] == "cancelled"
    assert Path(cancelled["track_path"]).stem == f"{complete.stem}_partial"
    assert Path(cancelled["track_path"]).is_file()
    assert complete.read_bytes() == before
    # A limit that covers everything is a complete result.
    assert Path(_build(srt, limit=3)["track_path"]) == complete


def test_translation_trial_keeps_file_and_cache(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "talk.srt", ["一", "二", "三"])
    sent: list[int] = []

    def run(**kwargs):
        def chat(items, **_kw):
            sent.extend(i["index"] for i in items)
            return {"cues": [{"index": i["index"], "text": "T"} for i in items]}

        cfg = TranslateConfig(
            srt_path=srt,
            source_lang="ja",
            targets=["en"],
            out_dir=tmp_path / "out",
            work_dir=tmp_path / "work",
            **kwargs,
        )
        report = run_translate(
            cfg, api_key="k", progress_cb=lambda _e: None, chat_fn=chat
        )
        return Path(report["targets"]["en"]["path"])

    assert run(limit=1).name == "talk_en_first1.srt"
    complete = run()
    assert complete.name == "talk_en.srt"
    assert sent == [1, 2, 3]  # the trial result was reused
    run(limit=1, no_cache=True)
    assert len(parse_srt(complete.read_text(encoding="utf-8"))) == 3
    sent.clear()
    run()
    assert sent == []  # a trial without the cache does not discard the rest


# ----- #53 / #58 base WAV --------------------------------------------------------


@needs_ffmpeg
def test_narration_beyond_the_base_wav_is_reported(tmp_path: Path) -> None:
    srt = _srt(tmp_path / "a.srt", ["a", "b", "c"])
    short = _wav(tmp_path / "short.wav", ms=1500)
    (notice,) = _build(srt, base_wav=short)["notices"]
    assert "2" in notice and "3" in notice
    assert _build(srt, base_wav=_wav(tmp_path / "l.wav", ms=3000))["notices"] == []


@needs_ffmpeg
@pytest.mark.parametrize(("rate", "channels"), [(96_000, 2), (48_000, 6)])
def test_mp3_of_an_unsupported_base_format(
    tmp_path: Path, rate: int, channels: int
) -> None:
    srt = _srt(tmp_path / "a.srt", ["a"])
    base = _wav(tmp_path / "base.wav", rate=rate, channels=channels, ms=1200)
    report = _build(srt, base_wav=base, also_mp3=True)
    assert Path(report["track_path"]).with_suffix(".mp3").stat().st_size > 0


# ----- #54 mixing ------------------------------------------------------------------


def _mix_reference(canvas: bytearray, overlay: bytes, offset: int, sw: int, ch: int):
    limit = 1 << (sw * 8 - 1)
    for i in range(len(overlay) // 2):
        for channel in range(ch):
            at = ((offset + i) * ch + channel) * sw
            if at + sw > len(canvas):
                return
            value = int.from_bytes(overlay[i * 2 : i * 2 + 2], "little", signed=True)
            value = value >> 8 if sw == 1 else value << (8 * (sw - 2))
            base = int.from_bytes(canvas[at : at + sw], "little", signed=sw > 1)
            bias = 128 if sw == 1 else 0
            mixed = max(-limit, min(limit - 1, base - bias + value)) + bias
            canvas[at : at + sw] = mixed.to_bytes(sw, "little", signed=sw > 1)


@pytest.mark.parametrize("sw", [1, 2, 3, 4])
@pytest.mark.parametrize("ch", [1, 2, 6])
def test_fast_mixing_equals_sample_by_sample_mixing(sw: int, ch: int) -> None:
    rng = random.Random(sw * 10 + ch)
    overlay = rng.randbytes(80)
    for canvas in (rng.randbytes(60 * sw * ch), bytes(60 * sw * ch)):
        for offset in (0, 10, 45, 70):
            fast, slow = bytearray(canvas), bytearray(canvas)
            _mix_generic(fast, overlay, offset, sw, ch)
            _mix_reference(slow, overlay, offset, sw, ch)
            assert fast == slow


# ----- #55 / #56 / #57 SRT text -------------------------------------------------


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        (r"{\an8}Top", "Top"),
        (r"{\pos(1,2)\fs20}<i>Hi</i>", "Hi"),
        ('<font color="#fff" size=3>Hi</font><br/>', "Hi"),
        ("<v Bob Smith>Hi</v> <c.red>there</c>", "Hi there"),
        ("<00:00:01.500>Hi", "Hi"),
        ("<lang en-GB>Hello</lang>", "Hello"),
        ("1 < 2 and 3 > 2", "1 < 2 and 3 > 2"),
        ("I <3 you > me", "I <3 you > me"),
        ("a <b and c> d", "a <b and c> d"),
        ("{note} text", "{note} text"),
    ],
)
def test_only_formatting_is_removed(text: str, plain: str) -> None:
    assert strip_tags(text, keep_speech_tags=True) == plain
    assert has_removable_tags(text) == (text != plain)


def test_speech_tags_are_kept_for_tts_only() -> None:
    text = "<whisper>a</whisper>[pause]"
    assert strip_tags(text, keep_speech_tags=True) == text
    assert strip_tags(text, keep_speech_tags=False) == "a[pause]"


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_utf16_srt(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "a.srt"
    text = "1\r\n00:00:00,000 --> 00:00:01,000\r\nこんにちは\r\n"
    path.write_bytes((b"\xfe\xff" if "be" in encoding else b"") + text.encode(encoding))
    assert parse_srt(read_srt_text(path)[0])[0].text == "こんにちは"


def test_missing_blank_line_between_cues() -> None:
    source = (
        "1\n00:00:00,000 --> 00:00:01,000\nIn\n2024\n"
        "2\n00:00:01,000 --> 00:00:02,000\nb\n"
    )
    assert [c.text for c in parse_srt(source)] == ["In\n2024", "b"]


# ----- #59 / #60 ------------------------------------------------------------------


@pytest.mark.parametrize("second", ["missing", "broken"])
def test_build_all_checks_every_srt_first(tmp_path: Path, second: str) -> None:
    first = _srt(tmp_path / "a_en.srt", ["a"])
    other = tmp_path / "a_fr.srt"
    if second == "broken":
        other.write_text("not an srt", encoding="utf-8")
    with patch.object(cli, "_build_one", side_effect=AssertionError("built")):
        code = cli.main(["build-all", "--map", f"en={first}", "--map", f"fr={other}"])
    assert code == 2


@pytest.mark.parametrize("answers", [False, True])
def test_glossary_suggestion_can_be_cancelled(answers: bool) -> None:
    token = CancellationToken()
    release = threading.Event()

    def chat(**_kw: object) -> dict:
        token.cancel()
        if not answers:
            release.wait(10)
        return {"terms": []}

    try:
        with pytest.raises(BuildCancelled):
            suggest_glossary(
                [Cue(1, 0, 1000, "高野山")],
                source_lang="ja",
                targets=["en"],
                api_key="k",
                chat_fn=chat,
                cancel_token=token,
            )
    finally:
        release.set()


def test_empty_text_is_rejected_by_the_client() -> None:
    with pytest.raises(ValueError, match="empty"):
        build_tts_request_body(text=" ", voice_id="leo", language_code="ja")
