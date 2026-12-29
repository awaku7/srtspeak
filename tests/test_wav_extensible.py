"""WAVE_FORMAT_EXTENSIBLE files must be readable on every supported Python.

ffmpeg writes the extensible header for e.g. 96 kHz or multichannel WAV,
and the stdlib wave module only learned to read it in Python 3.12.
"""

from __future__ import annotations

import struct
from pathlib import Path

from srtspeak.core.util import open_wav_read, read_wav_s16le, wav_duration_ms

_PCM_GUID = bytes.fromhex("0100000000001000800000aa00389b71")
_PCM = b"\x01\x00\xff\x7f" * 480  # 480 stereo frames of s16le


def _extensible_wav(path: Path, *, channels: int = 2, rate: int = 96_000) -> Path:
    block_align = channels * 2
    fmt = (
        struct.pack(
            "<HHIIHHHHI",
            0xFFFE,
            channels,
            rate,
            rate * block_align,
            block_align,
            16,
            22,  # cbSize
            16,  # valid bits per sample
            (1 << channels) - 1,  # channel mask
        )
        + _PCM_GUID
    )
    body = (
        b"WAVE"
        + b"fmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", len(_PCM))
        + _PCM
    )
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def test_extensible_wav_reads_like_a_plain_wav(tmp_path: Path) -> None:
    path = _extensible_wav(tmp_path / "base.wav")
    with open_wav_read(path) as w:
        assert w.getnchannels() == 2
        assert w.getframerate() == 96_000
        assert w.getsampwidth() == 2
        assert w.getnframes() == 480
        assert w.readframes(480) == _PCM
    pcm, rate, channels = read_wav_s16le(path)
    assert (pcm, rate, channels) == (_PCM, 96_000, 2)
    assert wav_duration_ms(path) == 5.0


def test_extensible_wav_partial_reads(tmp_path: Path) -> None:
    path = _extensible_wav(tmp_path / "base.wav", channels=1, rate=48_000)
    with open_wav_read(path) as w:
        assert w.getnframes() == 960
        assert w.readframes(10) == _PCM[:20]
        assert w.readframes(2000) == _PCM[20:]
