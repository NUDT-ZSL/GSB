"""比对两次运行的输出目录，核对整批重跑与增量更新逐项一致。"""

from __future__ import annotations
import json
import os
from typing import Any, Dict, List

from .io_utils import canonical_dumps, read_json, read_jsonl

COMPARE_FILES = [
    "bias_records.json",
    "normalization_table.json",
    "anomalies.json",
    "graph.json",
    "causal_order.json",
    "conflicts.json",
    "manual_review.json",
    "resolved_conflicts.json",
    "reestimate_report.json",
    "source_order_checks.json",
    "normalized_events.jsonl",
]


def _load_for_compare(path: str) -> Any:
    if path.endswith(".jsonl"):
        return read_jsonl(path)
    return read_json(path)


def compare_outputs(dir_a: str, dir_b: str,
                    files: List[str] = None) -> Dict[str, Any]:
    files = files or COMPARE_FILES
    results = []
    all_identical = True

    all_names = set(files)
    for sub in ("normalized_by_source",):
        pa = os.path.join(dir_a, sub)
        pb = os.path.join(dir_b, sub)
        names_a = sorted(os.listdir(pa)) if os.path.isdir(pa) else []
        names_b = sorted(os.listdir(pb)) if os.path.isdir(pb) else []
        if names_a != names_b:
            all_identical = False
            results.append({"file": f"{sub}/(file_list)", "identical": False,
                            "detail": f"文件列表不同: A={names_a} B={names_b}"})
        for name in names_a:
            if name in names_b:
                all_names.add(f"{sub}/{name}")

    for rel in sorted(all_names):
        path_a = os.path.join(dir_a, rel)
        path_b = os.path.join(dir_b, rel)
        if not os.path.isfile(path_a) or not os.path.isfile(path_b):
            all_identical = False
            results.append({"file": rel, "identical": False,
                            "detail": f"缺失: A={os.path.isfile(path_a)} "
                                      f"B={os.path.isfile(path_b)}"})
            continue
        try:
            obj_a = _load_for_compare(path_a)
            obj_b = _load_for_compare(path_b)
        except Exception as exc:  # noqa: BLE001
            all_identical = False
            results.append({"file": rel, "identical": False, "detail": f"读取失败: {exc}"})
            continue
        if canonical_dumps(obj_a) == canonical_dumps(obj_b):
            results.append({"file": rel, "identical": True, "detail": "逐项一致"})
        else:
            all_identical = False
            detail = _first_diff(obj_a, obj_b)
            results.append({"file": rel, "identical": False, "detail": detail})

    return {"identical": all_identical, "dir_a": os.path.abspath(dir_a),
            "dir_b": os.path.abspath(dir_b), "files": results}


def _first_diff(a: Any, b: Any, path: str = "$", depth: int = 0) -> str:
    if depth > 6:
        return f"{path}: 结构过深，内容不同"
    if type(a) is not type(b):
        return f"{path}: 类型不同 {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        keys_a, keys_b = set(a), set(b)
        if keys_a != keys_b:
            return f"{path}: 键集合不同 only_a={sorted(keys_a - keys_b)[:5]} " \
                   f"only_b={sorted(keys_b - keys_a)[:5]}"
        for key in sorted(keys_a):
            diff = _first_diff(a[key], b[key], f"{path}.{key}", depth + 1)
            if diff:
                return diff
        return ""
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: 列表长度不同 {len(a)} != {len(b)}"
        for index, (item_a, item_b) in enumerate(zip(a, b)):
            diff = _first_diff(item_a, item_b, f"{path}[{index}]", depth + 1)
            if diff:
                return diff
        return ""
    if a != b:
        return f"{path}: 值不同 {a!r} != {b!r}"
    return ""
