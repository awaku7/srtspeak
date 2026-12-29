"""Sample subtitles that come with srtspeak: a talk between two speakers."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from srtspeak.core.speech_profiles import CueSpeechProfile, save_srt_with_profiles
from srtspeak.core.srt_parser import parse_srt

SAMPLE_LANGUAGES = ("ja", "en")
SAMPLES_DIR_NAME = "samples"

# Odd cues are the raccoon dog Ponsuke. The other speaker has the voice of the build.
_PONSUKE_VOICE = "eve"
_WHISPERED = 11
_LAUGHING = 10


def copy_sample(language: str, folder: Path) -> Path:
    """Write a sample and its voices into *folder* and return the path of the SRT.

    An SRT that is already there is kept, because it may have been edited.
    """
    path = folder / f"sample_{language}.srt"
    if path.exists():
        return path
    # The voices are linked to the bytes of the SRT, so they are saved here instead of
    # being packaged: Git may change the line ends.
    text = files("srtspeak").joinpath("samples", path.name).read_text(encoding="utf-8")
    profiles = {}
    for cue in parse_srt(text):
        profiles[cue.index] = CueSpeechProfile(
            voice_id=_PONSUKE_VOICE if cue.index % 2 else None,
            style="whisper" if cue.index == _WHISPERED else None,
            tts_text=f"{cue.text} [laugh]" if cue.index == _LAUGHING else None,
        )
    save_srt_with_profiles(path, text, profiles)
    return path
