"""回放产物的 JSON 读写（确定性、UTF-8、缩进）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_json(path: str | Path, obj: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return target


def write_text(path: str | Path, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")
    return target


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


ARTIFACT_FILES = {
    "requests": "requests.json",
    "routing": "routing.json",
    "routing_baseline": "routing_baseline.json",
    "shadow_results": "shadow_results.json",
    "baseline_results": "baseline_results.json",
    "traces": "traces.json",
    "writes": "writes.json",
    "violations": "violations.json",
    "diff": "diff.json",
    "capacity": "capacity.json",
    "report": "report.json",
    "summary_markdown": "summary.md",
}
