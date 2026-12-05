from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import BusinessError


DEFAULT_SEED = 20261206
DEFAULT_SAMPLE_DIR = Path("samples")
DEFAULT_DB_PATH = Path("data/overlap_history.sqlite3")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def read_json(path: str | Path, label: str = "input") -> Any:
    resolved = Path(path)
    if not resolved.exists():
        raise BusinessError(
            "E_INPUT_NOT_FOUND",
            f"{label} file not found: {resolved}",
            details={"path": str(resolved)},
        )
    try:
        with resolved.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_INPUT_JSON",
            f"{label} is not valid JSON: {resolved}: {exc}",
            details={"path": str(resolved), "line": exc.lineno, "column": exc.colno},
        ) from exc


def write_json(path: str | Path, value: Any) -> str:
    resolved = Path(path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    resolved.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha256(path: str | Path) -> str:
    resolved = Path(path)
    hasher = hashlib.sha256()
    with resolved.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def rounded(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def as_float(value: Any, field_name: str, *, step: int | None = None) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"{field_name} must be numeric",
            affected_steps=[step] if step is not None else [],
            details={"field": field_name, "value": value},
        ) from exc
    if result != result or result in (float("inf"), float("-inf")):
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"{field_name} must be finite",
            affected_steps=[step] if step is not None else [],
            details={"field": field_name, "value": value},
        )
    return result


def as_int(value: Any, field_name: str, *, step: int | None = None) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"{field_name} must be an integer",
            affected_steps=[step] if step is not None else [],
            details={"field": field_name, "value": value},
        ) from exc
    if isinstance(value, float) and value != result:
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"{field_name} must be an integer",
            affected_steps=[step] if step is not None else [],
            details={"field": field_name, "value": value},
        )
    return result


def default_events_path(seed: int = DEFAULT_SEED) -> Path:
    return DEFAULT_SAMPLE_DIR / f"events_seed_{seed}.json"


def default_replay_path(seed: int = DEFAULT_SEED) -> Path:
    return DEFAULT_SAMPLE_DIR / f"replay_seed_{seed}.json"


def default_schemes_dir() -> Path:
    return DEFAULT_SAMPLE_DIR / "buckets"

