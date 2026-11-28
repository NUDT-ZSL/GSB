"""Shared deterministic JSON, numeric, and tensor helpers."""

from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any

from .errors import BusinessError, validation_error


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def require_positive_int(
    value: Any,
    *,
    code: str,
    message: str,
    shard_id: str | None = None,
    device_id: str | None = None,
    path: str | None = None,
) -> int:
    if not is_int(value) or value <= 0:
        raise validation_error(
            code,
            message,
            shard_id=shard_id,
            device_id=device_id,
            path=path,
            details={"value": value},
        )
    return value


def require_positive_number(
    value: Any,
    *,
    code: str,
    message: str,
    shard_id: str | None = None,
    device_id: str | None = None,
    path: str | None = None,
) -> float:
    if not is_number(value) or float(value) <= 0:
        raise validation_error(
            code,
            message,
            shard_id=shard_id,
            device_id=device_id,
            path=path,
            details={"value": value},
        )
    return float(value)


def require_nonempty_str(
    value: Any,
    *,
    code: str,
    message: str,
    shard_id: str | None = None,
    device_id: str | None = None,
    path: str | None = None,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise validation_error(
            code,
            message,
            shard_id=shard_id,
            device_id=device_id,
            path=path,
            details={"value": value},
        )
    return value.strip()


def tensor_bytes(shape: tuple[int, ...], dtype_bytes: int) -> int:
    total = dtype_bytes
    for dim in shape:
        total *= dim
    return total


def edge_id(source_shard: str, target_shard: str) -> str:
    return f"{source_shard}->{target_shard}"


def rounded(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def ratio(numerator: float, denominator: float | None) -> float | None:
    if denominator is None or denominator == 0:
        return None
    return rounded(numerator / denominator)


def read_json(path: str | os.PathLike[str], label: str) -> Any:
    file_path = Path(path)
    if str(path) == "-":
        try:
            import sys

            return json.load(sys.stdin)
        except json.JSONDecodeError as exc:
            raise BusinessError(
                code="INPUT_JSON_INVALID",
                message=f"{label} stdin is not valid JSON: {exc.msg}",
                path="<stdin>",
                details={"line": exc.lineno, "column": exc.colno},
            ) from exc
    if not file_path.is_file():
        raise BusinessError(
            code="INPUT_FILE_NOT_FOUND",
            message=f"{label} file does not exist: {file_path}",
            path=str(file_path),
        )
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise BusinessError(
            code="INPUT_JSON_INVALID",
            message=f"{label} file is not valid JSON: {exc.msg}",
            path=str(file_path),
            details={"line": exc.lineno, "column": exc.colno},
        ) from exc
    except OSError as exc:
        raise BusinessError(
            code="INPUT_FILE_READ_FAILED",
            message=f"cannot read {label} file: {exc}",
            path=str(file_path),
        ) from exc


def write_json(path: str | os.PathLike[str], payload: Any, *, compact: bool = False) -> None:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(
            payload,
            ensure_ascii=False,
            indent=None if compact else 2,
            sort_keys=True,
            separators=(",", ":") if compact else None,
        )
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            delete=False,
        ) as handle:
            handle.write(text)
            handle.write("\n")
            temporary = Path(handle.name)
        temporary.replace(target)
    except OSError as exc:
        raise BusinessError(
            code="OUTPUT_WRITE_FAILED",
            message=f"cannot write output file: {exc}",
            path=str(target),
        ) from exc


def dumps_json(payload: Any, *, compact: bool = False) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=None if compact else 2,
        sort_keys=True,
        separators=(",", ":") if compact else None,
    )


def find_project_root(start: str | os.PathLike[str] | None = None) -> Path:
    here = Path(start or __file__).resolve()
    if here.is_file():
        here = here.parent
    for candidate in (here, *here.parents):
        if (candidate / "govcloud_kernel").is_dir() and (candidate / "README.md").is_file():
            return candidate
    return Path.cwd()
