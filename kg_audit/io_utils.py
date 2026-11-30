"""JSON/JSONL input helpers with record-level error isolation."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .errors import AuditError, ErrorCollector


def _record_list_from_json(payload: Any, preferred_key: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in (preferred_key, "records", "items", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return [payload]
    return [payload]


def read_records(
    path: str | Path,
    *,
    record_type: str,
    preferred_key: str,
    errors: ErrorCollector,
) -> list[tuple[int, Any]]:
    """Read records while preserving a stable one-based logical index.

    A malformed line in a JSONL file is reported and skipped. A malformed JSON
    file is also reported without aborting the rest of the audit batch.
    """

    source = Path(path)
    records: list[tuple[int, Any]] = []
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        errors.add(
            "E1011",
            f"无法读取输入文件 {source}: {exc}",
            record_type,
            detail={"path": str(source)},
        )
        return records

    suffix = source.suffix.lower()
    if suffix == ".jsonl" or suffix == ".ndjson":
        logical_index = 0
        for line_number, raw_line in enumerate(text.splitlines(), start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            logical_index += 1
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.add(
                    "E1012",
                    f"{source.name} 第 {line_number} 行不是合法 JSON: {exc.msg}",
                    record_type,
                    record_index=logical_index,
                    detail={"path": str(source), "line": line_number},
                )
                continue
            if isinstance(payload, list):
                for item in payload:
                    records.append((logical_index, item))
            else:
                records.append((logical_index, payload))
        return records

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        errors.add(
            "E1012",
            f"{source.name} 不是合法 JSON: {exc.msg}",
            record_type,
            detail={"path": str(source), "line": exc.lineno, "column": exc.colno},
        )
        return records

    for index, item in enumerate(_record_list_from_json(payload, preferred_key), start=1):
        records.append((index, item))
    return records


def load_json_file(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def resolve_path(base: Path, value: str | Path) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    return (base / candidate).resolve()


def ensure_path_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, os.PathLike)):
        return [os.fspath(value)]
    if isinstance(value, Iterable):
        return [os.fspath(item) for item in value]
    return []


def write_json(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
