"""输入读取与业务校验。

支持两种输入形态：
1. 单用例文件：顶层即 case（含 candidates/scores/k/weights/chunk_size）。
2. 批量文件：顶层 {"cases": [case, ...]}。

目录输入会读取顶层全部 *.json，每个文件按单用例处理后组成批量。

任何校验失败都抛出 :class:`CaseValidationError`，调用方必须在计算前终止。
"""
from __future__ import annotations

import json
import math
import os
from typing import Any

from .codes import BusinessCode as BC
from .codes import CaseValidationError

DEFAULT_CHUNK_SIZE = 8


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _as_number_list(values: Any, metric: str, expected: int) -> list[float]:
    if not isinstance(values, list):
        raise CaseValidationError(
            BC.LENGTH_MISMATCH,
            f"度量路 {metric!r} 的分数必须是数组",
            {"metric": metric, "expected_length": expected, "actual_type": type(values).__name__},
        )
    if len(values) != expected:
        raise CaseValidationError(
            BC.LENGTH_MISMATCH,
            f"度量路 {metric!r} 分数长度 {len(values)} 与候选数 {expected} 错位（需按候选顺序一一对齐）",
            {"metric": metric, "expected_length": expected, "actual_length": len(values)},
        )
    parsed: list[float] = []
    for index, value in enumerate(values):
        if not _is_finite_number(value):
            raise CaseValidationError(
                BC.SCHEMA_ERROR,
                f"度量路 {metric!r} 第 {index + 1} 个分数不是有限数值: {value!r}",
                {"metric": metric, "index": index, "value": value},
            )
        parsed.append(float(value))
    return parsed


def validate_case(raw: Any, source: str = "<inline>") -> dict:
    """把原始 JSON 对象校验并规范化为内部 canonical case。"""
    if not isinstance(raw, dict):
        raise CaseValidationError(BC.SCHEMA_ERROR, "用例顶层必须是 JSON 对象", {"source": source})

    case_id = str(raw.get("case_id") or raw.get("name") or "CASE-UNNAMED")

    candidates_raw = raw.get("candidates")
    if not isinstance(candidates_raw, list) or not candidates_raw:
        raise CaseValidationError(
            BC.SCHEMA_ERROR,
            "candidates 必须是非空候选数组，每个候选需含唯一 candidate_id",
            {"case_id": case_id},
        )

    candidates: list[dict] = []
    candidate_ids: list[str] = []
    seen: set[str] = set()
    for index, candidate in enumerate(candidates_raw):
        if not isinstance(candidate, dict):
            raise CaseValidationError(
                BC.SCHEMA_ERROR,
                f"第 {index + 1} 个候选不是对象",
                {"case_id": case_id, "index": index},
            )
        candidate_id = candidate.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id.strip():
            raise CaseValidationError(
                BC.SCHEMA_ERROR,
                f"第 {index + 1} 个候选缺少非空字符串 candidate_id",
                {"case_id": case_id, "index": index},
            )
        candidate_id = candidate_id.strip()
        if candidate_id in seen:
            raise CaseValidationError(
                BC.DUPLICATE_CANDIDATE_ID,
                f"候选标识重复: {candidate_id!r}（首次出现于第 {candidate_ids.index(candidate_id) + 1} 位，"
                f"重复于第 {index + 1} 位）",
                {"case_id": case_id, "duplicate_id": candidate_id, "duplicate_index": index},
            )
        seen.add(candidate_id)
        candidate = dict(candidate)
        candidate["candidate_id"] = candidate_id
        candidates.append(candidate)
        candidate_ids.append(candidate_id)

    candidate_count = len(candidate_ids)

    metrics_raw = raw.get("metrics")
    if not isinstance(metrics_raw, list) or not metrics_raw:
        raise CaseValidationError(
            BC.SCHEMA_ERROR,
            "metrics 必须是非空数组，列出每一路相似度度量名",
            {"case_id": case_id},
        )
    metrics: list[str] = []
    for metric in metrics_raw:
        if not isinstance(metric, str) or not metric.strip():
            raise CaseValidationError(BC.SCHEMA_ERROR, "metrics 中存在空度量名", {"case_id": case_id})
        metrics.append(metric.strip())
    if len(set(metrics)) != len(metrics):
        raise CaseValidationError(
            BC.SCHEMA_ERROR,
            f"metrics 中存在重复度量名: {metrics}",
            {"case_id": case_id, "metrics": metrics},
        )

    scores_raw = raw.get("scores")
    if not isinstance(scores_raw, dict):
        raise CaseValidationError(
            BC.MISSING_METRIC_CHANNEL,
            "scores 缺失或不是以度量名为键的对象，无法读取任何相似度分数路",
            {"case_id": case_id, "required_metrics": metrics},
        )

    scores: dict[str, list[float]] = {}
    missing: list[str] = []
    for metric in metrics:
        if metric not in scores_raw:
            missing.append(metric)
    if missing:
        raise CaseValidationError(
            BC.MISSING_METRIC_CHANNEL,
            f"缺失相似度分数路: {', '.join(missing)}（scores 中找不到对应键）",
            {"case_id": case_id, "missing_metrics": missing, "available_metrics": sorted(scores_raw.keys())},
        )
    for metric in metrics:
        scores[metric] = _as_number_list(scores_raw[metric], metric, candidate_count)

    weights_raw = raw.get("weights")
    weights: dict[str, float] = {}
    if isinstance(weights_raw, dict):
        missing_weights = [metric for metric in metrics if metric not in weights_raw]
        if missing_weights:
            raise CaseValidationError(
                BC.INVALID_WEIGHTS,
                f"权重缺失: {', '.join(missing_weights)}，每一路度量都必须给出权重",
                {"case_id": case_id, "missing_weights": missing_weights},
            )
        for metric in metrics:
            weight = weights_raw[metric]
            if not _is_finite_number(weight):
                raise CaseValidationError(
                    BC.INVALID_WEIGHTS,
                    f"度量 {metric!r} 的权重不是有限数值: {weight!r}",
                    {"case_id": case_id, "metric": metric, "value": weight},
                )
            if float(weight) < 0.0:
                raise CaseValidationError(
                    BC.INVALID_WEIGHTS,
                    f"度量 {metric!r} 的权重为负: {weight}（权重必须非负）",
                    {"case_id": case_id, "metric": metric, "value": float(weight)},
                )
            weights[metric] = float(weight)
    elif isinstance(weights_raw, list):
        if len(weights_raw) != len(metrics):
            raise CaseValidationError(
                BC.INVALID_WEIGHTS,
                f"权重数组长度 {len(weights_raw)} 与度量路数 {len(metrics)} 不一致",
                {"case_id": case_id, "expected": len(metrics), "actual": len(weights_raw)},
            )
        for metric, weight in zip(metrics, weights_raw):
            if not _is_finite_number(weight) or float(weight) < 0.0:
                raise CaseValidationError(
                    BC.INVALID_WEIGHTS,
                    f"度量 {metric!r} 的权重非法: {weight!r}（需为非负有限数）",
                    {"case_id": case_id, "metric": metric, "value": weight},
                )
            weights[metric] = float(weight)
    else:
        raise CaseValidationError(
            BC.INVALID_WEIGHTS,
            "weights 必须是以度量名为键的对象（或与 metrics 对齐的数组）",
            {"case_id": case_id},
        )

    if not any(weight > 0.0 for weight in weights.values()):
        raise CaseValidationError(
            BC.INVALID_WEIGHTS,
            "所有权重均为 0，融合分数将失去区分度（权重必须非负且不全为零）",
            {"case_id": case_id, "weights": weights},
        )

    k_raw = raw.get("k")
    if isinstance(k_raw, bool) or not isinstance(k_raw, int):
        raise CaseValidationError(
            BC.INVALID_K,
            f"K 必须是整数，收到 {k_raw!r}",
            {"case_id": case_id, "k": k_raw},
        )
    k = int(k_raw)
    if k < 1 or k > candidate_count:
        raise CaseValidationError(
            BC.INVALID_K,
            f"非法 K={k}：需满足 1 <= K <= 候选数 {candidate_count}",
            {"case_id": case_id, "k": k, "candidate_count": candidate_count},
        )

    chunk_raw = raw.get("chunk_size", DEFAULT_CHUNK_SIZE)
    if isinstance(chunk_raw, bool) or not isinstance(chunk_raw, int) or int(chunk_raw) < 1:
        raise CaseValidationError(
            BC.INVALID_CHUNK_SIZE,
            f"分块大小 chunk_size 必须是正整数，收到 {chunk_raw!r}",
            {"case_id": case_id, "chunk_size": chunk_raw},
        )
    chunk_size = int(chunk_raw)

    labels_raw = raw.get("metric_labels")
    metric_labels: dict[str, str] = {}
    if isinstance(labels_raw, dict):
        metric_labels = {str(key): str(value) for key, value in labels_raw.items()}
    for metric in metrics:
        metric_labels.setdefault(metric, metric)

    return {
        "case_id": case_id,
        "title": str(raw.get("title") or case_id),
        "seed": raw.get("seed"),
        "candidates": candidates,
        "candidate_ids": candidate_ids,
        "metrics": metrics,
        "metric_labels": metric_labels,
        "scores": scores,
        "weights": weights,
        "weight_sum": math.fsum(weights[m] for m in metrics),
        "k": k,
        "chunk_size": chunk_size,
        "source": source,
    }


