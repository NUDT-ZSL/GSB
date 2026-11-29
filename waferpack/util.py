"""Small deterministic I/O and hashing helpers."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np


def ensure_dir(path: str | Path) -> Path:
    out = Path(path)
    out.mkdir(parents=True, exist_ok=True)
    return out


def write_json(path: str | Path, obj: Any) -> None:
    out = Path(path)
    ensure_dir(out.parent)
    out.write_text(
        json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def array_sha256(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(contiguous.dtype).encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes())
    return digest.hexdigest()


def shot_for_frame(frame_index: int) -> int:
    for shot in (
        {"shot_id": 0, "start_frame": 0, "end_frame": 9},
        {"shot_id": 1, "start_frame": 10, "end_frame": 19},
        {"shot_id": 2, "start_frame": 20, "end_frame": 29},
    ):
        if shot["start_frame"] <= frame_index <= shot["end_frame"]:
            return int(shot["shot_id"])
    raise ValueError(f"frame {frame_index} is outside all shots")


def timestamp_ms(frame_index: int, fps: int) -> int:
    if frame_index < 0:
        raise ValueError("frame index must be non-negative")
    return int(round(frame_index * 1000.0 / fps))


def json_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
