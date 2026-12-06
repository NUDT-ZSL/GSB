"""Small deterministic JSON/JSONL helpers and normalization utilities."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


class InputFormatError(ValueError):
    """Raised when an input file cannot be decoded as JSON."""


def ensure_parent(path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def write_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> Path:
    target = ensure_parent(path)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")
    return target


def write_json(path: str | Path, payload: Any, *, indent: int = 2) -> Path:
    target = ensure_parent(path)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=indent) + "\n",
        encoding="utf-8",
    )
    return target


def read_json(path: str | Path) -> Any:
    target = Path(path)
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputFormatError(f"无法解析 JSON 文件 {target}: {exc}") from exc


def read_jsonl_records(path: str | Path) -> tuple[list[tuple[int, dict[str, Any]]], list[dict[str, Any]]]:
    """Read JSONL objects.

    Returns ``(records_with_line_numbers, parse_errors)``.  A malformed line is
    reported as a load error instead of aborting the whole ingestion.
    """

    target = Path(path)
    records: list[tuple[int, dict[str, Any]]] = []
    parse_errors: list[dict[str, Any]] = []
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        raise

    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            parse_errors.append(
                {
                    "stream": target.stem,
                    "source_file": str(target),
                    "source_line": line_number,
                    "batch_id": None,
                    "alert_id": None,
                    "instance_id": None,
                    "field_path": "$",
                    "code": "JSON_PARSE_ERROR",
                    "message": f"第 {line_number} 行不是合法 JSON: {exc.msg}",
                }
            )
            continue
        if not isinstance(value, dict):
            parse_errors.append(
                {
                    "stream": target.stem,
                    "source_file": str(target),
                    "source_line": line_number,
                    "batch_id": value if isinstance(value, str) else None,
                    "alert_id": None,
                    "instance_id": None,
                    "field_path": "$",
                    "code": "RECORD_NOT_OBJECT",
                    "message": "JSONL 每条记录必须是 JSON 对象",
                }
            )
            continue
        records.append((line_number, value))
    return records, parse_errors


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return str(value)
    cleaned = str(value).strip()
    return cleaned or None


def endpoint_key(value: Any) -> str | None:
    cleaned = clean_text(value)
    if cleaned is None:
        return None
    return cleaned.lower()


def parse_logical_time(value: Any) -> float:
    """Parse a deterministic logical clock value or an ISO-8601 timestamp."""

    if isinstance(value, bool):
        raise ValueError("布尔值不能作为逻辑时刻")
    if isinstance(value, (int, float)):
        if isinstance(value, int):
            return value
        return int(value) if float(value).is_integer() else float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("逻辑时刻为空")
        try:
            numeric = float(text)
            return int(numeric) if numeric.is_integer() else numeric
        except ValueError:
            pass
        iso_text = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            parsed = datetime.fromisoformat(iso_text)
        except ValueError as exc:
            raise ValueError(f"无法解析逻辑时刻: {text!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    raise ValueError(f"不支持的逻辑时刻类型: {type(value).__name__}")


_BATCH_SEQ_RE = re.compile(r"(\d+)")


def parse_batch_seq(batch_id: str | None, explicit: Any = None) -> int | None:
    if isinstance(explicit, bool):
        explicit = None
    if isinstance(explicit, (int, float)) and not isinstance(explicit, bool):
        return int(explicit)
    if isinstance(explicit, str) and explicit.strip().isdigit():
        return int(explicit.strip())
    if batch_id:
        match = _BATCH_SEQ_RE.search(batch_id)
        if match:
            return int(match.group(1))
    return None


def safe_path_segment(value: str | None, fallback: str = "unknown") -> str:
    cleaned = clean_text(value) or fallback
    replaced = re.sub(r"[^A-Za-z0-9._-]+", "_", cleaned)
    return replaced.strip("._") or fallback


def utc_stamp(value: datetime | None = None) -> str:
    moment = value or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def parse_cli_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
