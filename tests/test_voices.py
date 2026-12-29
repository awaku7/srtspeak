"""Tests for Grok voice catalog."""

from __future__ import annotations

import pytest

from srtspeak.core.voices import (
    BUILTIN_VOICES,
    DEFAULT_VOICE_ID,
    VoiceOption,
    list_builtin_voices,
    normalize_voice_id,
    resolve_voice_id,
    validate_voice_id,
    voice_label,
)
from srtspeak.i18n import get_locale, set_locale


def test_default_voice_is_leo() -> None:
    assert DEFAULT_VOICE_ID == "leo"


def test_builtin_contains_documented_voice_ids() -> None:
    ids = {v.voice_id for v in BUILTIN_VOICES}
    for required in (
        "leo",
        "rex",
        "sal",
        "orion",
        "eve",
        "altair",
        "zenith",
        "helios",
        "cosmo",
        "celeste",
        "ursa",
        "sirius",
        "lumen",
        "aurora",
        "liora",
    ):
        assert required in ids
    assert all(v.description != "Docs catalog voice" for v in BUILTIN_VOICES)


def test_documented_voice_metadata() -> None:
    voices = {v.voice_id: v for v in BUILTIN_VOICES}
    expected = {
        "altair": (
            "Elegant, refined, and effortlessly premium",
            ("male", "advertising", "narration"),
        ),
        "zenith": ("Sharp, focused, and driven", ("male", "sales", "advertising")),
        "helios": (
            "Upbeat, energetic, and endlessly versatile",
            ("male", "assistant", "wellness"),
        ),
        "cosmo": (
            "Bright, curious, and easy to follow",
            ("male", "education", "podcast"),
        ),
        "celeste": (
            "Compassionate, confident, and reassuring",
            ("female", "support", "assistant"),
        ),
        "ursa": ("Friendly, warm, and steadfast", ("female", "assistant", "podcast")),
        "sirius": (
            "Quick-witted, clever, and playful",
            ("male", "commentary", "characters"),
        ),
        "lumen": (
            "Warm, articulate, and engaging",
            ("male", "education", "advertising"),
        ),
        "aurora": ("Serene, steady, and radiant", ("female", "support", "assistant")),
        "liora": ("Calm, grounded, and luminous", ("female", "wellness", "assistant")),
    }
    for voice_id, (description, tags) in expected.items():
        assert voices[voice_id].description == description
        assert voices[voice_id].tags == tags


def test_builtin_voices_can_be_filtered_by_documented_gender() -> None:
    male = list_builtin_voices("male")
    female = list_builtin_voices("female")

    assert male
    assert female
    assert all("male" in voice.tags for voice in male)
    assert all("female" in voice.tags for voice in female)
    assert len(list_builtin_voices("all")) == len(BUILTIN_VOICES)


def test_every_builtin_voice_has_exactly_one_gender() -> None:
    for voice in BUILTIN_VOICES:
        assert len({"male", "female"}.intersection(voice.tags)) == 1, voice.voice_id
    assert {v.voice_id for v in list_builtin_voices("female")} == {
        "ara",
        "aurora",
        "carina",
        "celeste",
        "eve",
        "iris",
        "liora",
        "luna",
        "ursa",
    }


def test_voice_label_shows_localized_gender() -> None:
    voices = {v.voice_id: v for v in BUILTIN_VOICES}
    previous = get_locale()
    try:
        set_locale("en")
        assert voice_label(voices["leo"]) == "leo (Male) — Authoritative and strong"
        set_locale("ja")
        assert voice_label(voices["leo"]).startswith("leo (男性) — ")
        assert voice_label(voices["aurora"]).startswith("aurora (女性) — ")
    finally:
        set_locale(previous)
    # Unknown gender is not guessed.
    assert voice_label(VoiceOption("custom", "Custom", "")) == "custom"


def test_unknown_gender_filter_raises() -> None:
    with pytest.raises(ValueError, match="unknown voice gender"):
        list_builtin_voices("unknown")


def test_normalize_voice_id_lowercases() -> None:
    assert normalize_voice_id("Leo") == "leo"
    assert normalize_voice_id("  REX ") == "rex"


def test_resolve_default_and_explicit() -> None:
    assert resolve_voice_id(None) == "leo"
    assert resolve_voice_id("Orion") == "orion"


def test_validate_builtin_ok() -> None:
    assert validate_voice_id("leo", known_ids={"leo", "eve"}) == "leo"


def test_validate_unknown_raises() -> None:
    with pytest.raises(ValueError):
        validate_voice_id("not-a-voice", known_ids={"leo"})
