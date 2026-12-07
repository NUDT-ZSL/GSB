"""按学生与练习批次持久化偏差清单，并支持回读重放与逐字段一致性比对。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def canonical_json(payload: Any) -> str:
    """确定性序列化：键排序、固定分隔符与固定浮点文本，保证重跑逐字段一致。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint_text(text: str) -> str:
    return fingerprint_bytes(text.encode("utf-8"))


def save_run(store_dir: str | Path, result: dict[str, Any]) -> Path:
    base = Path(store_dir)
    batch_dir = base / result["student_id"] / result["batch_id"]
    batch_dir.mkdir(parents=True, exist_ok=True)
    run_path = batch_dir / f"run_{result['run_id']}.json"
    run_path.write_text(canonical_json(result), encoding="utf-8")

    index_path = batch_dir / "batch_index.json"
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
    else:
        index = {
            "student_id": result["student_id"],
            "batch_id": result["batch_id"],
            "runs": [],
        }
    entry = {
        "run_id": result["run_id"],
        "recording_id": result["recording_id"],
        "recording_sha256": result["input_fingerprints"]["recording_sha256"],
        "config_sha256": result["input_fingerprints"]["config_sha256"],
        "annotation_sha256": result["input_fingerprints"]["annotation_sha256"],
        "result_sha256": fingerprint_text(canonical_json(result)),
        "artifact": run_path.name,
    }
    index["runs"] = [item for item in index["runs"] if item["run_id"] != result["run_id"]]
    index["runs"].append(entry)
    index["runs"].sort(key=lambda item: item["run_id"])
    index_path.write_text(canonical_json(index), encoding="utf-8")
    return run_path


def load_run(store_dir: str | Path, student_id: str, batch_id: str, run_id: str) -> dict[str, Any]:
    path = Path(store_dir) / student_id / batch_id / f"run_{run_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def list_batch(store_dir: str | Path, student_id: str, batch_id: str) -> dict[str, Any]:
    index_path = Path(store_dir) / student_id / batch_id / "batch_index.json"
    return json.loads(index_path.read_text(encoding="utf-8"))


def replay_compare(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """逐字段比对两次运行，返回字段级差异；完全一致时 differences 为空。"""
    previous_volatile = _strip_run_meta(previous)
    current_volatile = _strip_run_meta(current)
    differences: list[dict[str, str]] = []
    _walk(previous_volatile, current_volatile, "", differences)
    return {
        "identical": not differences,
        "difference_count": len(differences),
        "differences": differences,
        "previous_run_id": previous.get("run_id"),
        "current_run_id": current.get("run_id"),
    }


def _strip_run_meta(result: dict[str, Any]) -> dict[str, Any]:
    cloned = json.loads(canonical_json(result))
    for key in ("created_at", "run_id"):
        cloned.pop(key, None)
    return cloned


def _walk(left: Any, right: Any, path: str, differences: list[dict[str, str]]) -> None:
    if type(left) is not type(right):
        differences.append({"path": path or "$", "previous": str(left), "current": str(right)})
        return
    if isinstance(left, dict):
        keys = sorted(set(left) | set(right))
        for key in keys:
            if key not in left or key not in right:
                differences.append(
                    {
                        "path": f"{path}.{key}" if path else key,
                        "previous": json.dumps(left.get(key), ensure_ascii=False),
                        "current": json.dumps(right.get(key), ensure_ascii=False),
                    }
                )
            else:
                _walk(left[key], right[key], f"{path}.{key}" if path else key, differences)
    elif isinstance(left, list):
        if len(left) != len(right):
            differences.append(
                {
                    "path": path or "$",
                    "previous": f"list[{len(left)}]",
                    "current": f"list[{len(right)}]",
                }
            )
            return
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            _walk(left_item, right_item, f"{path}[{index}]", differences)
    elif left != right:
        differences.append({"path": path or "$", "previous": str(left), "current": str(right)})

