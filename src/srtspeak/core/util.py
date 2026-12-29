"""Small audio/path helpers (stdlib)."""

from __future__ import annotations

import wave
from pathlib import Path


def ms_to_samples(ms: int | float, sample_rate: int) -> int:
    return int(round(float(ms) * sample_rate / 1000.0))


def samples_to_ms(samples: int, sample_rate: int) -> float:
    return samples * 1000.0 / sample_rate


def wav_duration_ms(path: Path | str, *, sample_rate: int | None = None) -> float:
    with open_wav_read(path) as w:
        n = w.getnframes()
        rate = w.getframerate()
        if sample_rate is not None and rate != sample_rate:
            # still report actual duration
            pass
        return samples_to_ms(n, rate)


class _ExtensibleWaveReader:
    """Read a WAVE_FORMAT_EXTENSIBLE PCM file.

    The stdlib wave module only learned the extensible format in Python
    3.12, while ffmpeg writes it for e.g. 96 kHz or multichannel output.
    Only the getters and readframes the callers use are implemented.
    """

    def __init__(self, path: Path | str) -> None:
        self._file = open(path, "rb")
        try:
            header = self._file.read(12)
            if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
                raise wave.Error("not a WAVE file")
            fmt: bytes | None = None
            data_offset: int | None = None
            data_size = 0
            while fmt is None or data_offset is None:
                chunk = self._file.read(8)
                if len(chunk) < 8:
                    break
                chunk_size = int.from_bytes(chunk[4:], "little")
                start = self._file.tell()
                if chunk[:4] == b"fmt ":
                    fmt = self._file.read(chunk_size)
                elif chunk[:4] == b"data":
                    data_offset, data_size = start, chunk_size
                self._file.seek(start + chunk_size + (chunk_size % 2))
            if fmt is None or data_offset is None or len(fmt) < 40:
                raise wave.Error("not an extensible WAVE file")
            format_tag = int.from_bytes(fmt[0:2], "little")
            if format_tag == 0xFFFE:  # the real tag is in the SubFormat GUID
                format_tag = int.from_bytes(fmt[24:26], "little")
            if format_tag != 1:
                raise wave.Error(f"unsupported WAVE format: {format_tag}")
            self._channels = int.from_bytes(fmt[2:4], "little")
            self._framerate = int.from_bytes(fmt[4:8], "little")
            self._block_align = int.from_bytes(fmt[12:14], "little")
            self._sampwidth = int.from_bytes(fmt[14:16], "little") // 8
            if self._block_align <= 0:
                raise wave.Error("invalid extensible WAVE header")
            self._data_offset = data_offset
            self._nframes = data_size // self._block_align
            self._pos = 0
            self._file.seek(data_offset)
        except Exception:
            self._file.close()
            raise

    def getnchannels(self) -> int:
        return self._channels

    def getframerate(self) -> int:
        return self._framerate

    def getsampwidth(self) -> int:
        return self._sampwidth

    def getnframes(self) -> int:
        return self._nframes

    def readframes(self, nframes: int) -> bytes:
        count = max(0, min(nframes, self._nframes - self._pos))
        self._file.seek(self._data_offset + self._pos * self._block_align)
        data = self._file.read(count * self._block_align)
        self._pos += len(data) // self._block_align
        return data

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> "_ExtensibleWaveReader":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def open_wav_read(path: Path | str) -> wave.Wave_read | _ExtensibleWaveReader:
    """Open a WAV file for reading, including WAVE_FORMAT_EXTENSIBLE files."""
    try:
        return wave.open(str(path), "rb")
    except wave.Error:
        return _ExtensibleWaveReader(path)


def has_wav_audio(data: bytes, size: int | None = None) -> bool:
    """Return True when WAV bytes hold at least one byte of audio.

    *data* may be only the start of a file of *size* bytes. The length fields are
    not trusted because streamed WAV files leave them empty.
    """
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return False
    position = data.find(b"data", 12)
    return position >= 0 and (len(data) if size is None else size) > position + 8


