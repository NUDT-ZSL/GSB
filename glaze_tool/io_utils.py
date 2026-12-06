"""Small local-file helpers. No network access is used anywhere in this package."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def load_json(path: str | Path) -> Any:
    p = Path(path)
    try:
        with p.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        from .errors import BusinessError, E_INPUT_FILE

        raise BusinessError(
            E_INPUT_FILE, f"Input file does not exist: {p}", {"path": str(p)}
        ) from exc
    except (OSError, json.JSONDecodeError) as exc:
        from .errors import BusinessError, E_INPUT_FILE

        raise BusinessError(
            E_INPUT_FILE,
            f"Unable to read JSON input: {p}",
            {"path": str(p), "why": str(exc)},
        ) from exc


def write_json(path: str | Path, payload: Any) -> Path:
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        temporary = p.with_name(p.name + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
        os.replace(temporary, p)
        return p
    except OSError as exc:
        from .errors import BusinessError, E_OUTPUT_FILE

        raise BusinessError(
            E_OUTPUT_FILE,
            f"Unable to write output: {p}",
            {"path": str(p), "why": str(exc)},
        ) from exc


def write_jsonl(path: str | Path, records: list[dict[str, Any]]) -> Path:
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        temporary = p.with_name(p.name + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                handle.write("\n")
        os.replace(temporary, p)
        return p
    except OSError as exc:
        from .errors import BusinessError, E_OUTPUT_FILE

        raise BusinessError(
            E_OUTPUT_FILE,
            f"Unable to write output: {p}",
            {"path": str(p), "why": str(exc)},
        ) from exc


def path_from_manifest(base: Path, value: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute():
        return candidate
    if candidate.exists():
        return candidate
    return base / candidate

