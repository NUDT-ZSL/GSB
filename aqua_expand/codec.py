from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from .errors import InputError

try:
    import numpy as _np
except ImportError:  # pragma: no cover - NumPy is optional at runtime
    _np = None


def stable_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def xor_bytes(blocks: Iterable[bytes], length: int | None = None) -> bytes:
    items = list(blocks)
    if length is None:
        length = max((len(item) for item in items), default=0)
    if _np is not None and items:
        result = _np.zeros(length, dtype=_np.uint8)
        for item in items:
            view = _np.frombuffer(item[:length], dtype=_np.uint8)
            result[: len(view)] ^= view
        return result.tobytes()
    result = bytearray(length)
    for item in items:
        if len(item) > length:
            item = item[:length]
        for index, value in enumerate(item):
            result[index] ^= value
    return bytes(result)


def xor_data_with_parity(
    data_blocks: Iterable[bytes], parity: bytes, length: int | None = None
) -> bytes:
    return xor_bytes([*data_blocks, parity], length)


def _as_bytes(value: Any, encoding: str) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, list):
        try:
            return bytes(int(item) & 0xFF for item in value)
        except (TypeError, ValueError) as exc:
            raise InputError("byte array content contains a non-integer") from exc
    if isinstance(value, str):
        if encoding == "hex":
            compact = "".join(value.split())
            try:
                return bytes.fromhex(compact)
            except ValueError as exc:
                raise InputError("content is not valid hexadecimal") from exc
        if encoding == "base64":
            try:
                return base64.b64decode(value, validate=True)
            except ValueError as exc:
                raise InputError("content is not valid base64") from exc
        return value.encode("utf-8")
    raise InputError(f"unsupported content type: {type(value).__name__}")


def decode_content(
    value: Any,
    *,
    encoding: str | None = None,
    base_dir: Path | None = None,
) -> bytes:
    if value is None:
        raise InputError("content is missing")
    if isinstance(value, dict):
        if "file" in value or "path" in value:
            return read_content_file(value.get("file", value.get("path")), base_dir)
        if "hex" in value:
            return _as_bytes(value["hex"], "hex")
        if "base64" in value or "b64" in value:
            return _as_bytes(value.get("base64", value.get("b64")), "base64")
        if "bytes" in value:
            return _as_bytes(value["bytes"], "raw")
        if "utf8" in value or "text" in value:
            return _as_bytes(value.get("utf8", value.get("text")), "raw")
        raise InputError("content object does not contain a supported payload")
    return _as_bytes(value, encoding or "raw")


def read_content_file(path_value: Any, base_dir: Path | None) -> bytes:
    if not isinstance(path_value, (str, Path)):
        raise InputError("content file path must be a string")
    path = Path(path_value)
    if not path.is_absolute():
        path = (base_dir or Path.cwd()) / path
    try:
        return path.read_bytes()
    except OSError as exc:
        raise InputError(f"cannot read content file {path}: {exc}") from exc


def pad_to(data: bytes, length: int) -> bytes:
    if len(data) >= length:
        return data[:length]
    return data + b"\x00" * (length - len(data))


def first_present(mapping: dict[str, Any], names: Iterable[str], default: Any = None) -> Any:
    for name in names:
        if name in mapping and mapping[name] is not None:
            return mapping[name]
    return default


def as_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise InputError(f"{name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{name} must be an integer, got {value!r}") from exc


def normalize_identifier(value: Any, fallback: int) -> int | str:
    if value is None:
        return fallback
    if isinstance(value, bool):
        raise InputError("stripe identifier cannot be boolean")
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    return text


def identifier_sort_key(value: int | str) -> tuple[int, Any]:
    if isinstance(value, int):
        return (0, value)
    return (1, value)