def is_audio_file(path: Path | str) -> bool:
    """Return True for a WAV file with audio; used to skip broken cache files."""
    path = Path(path)
    try:
        with path.open("rb") as f:
            return has_wav_audio(f.read(65_536), path.stat().st_size)
    except OSError:
        return False


def read_wav_pcm_mono_s16le(path: Path | str) -> tuple[bytes, int]:
    """Read mono s16le WAV; raises on stereo or non-16bit."""
    with open_wav_read(path) as w:
        if w.getnchannels() != 1:
            raise ValueError(f"expected mono wav: {path}")
        if w.getsampwidth() != 2:
            raise ValueError(f"expected 16-bit wav: {path}")
        rate = w.getframerate()
        return w.readframes(w.getnframes()), rate


def read_wav_as_mono_s16le(path: Path | str) -> tuple[bytes, int, int]:
    """Read any WAV (mono/stereo) and return mono s16le PCM + sample_rate + original channels.

    Stereo is downmixed (left+right)/2. Non-16bit raises ValueError.
    """
    with open_wav_read(path) as w:
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        rate = w.getframerate()
        if sampwidth != 2:
            raise ValueError(f"expected 16-bit wav: {path}, got {sampwidth*8}bit")
        frames = w.readframes(w.getnframes())

    if channels == 1:
        return frames, rate, channels
    if channels == 2:
        # interleaved L,R,L,R,... → mono (L+R)/2
        import struct

        count = len(frames) // 4  # 2 samples * 2 bytes each
        mono = bytearray(count * 2)
        for i in range(count):
            off = i * 4
            l = int.from_bytes(frames[off : off + 2], "little", signed=True)
            r = int.from_bytes(frames[off + 2 : off + 4], "little", signed=True)
            m = (l + r) // 2
            mono[i * 2 : i * 2 + 2] = m.to_bytes(2, "little", signed=True)
        return bytes(mono), rate, channels
    raise ValueError(f"unsupported channel count: {channels}")


def read_wav_s16le(path: Path | str) -> tuple[bytes, int, int]:
    """Read WAV (any channels), return raw PCM + sample_rate + channels.

    Only 16-bit is supported. Channel count is preserved as-is.
    """
    with open_wav_read(path) as w:
        channels = w.getnchannels()
        sampwidth = w.getsampwidth()
        rate = w.getframerate()
        if sampwidth != 2:
            raise ValueError(f"expected 16-bit wav: {path}, got {sampwidth*8}bit")
        return w.readframes(w.getnframes()), rate, channels


def write_wav_pcm_s16le(
    path: Path | str,
    pcm: bytes,
    *,
    sample_rate: int,
    channels: int = 1,
) -> None:
    """Write mono/stereo s16le WAV."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)


# backward compat alias for existing callers
def write_wav_pcm_mono_s16le(
    path: Path | str, pcm: bytes, *, sample_rate: int
) -> None:
    write_wav_pcm_s16le(path, pcm, sample_rate=sample_rate, channels=1)


def ensure_dir(path: Path | str) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p



# Default layout: everything under out/
#   out/                 build output root
#   out/work/            caches, logs, ja_yomi
#   out/srt_gen/         translate output root
DEFAULT_OUT_ROOT = Path("out")
DEFAULT_WORK_DIR = DEFAULT_OUT_ROOT / "work"
DEFAULT_SRT_GEN_DIR = DEFAULT_OUT_ROOT / "srt_gen"


def resolve_out_dir(out: str | Path | None, lang: str) -> Path:
    """Resolve final per-language output directory.

    ``--out`` / GUI out field is treated as a *root*. The internal lang key is
    always appended (``out`` -> ``out/ja``). If the path already ends with the
    same lang segment, it is not doubled (``out/ja`` + ``ja`` -> ``out/ja``).
    """
    root = Path(out) if out is not None and str(out).strip() else DEFAULT_OUT_ROOT
    lang_key = (lang or "").strip()
    if not lang_key:
        raise ValueError("lang is required for out_dir resolution")
    if root.name == lang_key:
        return root
    return root / lang_key
