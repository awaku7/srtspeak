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
