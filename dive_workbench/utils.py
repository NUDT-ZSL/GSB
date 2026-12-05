"""Deterministic file, JSON, image and audio helpers."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import tempfile
import wave
import zlib
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def canonical_json_bytes(value: Any) -> bytes:
    """Return the one canonical serialization used for hashes and project files."""

    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(path, canonical_json_bytes(value))


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_ppm(path: Path, image: np.ndarray) -> None:
    """Write an 8-bit RGB PPM without introducing any encoder non-determinism."""

    array = np.asarray(image, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError(f"PPM image must be HxWx3, got {array.shape}")
    height, width = array.shape[:2]
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    _atomic_write(path, header + array.tobytes(order="C"))


def write_png(path: Path, image: np.ndarray) -> None:
    """Write a deterministic RGB PNG using filter 0 and fixed zlib settings."""

    array = np.asarray(image, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError(f"PNG image must be HxWx3, got {array.shape}")
    height, width = array.shape[:2]

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    header = chunk(
        b"IHDR",
        struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0),
    )
    scanlines = b"".join(
        b"\x00" + array[row].tobytes(order="C") for row in range(height)
    )
    payload = zlib.compress(scanlines, level=9)
    _atomic_write(
        path,
        b"\x89PNG\r\n\x1a\n" + header + chunk(b"IDAT", payload) + chunk(b"IEND", b""),
    )


def read_ppm(path: Path) -> np.ndarray:
    raw = path.read_bytes()
    if not raw.startswith(b"P6"):
        raise ValueError(f"{path} is not a binary PPM")
    offset = 2
    tokens: list[bytes] = []
    while len(tokens) < 3:
        while offset < len(raw) and raw[offset : offset + 1].isspace():
            offset += 1
        start = offset
        while offset < len(raw) and not raw[offset : offset + 1].isspace():
            offset += 1
        tokens.append(raw[start:offset])
    while offset < len(raw) and raw[offset : offset + 1].isspace():
        offset += 1
    width, height, maximum = (int(item) for item in tokens)
    if maximum != 255:
        raise ValueError(f"Unsupported PPM maximum {maximum}")
    expected = width * height * 3
    payload = raw[offset : offset + expected]
    if len(payload) != expected:
        raise ValueError(f"Truncated PPM {path}")
    return np.frombuffer(payload, dtype=np.uint8).reshape(height, width, 3).copy()


def read_ppm_timecode(path: Path, camera_index: int) -> int:
    """Decode the 24-bit frame number and 3-bit camera id embedded in row zero."""

    raw = path.read_bytes()
    if not raw.startswith(b"P6"):
        raise ValueError(f"{path} is not a binary PPM")
    offset = 2
    tokens: list[bytes] = []
    while len(tokens) < 3:
        while offset < len(raw) and raw[offset : offset + 1].isspace():
            offset += 1
        start = offset
        while offset < len(raw) and not raw[offset : offset + 1].isspace():
            offset += 1
        tokens.append(raw[start:offset])
    while offset < len(raw) and raw[offset : offset + 1].isspace():
        offset += 1
    width = int(tokens[0])
    row = np.frombuffer(raw[offset : offset + width * 3], dtype=np.uint8)
    pixels = row.reshape(width, 3)
    bits = [bool(pixels[x, 0] > 127) for x in range(24)]
    frame_number = 0
    for bit in bits:
        frame_number = (frame_number << 1) | int(bit)
    camera_bits = [bool(pixels[x, 0] > 127) for x in range(24, 27)]
    camera_id = 0
    for bit in camera_bits:
        camera_id = (camera_id << 1) | int(bit)
    if camera_id != camera_index:
        raise ValueError(
            f"Embedded camera id {camera_id} in {path} does not match {camera_index}"
        )
    return frame_number


def embed_timecode(image: np.ndarray, frame_number: int, camera_index: int) -> None:
    """Embed a frame number and camera id in the top row, in place."""

    image[0, :, :] = 15
    for bit_index in range(24):
        bit = (frame_number >> (23 - bit_index)) & 1
        image[0, bit_index, :] = 255 if bit else 0
    for bit_index in range(3):
        bit = (camera_index >> (2 - bit_index)) & 1
        image[0, 24 + bit_index, :] = 255 if bit else 0


def write_wav(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    """Write deterministic 16-bit mono PCM."""

    values = np.asarray(samples, dtype=np.float64)
    if values.ndim != 1:
        raise ValueError("Audio must be mono")
    pcm = np.clip(np.rint(values * 32767.0), -32768, 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as raw_handle:
            with wave.open(raw_handle, "wb") as wav_handle:
                wav_handle.setnchannels(1)
                wav_handle.setsampwidth(2)
                wav_handle.setframerate(sample_rate)
                wav_handle.writeframes(pcm.tobytes(order="C"))
            raw_handle.flush()
            os.fsync(raw_handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError(f"Expected mono 16-bit PCM in {path}")
        sample_rate = handle.getframerate()
        frame_count = handle.getnframes()
        payload = handle.readframes(frame_count)
    samples = np.frombuffer(payload, dtype="<i2").astype(np.float64) / 32768.0
    return samples, sample_rate


def write_npy(path: Path, array: np.ndarray) -> None:
    """Write .npy bytes atomically and deterministically."""

    import io

    buffer = io.BytesIO()
    np.save(buffer, array, allow_pickle=False)
    _atomic_write(path, buffer.getvalue())


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(destination, source.read_bytes())


def iter_ppm_frames(directory: Path) -> Iterable[Path]:
    yield from sorted(directory.glob("frame_*.ppm"))


def relative_path(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def resolve_path(root: Path, value: str) -> Path:
    return (root / value).resolve()
