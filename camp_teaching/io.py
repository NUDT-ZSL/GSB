from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import BusinessCode, ValidationFailure, diagnostic


def load_json(path: str | Path) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise ValidationFailure(
            [
                diagnostic(
                    BusinessCode.INPUT_READ_ERROR,
                    f"unable to read JSON input: {error}",
                    str(path),
                )
            ]
        ) from error


def write_json(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with open(destination, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
