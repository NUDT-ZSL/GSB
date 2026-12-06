"""JSON/CSV 产物写入辅助。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np


def to_native(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: to_native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_native(item) for item in value]
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(to_native(payload), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_reputation_csv(path: str | Path, reputation_result: dict[str, Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    circle_names = {
        circle["id"]: circle["name"]
        for circle in reputation_result.get("_circle_meta", [])
    }
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "round",
                "circle_id",
                "circle_name",
                "reputation",
                "trust",
                "wave",
                "source_circles",
                "source_amounts",
            ]
        )
        for cid in reputation_result["circle_order"]:
            for entry in reputation_result["series"][cid]:
                sources = entry.get("sources", [])
                writer.writerow(
                    [
                        entry["round"],
                        cid,
                        circle_names.get(cid, ""),
                        f"{entry['reputation']:.9f}",
                        f"{entry['trust']:.9f}",
                        f"{entry['wave']:.9f}",
                        "|".join(item["from_circle"] for item in sources),
                        "|".join(f"{float(item['amount']):.6f}" for item in sources),
                    ]
                )
    return target
