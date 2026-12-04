"""Minimal deterministic PCM WAV reader/writer with an embedded JSON chunk.

The constructor writes 16-bit mono PCM WAV files plus a custom ``meta`` RIFF
chunk carrying the recording metadata (speaker label, channel, phoneme grid).
The reader parses RIFF chunks itself so the tool has no dependency on the
standard-library ``wave`` chunk quirks and can surface a locatable error for
unreadable recordings.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np

META_CHUNK_ID = b"meta"


class WavError(RuntimeError):
    """Raised when a WAV file cannot be parsed."""


def _chunk_header(chunk_id: bytes, size: int) -> bytes:
    return chunk_id + struct.pack("<I", size)


def write_wav(path: str | Path, samples: np.ndarray, sample_rate: int,
              metadata: dict[str, Any] | None = None) -> None:
    """Write mono 16-bit PCM WAV; ``samples`` are float in roughly [-1, 1]."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    audio = np.asarray(samples, dtype=np.float64)
    if audio.ndim != 1:
        raise WavError(f"only mono WAV is supported, got shape {audio.shape} for {path}")
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = np.round(clipped * 32767.0).astype("<i2")
    data_bytes = pcm.tobytes()

    meta_bytes = b""
    if metadata is not None:
        meta_json = json.dumps(metadata, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode("utf-8")
        meta_bytes = _chunk_header(META_CHUNK_ID, len(meta_json)) + meta_json
        if len(meta_json) % 2 == 1:  # RIFF chunks are word-aligned
            meta_bytes += b"\x00"

    fmt_chunk = struct.pack("<HHIIHH", 1, 1, int(sample_rate),
                            int(sample_rate) * 2, 2, 16)
    riff_size = 4 + (8 + len(fmt_chunk)) + (8 + len(data_bytes)) + len(meta_bytes)
    header = b"RIFF" + struct.pack("<I", riff_size) + b"WAVE"
    fmt_section = _chunk_header(b"fmt ", len(fmt_chunk)) + fmt_chunk
    data_section = _chunk_header(b"data", len(data_bytes)) + data_bytes
    with open(path, "wb") as handle:
        handle.write(header + fmt_section + data_section + meta_bytes)


def read_wav(path: str | Path) -> tuple[int, np.ndarray, dict[str, Any] | None]:
    """Read a PCM WAV.

    Returns ``(sample_rate, float32 samples in [-1,1], embedded metadata or
    None)``.  Supports 16-bit mono (the batch format) and falls back to 8/24/32
    bit and stereo down-mix for robustness on externally supplied files.
    """
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise WavError(f"cannot read audio file {path}: {exc}") from exc
    if len(raw) < 12 or raw[0:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise WavError(f"{path}: not a RIFF/WAVE file")

    pos = 12
    sample_rate: int | None = None
    channels = 1
    bits_per_sample = 16
    data_bytes: bytes | None = None
    metadata: dict[str, Any] | None = None

    while pos + 8 <= len(raw):
        chunk_id = raw[pos:pos + 4]
        (chunk_size,) = struct.unpack_from("<I", raw, pos + 4)
        body_start = pos + 8
        body_end = body_start + chunk_size
        if body_end > len(raw):
            raise WavError(f"{path}: chunk {chunk_id!r} overruns file")
        body = raw[body_start:body_end]
        if chunk_id == b"fmt ":
            if chunk_size < 16:
                raise WavError(f"{path}: malformed fmt chunk")
            audio_format, channels, sample_rate, _byte_rate, _block_align, bits_per_sample = \
                struct.unpack_from("<HHIIHH", body, 0)
            if audio_format not in (1, 0xFFFE):
                raise WavError(f"{path}: unsupported WAV format tag {audio_format}")
        elif chunk_id == b"data":
            data_bytes = body
        elif chunk_id == META_CHUNK_ID:
            try:
                metadata = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise WavError(f"{path}: embedded meta chunk is not valid JSON: {exc}") from exc
        pos = body_end + (chunk_size & 1)  # skip padding byte

    if sample_rate is None or data_bytes is None:
        raise WavError(f"{path}: missing fmt/data chunk")

    samples = _decode_pcm(data_bytes, bits_per_sample)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return int(sample_rate), samples.astype(np.float32), metadata


def _decode_pcm(data: bytes, bits: int) -> np.ndarray:
    if bits == 16:
        return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    if bits == 8:
        return (np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    if bits == 32:
        return np.frombuffer(data, dtype="<i4").astype(np.float32) / 2147483648.0
    if bits == 24:
        arr = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3)
        ints = arr[:, 0].astype(np.int32) | (arr[:, 1].astype(np.int32) << 8) | \
            (arr[:, 2].astype(np.int32) << 16)
        ints = np.where(ints & 0x800000, ints - 0x1000000, ints)
        return ints.astype(np.float32) / 8388608.0
    raise WavError(f"unsupported PCM bits per sample: {bits}")
