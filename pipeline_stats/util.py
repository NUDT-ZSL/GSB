from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any


def quote_ident(identifier: str) -> str:
    """Quote an SQLite identifier without accepting dotted identifiers."""
    if not isinstance(identifier, str) or not identifier:
        raise ValueError("identifier must be a non-empty string")
    if "\x00" in identifier:
        raise ValueError("identifier contains a NUL byte")
    return '"' + identifier.replace('"', '""') + '"'


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return {
            "$bytes_hex": value.hex(),
            "$bytes_base64": base64.b64encode(value).decode("ascii"),
        }
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    return value


def dumps_json(value: Any, *, pretty: bool = False) -> str:
    if pretty:
        return json.dumps(
            json_safe(value),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
    return json.dumps(
        json_safe(value),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def as_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer():
        converted = int(value)
        return converted if converted >= 0 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            return int(text)
    return None

