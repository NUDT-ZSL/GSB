from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ArchiveError


def canonical_json(value: Any, *, indent: int | None = 2) -> str:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=indent,
            separators=(",", ": ") if indent is not None else (",", ":"),
        )
        + "\n"
    )


def read_json(path: str | Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise ArchiveError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ArchiveError(f"invalid JSON in {path}: {exc}") from exc


def write_json(path: str | Path, value: Any, *, indent: int | None = 2) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(canonical_json(value, indent=indent), encoding="utf-8")

