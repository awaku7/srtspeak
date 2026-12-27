"""Silence canvas + PCM placement (no spill into next cue)."""

from __future__ import annotations

import sys
import wave
from array import array
from operator import add
from pathlib import Path

from srtspeak.core.srt_parser import Cue
from srtspeak.core.util import ms_to_samples

# Samples are mixed as arrays: 8-bit as int8, 16-bit as int16, and 24/32-bit as
# int32 (24-bit in the upper three bytes).
_TYPECODES = {1: "b", 2: "h", 3: "i", 4: "i"}
_LIMITS = {1: 1 << 7, 2: 1 << 15, 3: 1 << 31, 4: 1 << 31}
_FLIP_SIGN = bytes(value ^ 0x80 for value in range(256))  # 8-bit WAV is unsigned


def _read_wav_raw(path):
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes()), w.getframerate(), w.getnchannels(), w.getsampwidth()


def _to_array(typecode: str, data: bytes | bytearray) -> array:
    values = array(typecode, bytes(data))
    if sys.byteorder == "big":
        values.byteswap()
    return values


def _to_bytes(values: array) -> bytes:
    if sys.byteorder == "big":
        values = array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def _decode(pcm: bytes | bytearray, sw: int) -> array:
    """Return little-endian PCM as signed samples."""
    if sw == 1:
        pcm = bytes(pcm).translate(_FLIP_SIGN)
    elif sw == 3:
        wide = bytearray(len(pcm) // 3 * 4)
        for byte in range(3):
            wide[byte + 1 :: 4] = pcm[byte::3]
        pcm = wide
    return _to_array(_TYPECODES[sw], pcm)


def _encode(samples: array, sw: int) -> bytes | bytearray:
    pcm = _to_bytes(samples)
    if sw == 1:
        return pcm.translate(_FLIP_SIGN)
    if sw == 3:
        packed = bytearray(len(samples) * 3)
        for byte in range(3):
            packed[byte::3] = pcm[byte + 1 :: 4]
        return packed
    return pcm


def _scale_s16(pcm_s16: bytes, sw: int) -> array:
    """Return 16-bit samples at the full range of sample width *sw*."""
    if sw == 2:
        return _to_array("h", pcm_s16)
    if sw == 1:
        return _to_array("b", pcm_s16[1::2])
    wide = bytearray(len(pcm_s16) * 2)
    wide[2::4] = pcm_s16[0::2]
    wide[3::4] = pcm_s16[1::2]
    return _to_array("i", wide)


def _mix_samples(base: array, overlay: array, limit: int) -> array:
    """Add two equally long blocks, clipping only when it can be needed."""
    if (
        min(base) + min(overlay) >= -limit
        and max(base) + max(overlay) < limit
    ):
        return array(base.typecode, map(add, base, overlay))
    top = limit - 1
    return array(
        base.typecode,
        [max(-limit, min(top, a + b)) for a, b in zip(base, overlay)],
    )


def _mix_generic(canvas, overlay_s16, offset, sw, ch):
    """Add mono s16le overlay to every channel of an interleaved PCM canvas.

    *offset* is in frames; *sw* / *ch* are the canvas sample width and channels.
    """
    if sw not in _TYPECODES:
        raise ValueError(f"unsupported sample width: {sw}")
    frame_bytes = sw * ch
    frames = min(len(overlay_s16) // 2, len(canvas) // frame_bytes - offset)
    if frames <= 0:
        return
    start = offset * frame_bytes
    end = start + frames * frame_bytes
    if sw == 2 and ch == 1 and not canvas[start:end].strip(b"\0"):
        canvas[start:end] = overlay_s16[: frames * 2]  # nothing to mix with
        return
    overlay = _scale_s16(bytes(overlay_s16[: frames * 2]), sw)
    region = _decode(canvas[start:end], sw)
    for channel in range(ch):
        region[channel::ch] = _mix_samples(
            region[channel::ch], overlay, _LIMITS[sw]
        )
    canvas[start:end] = _encode(region, sw)


def place_cues(*, cues, fitted_paths, sample_rate=48000, tail_pad_ms=0, base_wav=None):
    """Build PCM canvas and place each fitted cue.

    Returns (pcm_bytes, channels, sampwidth).
    When base_wav is provided, its native properties are preserved.
    """
    if not cues:
        raise ValueError("no cues to place")

    if base_wav:
        base_pcm, sr, ch, sw = _read_wav_raw(base_wav)
        canvas = bytearray(base_pcm)
    else:
        sr = sample_rate
        ch = 1
        sw = 2
        last_end = max(c.end_ms for c in cues)
        total_ms = last_end + max(0, tail_pad_ms)
        total_samples = ms_to_samples(total_ms, sr)
        canvas = bytearray(total_samples * sw)

    for cue in cues:
        path = fitted_paths.get(cue.index)
        if path is None:
            continue
        with wave.open(str(path), "rb") as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise ValueError(f"fitted wav must be mono s16le: {path}")
            if w.getframerate() != sr:
                raise ValueError(f"fitted wav sample_rate {w.getframerate()} != {sr}: {path}")
            pcm = w.readframes(w.getnframes())

        start_sample = ms_to_samples(cue.start_ms, sr)
        end_sample = ms_to_samples(cue.end_ms, sr)
        window_frames = max(0, end_sample - start_sample)
        _mix_generic(canvas, pcm[: window_frames * 2], start_sample, sw, ch)

    return bytes(canvas), ch, sw


def write_timeline_wav(*, out_path, cues, fitted_paths, sample_rate=48000, tail_pad_ms=0, base_wav=None):
    """Build timeline PCM and write WAV in base native properties."""
    pcm, ch, sw = place_cues(
        cues=cues, fitted_paths=fitted_paths,
        sample_rate=sample_rate, tail_pad_ms=tail_pad_ms, base_wav=base_wav,
    )
    if base_wav:
        with wave.open(str(base_wav), "rb") as w:
            sr = w.getframerate()
    else:
        sr = sample_rate
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(sw)
        w.setframerate(sr)
        w.writeframes(pcm)
    return out
