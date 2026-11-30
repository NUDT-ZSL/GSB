from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable


def pointer_escape(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def pointer_join(base: str, *parts: str | int) -> str:
    pointer = base or ""
    for part in parts:
        text = str(part)
        if text == "":
            continue
        pointer += "/" + pointer_escape(text)
    return pointer or ""


def pointer_parts(pointer: str) -> list[str]:
    if not pointer:
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"invalid JSON Pointer: {pointer!r}")
    return [
        part.replace("~1", "/").replace("~0", "~")
        for part in pointer[1:].split("/")
    ]


def get_pointer(document: Any, pointer: str) -> Any:
    current = document
    for part in pointer_parts(pointer):
        if isinstance(current, dict):
            current = current[part]
        elif isinstance(current, list):
            current = current[int(part)]
        else:
            raise KeyError(pointer)
    return current


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def pretty_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_files(paths: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted({p.resolve() for p in paths}, key=lambda p: str(p)):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned[:120] or "unknown"


def relative_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def stable_value_key(value: Any) -> tuple[str, str]:
    if value is None:
        return ("0-null", "")
    if isinstance(value, bool):
        return ("1-bool", "1" if value else "0")
    if isinstance(value, (int, float)):
        return ("2-number", canonical_json(value))
    if isinstance(value, str):
        return ("3-string", value)
    return ("9-other", canonical_json(value))


def sorted_values(values: Iterable[Any]) -> list[Any]:
    unique: dict[str, Any] = {}
    for value in values:
        unique[canonical_json(value)] = value
    return [
        unique[key]
        for key in sorted(unique, key=lambda item: stable_value_key(json.loads(item)))
    ]


def type_set(schema: dict[str, Any]) -> set[str]:
    raw_type = schema.get("type")
    if raw_type is None:
        return set()
    if isinstance(raw_type, str):
        result = {raw_type}
    elif isinstance(raw_type, list):
        result = {item for item in raw_type if isinstance(item, str)}
    else:
        result = set()
    if schema.get("nullable") is True:
        result.add("null")
    return result


def enum_values(schema: dict[str, Any]) -> list[Any] | None:
    if "const" in schema:
        return [schema["const"]]
    value = schema.get("enum")
    if value is None:
        return None
    if not isinstance(value, list):
        return None
    return sorted_values(value)


def ensure_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def atomic_write_text(path: Path, text: str) -> None:
    ensure_directory(path.parent)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)

