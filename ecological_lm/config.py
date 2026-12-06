from __future__ import annotations

import json
from pathlib import Path
from typing import Any


CATEGORY_NAMES = {
    "vegetation_composition": "植被组成",
    "restoration_record": "恢复阶段",
    "survey_report": "样地调查",
}

CATEGORY_KEYS = tuple(CATEGORY_NAMES)

CATEGORY_FILES = {
    "vegetation_composition": "vegetation.jsonl",
    "restoration_record": "restoration.jsonl",
    "survey_report": "survey.jsonl",
}


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def ensure_dir(path: str | Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
