"""Deterministic JSON and JSONL output helpers."""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any, Iterable


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            line = json.dumps(
                record,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            handle.write(line + "\n")
            count += 1
    return count


def read_jsonl(path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []
    if not path.exists():
        return records, [{"path": str(path), "reason_code": "file_missing"}]
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError as exc:
                parse_errors.append(
                    {
                        "line_number": line_number,
                        "reason_code": "invalid_json",
                        "reason": f"JSON 解析失败: {exc.msg}",
                        "raw_line": stripped[:200],
                    }
                )
                continue
            if not isinstance(record, dict):
                parse_errors.append(
                    {
                        "line_number": line_number,
                        "reason_code": "record_not_object",
                        "reason": "JSONL 记录必须是对象",
                    }
                )
                continue
            record["_line_number"] = line_number
            records.append(record)
    return records, parse_errors
