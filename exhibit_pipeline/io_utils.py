"""Filesystem, JSON, and atomic-output helpers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .errors import PipelineError


def read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise PipelineError("E_INPUT_MISSING", f"Required input is missing: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise PipelineError(
            "E_INPUT_MISSING",
            f"Required JSON input cannot be read: {path}",
            {"reason": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise PipelineError("E_INPUT_MISSING", f"JSON root must be an object: {path}")
    return data


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prepare_atomic_directory(output_dir: Path, force: bool) -> Path:
    output_dir = output_dir.resolve()
    if output_dir.exists() and not force:
        raise PipelineError(
            "E_OUTPUT_EXISTS",
            f"Output directory already exists: {output_dir}",
            {"hint": "pass --force to replace it atomically"},
        )
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{output_dir.name}.staging-", dir=str(output_dir.parent))
    )
    return staging


def commit_atomic_directory(staging: Path, output_dir: Path) -> None:
    output_dir = output_dir.resolve()
    backup: Path | None = None
    try:
        if output_dir.exists():
            backup = Path(
                tempfile.mkdtemp(
                    prefix=f".{output_dir.name}.backup-", dir=str(output_dir.parent)
                )
            )
            backup.rmdir()
            os.replace(output_dir, backup)
        os.replace(staging, output_dir)
    except Exception:
        if backup is not None and backup.exists() and not output_dir.exists():
            os.replace(backup, output_dir)
        raise
    finally:
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)


def cleanup_directory(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)

