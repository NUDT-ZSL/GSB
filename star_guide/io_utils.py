from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .errors import EXIT_IO, GuideError


def load_json(path: str | Path) -> Any:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise GuideError(
            "E_IO",
            f"missing input file: {source}",
            exit_code=EXIT_IO,
            details={"path": str(source)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise GuideError(
            "E_INVALID_INPUT",
            f"invalid JSON in {source}: {exc.msg}",
            exit_code=14,
            details={"path": str(source), "line": exc.lineno, "column": exc.colno},
        ) from exc
    except OSError as exc:
        raise GuideError(
            "E_IO",
            f"cannot read {source}: {exc}",
            exit_code=EXIT_IO,
            details={"path": str(source)},
        ) from exc


def ensure_parent(path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def write_json(path: str | Path, value: Any) -> Path:
    target = ensure_parent(path)
    try:
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
    except OSError as exc:
        raise GuideError(
            "E_IO",
            f"cannot write {target}: {exc}",
            exit_code=EXIT_IO,
            details={"path": str(target)},
        ) from exc
    return target


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> Path:
    target = ensure_parent(path)
    try:
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=False))
                handle.write("\n")
    except OSError as exc:
        raise GuideError(
            "E_IO",
            f"cannot write {target}: {exc}",
            exit_code=EXIT_IO,
            details={"path": str(target)},
        ) from exc
    return target


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()
