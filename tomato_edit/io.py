"""Canonical file IO helpers used across the deterministic kernel."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from ._png import decode_png, encode_png


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_bytes(path: str | os.PathLike[str], data: bytes) -> None:
    p = Path(path)
    ensure_dir(p.parent)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, p)


def read_bytes(path: str | os.PathLike[str]) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def write_png(path: str | os.PathLike[str], array: np.ndarray) -> None:
    write_bytes(path, encode_png(array))


def read_png(path: str | os.PathLike[str]) -> np.ndarray:
    return decode_png(read_bytes(path))


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    return value


def canonical_json_bytes(value: Any) -> bytes:
    text = json.dumps(
        _jsonable(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def round_floats_nested(value: Any, ndigits: int = 8) -> Any:
    if isinstance(value, dict):
        return {k: round_floats_nested(v, ndigits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [round_floats_nested(v, ndigits) for v in value]
    if isinstance(value, (np.floating, float)):
        out = round(float(value), ndigits)
        return 0.0 if out == -0.0 else out
    if isinstance(value, (np.integer,)):
        return int(value)
    return value


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    write_bytes(path, canonical_json_bytes(value))


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_text(path: str | os.PathLike[str], text: str) -> None:
    p = Path(path)
    ensure_dir(p.parent)
    data = text.replace("\r\n", "\n").replace("\r", "\n")
    if not data.endswith("\n"):
        data += "\n"
    write_bytes(p, data.encode("utf-8"))


def read_text(path: str | os.PathLike[str]) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def hash_paths(root: str | os.PathLike[str], rel_paths: Iterable[str]) -> str:
    """Hash relative path names and contents in a stable order."""

    h = hashlib.sha256()
    for rel in sorted(rel_paths):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(bytes.fromhex(sha256_file(Path(root) / rel)))
        h.update(b"\0")
    return h.hexdigest()


def list_relative_files(
    root: str | os.PathLike[str], suffixes: Iterable[str] | None = None
) -> list[str]:
    base = Path(root)
    wanted = None if suffixes is None else {s.lower() for s in suffixes}
    out: list[str] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        if wanted is not None and path.suffix.lower() not in wanted:
            continue
        out.append(path.relative_to(base).as_posix())
    return out


def atomic_dir_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """Replace a directory atomically enough for a single writer."""

    import shutil

    src_p, dst_p = Path(src), Path(dst)
    if dst_p.exists():
        shutil.rmtree(dst_p)
    os.replace(src_p, dst_p)
