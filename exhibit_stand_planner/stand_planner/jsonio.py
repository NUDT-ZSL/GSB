"""Small JSON helpers used by the command line and verification tools."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import InputFileError, SchemaValidationError


def load_json(path: str | Path) -> Any:
    """Load a UTF-8 JSON document from ``path``."""
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InputFileError(f"无法读取输入文件 {file_path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(
            [
                {
                    "code": "E_SCHEMA",
                    "component_id": None,
                    "interface_id": None,
                    "field_path": f"$:{exc.lineno}:{exc.colno}",
                    "message": f"JSON 解析失败: {exc.msg}",
                }
            ]
        ) from exc


def dump_json(path: str | Path, value: Any) -> None:
    """Write deterministic, human-readable JSON."""
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False, allow_nan=False)
        + "\n",
        encoding="utf-8",
    )