def _read_json_file(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise CaseValidationError(
            BC.INPUT_IO_ERROR,
            f"输入文件无法读取: {path} ({exc.__class__.__name__}: {exc})",
            {"path": path},
        ) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise CaseValidationError(
            BC.JSON_PARSE_ERROR,
            f"输入文件不是合法 JSON: {path}（第 {exc.lineno} 行第 {exc.colno} 列: {exc.msg}）",
            {"path": path, "line": exc.lineno, "column": exc.colno},
        ) from exc


def load_input(path: str) -> dict:
    """加载输入文件或目录，返回 {"kind": "single"|"batch", "cases": [...], "source": path}。"""
    if os.path.isdir(path):
        files = sorted(
            os.path.join(path, name)
            for name in os.listdir(path)
            if name.lower().endswith(".json") and os.path.isfile(os.path.join(path, name))
        )
        if not files:
            raise CaseValidationError(BC.INPUT_IO_ERROR, f"输入目录中没有 .json 文件: {path}", {"path": path})
        cases: list[dict] = []
        for file in files:
            bundle = load_input(file)
            cases.extend(bundle["cases"])
        return {"kind": "batch", "cases": cases, "source": path, "seed": None}

    raw = _read_json_file(path)
    if isinstance(raw, dict) and isinstance(raw.get("cases"), list):
        cases = [validate_case(item, source=f"{path}#cases[{index}]") for index, item in enumerate(raw["cases"])]
        if not cases:
            raise CaseValidationError(BC.SCHEMA_ERROR, "批量文件中的 cases 为空数组", {"path": path})
        return {"kind": "batch", "cases": cases, "source": path, "seed": raw.get("seed")}

    case = validate_case(raw, source=path)
    return {"kind": "single", "cases": [case], "source": path, "seed": raw.get("seed")}
