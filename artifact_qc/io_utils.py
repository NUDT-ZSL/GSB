from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def array_sha256(array: np.ndarray) -> str:
    payload = (
        str(array.shape).encode("utf-8")
        + array.dtype.str.encode("utf-8")
        + np.ascontiguousarray(array).tobytes()
    )
    return sha256_bytes(payload)


def json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_text(value), encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json_text(value), encoding="utf-8")
    os.replace(temporary, path)


def save_array(path: Path, array: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp.npy")
    with temporary.open("wb") as handle:
        np.save(handle, np.ascontiguousarray(array), allow_pickle=False)
    os.replace(temporary, path)


def load_array(path: Path) -> np.ndarray:
    return np.load(path, allow_pickle=False)


def relative_to(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def resolve_path(root: Path, value: str | os.PathLike[str]) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def reset_output_directory(
    path: Path,
    extra_markers: tuple[str, ...] = (),
) -> None:
    """Reset an existing tool output directory without deleting arbitrary folders."""
    if path.exists():
        if path.is_file():
            raise ValueError(f"output path is a file, not a directory: {path}")
        entries = list(path.iterdir())
        if entries:
            markers = (
                "state/snapshot.json",
                "report.json",
                "incremental_report.json",
                "verification_report.json",
                *extra_markers,
            )
            recognized = any((path / marker).exists() for marker in markers)
            if not recognized:
                raise ValueError(
                    f"refusing to delete non-evaluation output directory: {path}; "
                    "choose a dedicated --out/--workdir path"
                )
            shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
