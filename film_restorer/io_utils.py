"""Deterministic JSON, NumPy and PCM I/O helpers."""

from __future__ import annotations

import hashlib
import json
import os
import wave
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def ensure_dir(path: Path | str) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _json_bytes(payload: Any) -> bytes:
    text = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def write_json(path: Path | str, payload: Any) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    path.write_bytes(_json_bytes(payload))


def read_json(path: Path | str) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_npy(path: Path | str, array: np.ndarray) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("wb") as handle:
        np.save(handle, array, allow_pickle=False)


def write_wav(path: Path | str, pcm: np.ndarray, sample_rate: int) -> None:
    """Write mono signed 16-bit PCM without metadata or timestamps."""

    path = Path(path)
    ensure_dir(path.parent)
    pcm16 = np.asarray(pcm, dtype="<i2").reshape(-1)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.setnframes(int(pcm16.size))
        handle.setcomptype("NONE", "not compressed")
        handle.writeframes(pcm16.tobytes(order="C"))


def read_wav(path: Path | str) -> tuple[np.ndarray, int]:
    path = Path(path)
    with wave.open(str(path), "rb") as handle:
        if handle.getnchannels() != 1 or handle.getsampwidth() != 2:
            raise ValueError("expected mono 16-bit PCM")
        sample_rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    pcm = np.frombuffer(frames, dtype="<i2").copy()
    return pcm, sample_rate


def sha256_file(path: Path | str) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_hashes(root: Path | str, files: Iterable[Path | str]) -> dict[str, str]:
    root = Path(root)
    result: dict[str, str] = {}
    for item in sorted(files, key=lambda p: str(p)):
        path = Path(item)
        result[path.relative_to(root).as_posix()] = sha256_file(path)
    return result


def all_file_hashes(root: Path | str) -> dict[str, str]:
    root = Path(root)
    return file_hashes(root, (p for p in root.rglob("*") if p.is_file()))


def relpath(path: Path | str, root: Path | str) -> str:
    return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()


def atomic_write_bytes(path: Path | str, data: bytes) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)

