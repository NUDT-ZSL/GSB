"""Atomic state and report persistence."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import __version__


class PersistenceError(RuntimeError):
    """Raised for unreadable or incompatible persisted state."""


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_signature(messages_path: str | Path, policies_path: str | Path) -> str:
    digest = hashlib.sha256()
    digest.update(f"prelab-staging:{__version__}\n".encode("ascii"))
    for label, path in (
        ("messages", messages_path),
        ("policies", policies_path),
    ):
        digest.update(f"{label}:{file_sha256(path)}\n".encode("ascii"))
    return digest.hexdigest()


def write_json_atomic(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(
                value,
                stream,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, destination)
        try:
            directory_fd = os.open(destination.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def write_text_atomic(path: str | Path, text: str) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, destination)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise


def state_path(run_dir: str | Path) -> Path:
    return Path(run_dir) / "state.json"


def write_state(run_dir: str | Path, state: dict[str, Any]) -> None:
    write_json_atomic(state_path(run_dir), state)


def load_state(run_dir: str | Path) -> dict[str, Any]:
    path = state_path(run_dir)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PersistenceError(f"cannot read persisted state {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise PersistenceError(f"invalid persisted state {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise PersistenceError(f"unsupported persisted state in {path}")
    return value


def clear_generated_output(run_dir: str | Path) -> None:
    directory = Path(run_dir)
    if not directory.exists():
        return
    if not directory.is_dir():
        raise PersistenceError(f"run path is not a directory: {directory}")
    for name in ("state.json", "manifest.json", "execution.json"):
        try:
            (directory / name).unlink()
        except FileNotFoundError:
            pass
    report_dir = directory / "report"
    if report_dir.exists():
        import shutil

        shutil.rmtree(report_dir)
