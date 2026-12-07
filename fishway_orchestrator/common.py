from __future__ import annotations

import json
import os
import tempfile
from typing import Any, Dict, Iterable, List


def load_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json_atomic(path: str, data: Any) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(
        prefix=".fishway-", suffix=".json", dir=directory, text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_path, path)
    except BaseException:
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise


def sort_key(value: Any) -> tuple:
    if isinstance(value, dict):
        return (str(value.get("event_id") or value.get("id") or ""),)
    return (str(value),)


def grouped(items: Iterable[Dict[str, Any]], key: str) -> Dict[str, List[Dict[str, Any]]]:
    result: Dict[str, List[Dict[str, Any]]] = {}
    for item in items:
        result.setdefault(str(item.get(key)), []).append(item)
    for group in result.values():
        group.sort(key=lambda item: (
            str(item.get("section_id", "")),
            str(item.get("terminal_id", "")),
            str(item.get("config_id", "")),
            str(item.get("notification_id", "")),
        ))
    return dict(sorted(result.items()))


def deterministic_id(*parts: Any) -> str:
    return ":".join(str(part) for part in parts)
