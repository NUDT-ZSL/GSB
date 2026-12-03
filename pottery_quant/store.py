"""运行记录与产物落盘工具。"""

from __future__ import annotations
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_json(path: str | Path, obj: Any) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")
    os.replace(tmp, p)
    return p


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_csv(path: str | Path, rows: Iterable[dict[str, Any]],
              fieldnames: list[str] | None = None) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    rows = list(rows)
    if fieldnames is None:
        keys: list[str] = []
        for row in rows:
            for key in row.keys():
                if key not in keys:
                    keys.append(key)
        fieldnames = keys
    with p.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            flat = {k: _csv_value(row.get(k, "")) for k in fieldnames}
            writer.writerow(flat)
    return p


def _csv_value(value: Any) -> Any:
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, float):
        if value != value:
            return ""
        return repr(value)
    return value


def save_npy(path: str | Path, array: np.ndarray) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    np.save(p, np.asarray(array))
    return p


def load_npy(path: str | Path) -> np.ndarray:
    return np.load(Path(path), allow_pickle=False)


def append_jsonl(path: str | Path, record: dict[str, Any]) -> Path:
    p = Path(path)
    ensure_dir(p.parent)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return p


def load_index(output_root: str | Path) -> dict[str, Any]:
    index_path = Path(output_root) / "runs_index.json"
    if not index_path.exists():
        return {"schema_version": 1, "runs": []}
    return read_json(index_path)


def upsert_run_index(output_root: str | Path, record: dict[str, Any]) -> dict[str, Any]:
    """按 run_id  upsert 运行索引；重跑同一配置（同一 run_id）只更新该条记录。"""
    root = ensure_dir(output_root)
    index_path = root / "runs_index.json"
    index = load_index(root)
    runs = index.setdefault("runs", [])
    for idx, existing in enumerate(runs):
        if existing.get("run_id") == record["run_id"]:
            prev_count = int(existing.get("run_count", 1))
            record = dict(record)
            record["run_count"] = prev_count + 1
            record.setdefault("first_created_at", existing.get("first_created_at"))
            runs[idx] = record
            break
    else:
        record = dict(record)
        record["run_count"] = 1
        record["first_created_at"] = record.get("finished_at", utc_now_iso())
        runs.append(record)
    write_json(index_path, index)
    return index


def reject_config(output_root: str | Path, error: dict[str, Any],
                  config_path: str | None = None) -> Path:
    """把被拒绝的配置尝试追加到 output/config_rejections.jsonl（不触碰运行记录）。"""
    root = ensure_dir(output_root)
    return append_jsonl(root / "config_rejections.jsonl", {
        "rejected_at": utc_now_iso(),
        "config_path": config_path,
        **error,
    })
