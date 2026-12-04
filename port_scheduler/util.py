from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, TypeVar

T = TypeVar("T")


def stable_json_dumps(value: Any, *, indent: int | None = 2) -> str:
    """Serialize JSON deterministically, including list order as supplied."""
    if indent is None:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=indent,
    ) + "\n"


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stable_json_dumps(value), encoding="utf-8")


def write_jsonl(path: Path, rows: Iterable[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(stable_json_dumps(row, indent=None))
            handle.write("\n")


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def as_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def json_pointer(parts: Iterable[str | int]) -> str:
    text = ""
    for part in parts:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += ("." if text else "") + part
    return text
