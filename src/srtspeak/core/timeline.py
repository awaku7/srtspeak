"""Silence canvas + PCM placement (no spill into next cue)."""

from __future__ import annotations

import wave
from pathlib import Path

from srtspeak.core.srt_parser import Cue
from srtspeak.core.util import ms_to_samples


def _read_wav_raw(path):
    with wave.open(str(path), "rb") as w:
        return w.readframes(w.getnframes()), w.getframerate(), w.getnchannels(), w.getsampwidth()


def _scale_s16(val, sw):
    """Scale a signed 16-bit sample to the full range of sample width *sw*."""
    if sw == 1:
        return val >> 8
    if sw in (2, 3, 4):
        return val << (8 * (sw - 2))
    raise ValueError(f"unsupported sample width: {sw}")


def _mix_generic(canvas, overlay_s16, offset, sw, ch):
    """Add mono s16le overlay to every channel of an interleaved PCM canvas.

    *offset* is in frames; *sw* / *ch* are the canvas sample width and channels.
    """
    if not overlay_s16:
        return
    n_over = len(overlay_s16) // 2
    frame_bytes = sw * ch
    total_frames = len(canvas) // frame_bytes
    lim = 1 << (sw * 8 - 1)
    for i in range(n_over):
        frame_idx = offset + i
        if frame_idx >= total_frames:
            break
        m = _scale_s16(
            int.from_bytes(overlay_s16[i * 2: i * 2 + 2], "little", signed=True), sw
        )
        base_off = frame_idx * frame_bytes
        for ch_idx in range(ch):
            ch_off = base_off + ch_idx * sw
            raw = int.from_bytes(canvas[ch_off: ch_off + sw], "little", signed=sw > 1)
            if sw == 1:
                raw -= 128  # 8-bit WAV is unsigned
            mixed = max(-lim, min(lim - 1, raw + m))
            if sw == 1:
                mixed += 128
            canvas[ch_off: ch_off + sw] = mixed.to_bytes(sw, "little", signed=sw > 1)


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
        if base_wav:
            start_sample = ms_to_samples(cue.start_ms, sr)
            if start_sample >= len(canvas) // (sw * ch):
                continue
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
        chunk = pcm[: window_frames * 2]

        if base_wav or sw != 2 or ch != 1:
            _mix_generic(canvas, chunk, start_sample, sw, ch)
        else:
            offset = start_sample * 2
            if offset >= len(canvas):
                continue
            end_off = min(offset + len(chunk), len(canvas))
            for j in range(offset, end_off, 2):
                b = int.from_bytes(canvas[j: j + 2], "little", signed=True)
                o = int.from_bytes(chunk[j - offset: j - offset + 2], "little", signed=True)
                m = max(-32768, min(32767, b + o))
                canvas[j: j + 2] = m.to_bytes(2, "little", signed=True)

    return bytes(canvas), ch, sw


def write_timeline_wav(*, out_path, cues, fitted_paths, sample_rate=48000, tail_pad_ms=0, base_wav=None):
    """Build timeline PCM and write WAV in base native properties."""
    pcm, ch, sw = place_cues(
        cues=cues, fitted_paths=fitted_paths,
        sample_rate=sample_rate, tail_pad_ms=tail_pad_ms, base_wav=base_wav,
    )
    if base_wav:
        _, sr, _, sw = _read_wav_raw(base_wav)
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
