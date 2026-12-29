"""Pauses and sounds such as [sigh] survive every step up to the TTS request."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from srtspeak.core import ja_yomi, srt_translate
from srtspeak.core.speech_length import spoken_seconds
from srtspeak.core.speech_profiles import CueSpeechProfile, prepare_tts_text
from srtspeak.core.speech_tags import INLINE_SPEECH_TAGS
from srtspeak.core.srt_parser import Cue, format_srt, parse_srt


@pytest.mark.parametrize("tag", INLINE_SPEECH_TAGS)
def test_tag_reaches_the_tts_text(tag: str) -> None:
    text = f"高野山[{tag}]です。"
    (cue,) = parse_srt(format_srt([Cue(1, 0, 1000, text)]))

    def yomi(items, _key):
        sent = items[0]["text"]
        assert tag not in sent  # hidden from the model
        return {"cues": [{"index": 1, "text": sent.replace("高野山", "こうやさん")}]}

    with patch.object(ja_yomi, "_call_chat_json", yomi):
        (cue,) = ja_yomi.convert_cues_batch([cue], "k")
    spoken = prepare_tts_text(cue.text, CueSpeechProfile(style="soft"))
    assert spoken == f"<soft>こうやさん[{tag}]です。</soft>"


@pytest.mark.parametrize("language", ["en", "ja"])
def test_tags_do_not_count_as_spoken_text(language: str) -> None:
    text = "Hello there" if language == "en" else "こんにちは"
    assert spoken_seconds(f"[sigh]{text}[long-pause]", language) == spoken_seconds(
        text, language
    )
    # A caption for a sound is ordinary text.
    assert spoken_seconds(f"[door] {text}", "en") > spoken_seconds(text, "en")


def test_translation_is_asked_to_keep_tags() -> None:
    with patch.object(
        srt_translate, "request_responses_text", return_value='{"cues": []}'
    ) as request:
        srt_translate.default_chat_fn(
            [], target_lang="en", source_lang="ja", api_key="k", model="m"
        )
    assert "[sigh]" in request.call_args.kwargs["input"][0]["content"]


def test_tags_do_not_count_against_the_translation_length(tmp_path) -> None:
    source = tmp_path / "a.srt"
    source.write_text(
        format_srt([Cue(1, 0, 1000, "Hello[pause]"), Cue(2, 1000, 1600, "Hi")]),
        encoding="utf-8",
    )
    calls = []

    def chat(items, **_kwargs):
        calls.append([item["index"] for item in items])
        texts = {1: "<whisper>Bonjour</whisper>[long-pause]", 2: "Salut[sigh]"}
        return {"cues": [{"index": i, "text": texts[i]} for i in calls[-1]]}

    config = srt_translate.TranslateConfig(
        srt_path=source,
        source_lang="en",
        targets=["fr"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        length_mode="enforce",
    )
    report = srt_translate.run_translate(
        config, api_key="k", progress_cb=lambda _e: None, chat_fn=chat
    )
    assert calls == [[1, 2]]  # nothing was sent again to be shortened
    assert report["targets"]["fr"]["warnings"] == []


@pytest.mark.parametrize("mode", ["hint", "enforce"])
def test_words_replaced_by_a_tag_are_not_a_translation(tmp_path, mode: str) -> None:
    source = tmp_path / "a.srt"
    source.write_text(
        format_srt([Cue(1, 0, 1000, "Hello"), Cue(2, 1000, 2000, "[laugh]")]),
        encoding="utf-8",
    )
    # In "enforce" the first answer is too long and is sent back to be shortened.
    answers = ["[sigh]", "Bonjour"] if mode == "hint" else ["Bonjour " * 9, "[sigh]"]
    good = "Bonjour" if mode == "hint" else ("Bonjour " * 9).strip()

    def chat(items, **_kwargs):
        texts = {1: answers.pop(0), 2: "[laugh]"}
        return {
            "cues": [{"index": i["index"], "text": texts[i["index"]]} for i in items]
        }

    config = srt_translate.TranslateConfig(
        srt_path=source,
        source_lang="en",
        targets=["fr"],
        out_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        length_mode=mode,
    )
    srt_translate.run_translate(
        config, api_key="k", progress_cb=lambda _e: None, chat_fn=chat
    )
    (written,) = (tmp_path / "out").rglob("*.srt")
    assert [c.text for c in parse_srt(written.read_text(encoding="utf-8"))] == [
        good,
        "[laugh]",
    ]
    assert answers == []


def test_cues_with_only_a_tag_are_not_reported_as_untranslated() -> None:
    cues = [Cue(i, i * 1000, i * 1000 + 900, "[laugh]") for i in range(1, 5)]
    assert srt_translate.quality_warnings(cues, cues) == []
    words = [Cue(c.index, c.start_ms, c.end_ms, "Hello") for c in cues]
    assert len(srt_translate.quality_warnings(words, words)) == 1
