"""Deterministic local JSON/JSONL helpers."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

from .errors import E_IO, fail


def read_text(path: str | os.PathLike[str]) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise fail(E_IO, f"cannot read {path}: {exc}") from exc


def read_jsonl(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    text = read_text(path)
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise fail(
                "E_JSON_PARSE",
                f"invalid JSON: {exc.msg}",
                line=line_number,
            ) from exc
        if not isinstance(value, dict):
            raise fail(
                "E_JSON_PARSE",
                "each JSONL line must contain an object",
                line=line_number,
            )
        rows.append(value)
    return rows


def read_json(path: str | os.PathLike[str]) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise fail(E_IO, f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise fail("E_JSON_PARSE", f"invalid JSON: {exc.msg}") from exc


def compact_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def write_jsonl(path: str | os.PathLike[str], rows: Iterable[dict[str, Any]]) -> None:
    content = "".join(f"{compact_json(row)}\n" for row in rows)
    _atomic_write(path, content)


def write_json(path: str | os.PathLike[str], value: Any, *, pretty: bool = True) -> None:
    if pretty:
        content = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        content += "\n"
    else:
        content = compact_json(value) + "\n"
    _atomic_write(path, content)


def _atomic_write(path: str | os.PathLike[str], content: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temporary, target)
    except OSError as exc:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise fail(E_IO, f"cannot write {path}: {exc}") from exc
