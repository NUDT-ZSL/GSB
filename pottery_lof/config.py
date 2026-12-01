"""Parameter files, defaults, validation and configuration snapshots.

A parameter file is JSON.  ``snapshot_id`` is a hash of the fully merged
parameter document (requirement 6: identical snapshots reproduce identical
results).  ``config_fingerprint`` hashes only the computation-relevant
subset so that review annotations can detect a changed grouping column or
k value (requirement 5).
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from .errors import Code, KernelError

DEFAULT_PARAMS: dict[str, Any] = {
    "schema_version": 1,
    "config_name": "default-k5-vessel",
    "columns": {
        "id": "原始编号",
        "categorical": ["纹饰类型", "陶色编码"],
        "numeric": ["刻划密度", "断面弧度", "壁厚"],
        "group": "器型粗标",
    },
    "grouping": {"mode": "column", "column": "器型粗标"},
    "k": 5,
    "min_group_size": 8,
    "distance": {
        "metric": "mixed_weighted",
        "categorical_weight": 1.0,
        "numeric_weight": 1.0,
        "eps": 1e-12,
    },
    "baseline": {
        "z_threshold": 2.5,
        "lof_floor": 1.05,
        "lof_absolute_threshold": 1.5,
        "robust_scale_factor": 1.4826,
    },
    "classify": {
        "neighbor_k": 8,
        "cross_group_dominance": 0.6,
        "cross_distance_ratio": 1.15,
        "cross_nearest_ratio": 1.0,
        "minority_cross_ratio": 0.25,
    },
    "paths": {"records_dir": "records"},
}

# Fields whose change invalidates the basis of persisted review annotations.
COMPUTATION_KEYS = ("columns", "grouping", "k", "distance", "baseline", "classify")


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``."""
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def canonical_json(payload: Any) -> str:
    """Deterministic JSON text used for hashing."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot_id(params: dict[str, Any]) -> str:
    digest = hashlib.sha256(canonical_json(params).encode("utf-8")).hexdigest()[:12]
    return f"snap_{digest}"


def config_fingerprint(params: dict[str, Any]) -> str:
    subset = {key: params.get(key) for key in COMPUTATION_KEYS}
    digest = hashlib.sha256(canonical_json(subset).encode("utf-8")).hexdigest()[:12]
    return f"cfg_{digest}"


def file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def grouping_description(params: dict[str, Any]) -> str:
    grouping = params.get("grouping", {})
    mode = grouping.get("mode", "column")
    if mode == "column":
        return f"按列 [{grouping.get('column')}] 分组"
    if mode == "combined":
        return "组合分组 [" + " + ".join(grouping.get("columns", [])) + "]"
    if mode == "mapping":
        return f"按列 [{grouping.get('column')}] 映射粗分组"
    return f"未知分组模式 {mode}"


def validate_params(params: dict[str, Any]) -> None:
    def fail(message: str, details: dict[str, Any] | None = None) -> None:
        raise KernelError(Code.CONFIG_INVALID, message, details or {"params": params})

    columns = params.get("columns")
    if not isinstance(columns, dict):
        fail("参数 columns 必须为对象")
    for key in ("id", "group"):
        if not isinstance(columns.get(key), str) or not columns[key].strip():
            fail(f"columns.{key} 必须为非空列名")
    for key in ("categorical", "numeric"):
        values = columns.get(key)
        if not isinstance(values, list) or not values or not all(isinstance(v, str) and v for v in values):
            fail(f"columns.{key} 必须为非空字符串列表")

    k = params.get("k")
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        fail("参数 k 必须为 >=1 的整数")
    min_size = params.get("min_group_size")
    if not isinstance(min_size, int) or isinstance(min_size, bool) or min_size < 2:
        fail("参数 min_group_size 必须为 >=2 的整数（可估计下限）")

    grouping = params.get("grouping")
    if not isinstance(grouping, dict):
        fail("参数 grouping 必须为对象")
    mode = grouping.get("mode", "column")
    if mode == "column":
        if not isinstance(grouping.get("column"), str) or not grouping["column"]:
            fail("grouping.mode=column 需要 grouping.column")
    elif mode == "combined":
        cols = grouping.get("columns")
        if not isinstance(cols, list) or len(cols) < 2 or not all(isinstance(c, str) for c in cols):
            fail("grouping.mode=combined 需要 grouping.columns 至少两个列名")
    elif mode == "mapping":
        if not isinstance(grouping.get("column"), str) or not isinstance(grouping.get("map"), dict):
            fail("grouping.mode=mapping 需要 grouping.column 与 grouping.map 对象")
    else:
        fail(f"不支持的 grouping.mode: {mode}")

    distance = params.get("distance", {})
    if distance.get("metric", "mixed_weighted") not in ("mixed_weighted", "euclidean"):
        fail("distance.metric 仅支持 mixed_weighted / euclidean")
    for key in ("categorical_weight", "numeric_weight", "eps"):
        value = distance.get(key, DEFAULT_PARAMS["distance"][key])
        if not isinstance(value, (int, float)) or value < 0:
            fail(f"distance.{key} 必须为非负数")

    baseline = params.get("baseline", {})
    if not isinstance(baseline.get("z_threshold", 2.5), (int, float)) or baseline["z_threshold"] <= 0:
        fail("baseline.z_threshold 必须为正数")
    if not isinstance(baseline.get("lof_floor", 1.05), (int, float)):
        fail("baseline.lof_floor 必须为数值")

    classify = params.get("classify", {})
    ck = classify.get("neighbor_k", 8)
    if not isinstance(ck, int) or isinstance(ck, bool) or ck < 1:
        fail("classify.neighbor_k 必须为 >=1 的整数")
    ratio = classify.get("cross_group_dominance", 0.6)
    if not isinstance(ratio, (int, float)) or not (0 < ratio <= 1):
        fail("classify.cross_group_dominance 必须在 (0,1] 区间")


def load_params(path: str | Path) -> dict[str, Any]:
    """Load a JSON parameter file and merge it over the built-in defaults."""
    path = Path(path)
    if not path.exists():
        raise KernelError(Code.CONFIG_INVALID, f"参数文件不存在: {path}", {"path": str(path)})
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KernelError(
            Code.CONFIG_INVALID,
            f"参数文件 JSON 解析失败: {path}: {exc.msg} (line {exc.lineno})",
            {"path": str(path)},
        ) from exc
    if not isinstance(raw, dict):
        raise KernelError(Code.CONFIG_INVALID, "参数文件顶层必须为 JSON 对象", {"path": str(path)})
    params = deep_merge(DEFAULT_PARAMS, raw)
    validate_params(params)
    params["_params_path"] = str(path.resolve())
    return params


def params_without_runtime_path(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if not k.startswith("_")}
