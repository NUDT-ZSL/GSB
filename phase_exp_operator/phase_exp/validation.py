"""边表 + 相位序列逐条校验与规范化。

校验规则（业务要求 1）:
  * 边编号非空且唯一；
  * 边端点 src/dst 属于节点集合；
  * 依赖权重可解析为有限浮点数且非负；
  * 相位可解析为有限浮点数；
  * 每条边都有对应相位，相位引用的边编号存在于边表。

通过校验的记录按边表原始顺序组成规范化相位输入序列，
orig_index 保留原始边序，供后续分块与按边回查。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .models import Dataset, ValidatedGraph, ValidationIssue


def _parse_finite_float(raw: str) -> tuple[float | None, str | None]:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, "不是合法浮点数"
    if not math.isfinite(value):
        return None, "不是有限浮点数（NaN/Inf）"
    return value, None


def validate_dataset(dataset: Dataset) -> ValidatedGraph:
    """逐条校验，返回规范化图与问题清单。"""
    issues: list[ValidationIssue] = []
    node_set = set(dataset.node_ids)

    seen_edge_ids: set[str] = set()
    edge_by_id: dict[str, Any] = {}
    for edge in dataset.edges:
        if not edge.edge_id:
            issues.append(
                ValidationIssue(f"<row {edge.orig_index}>", "edge_id", "", "边编号为空")
            )
            continue
        if edge.edge_id in seen_edge_ids:
            issues.append(
                ValidationIssue(
                    edge.edge_id, "edge_id", edge.edge_id, "边编号重复"
                )
            )
        seen_edge_ids.add(edge.edge_id)
        edge_by_id[edge.edge_id] = edge

        if edge.src not in node_set:
            issues.append(
                ValidationIssue(
                    edge.edge_id, "src", edge.src, "源端点不在节点集合中"
                )
            )
        if edge.dst not in node_set:
            issues.append(
                ValidationIssue(
                    edge.edge_id, "dst", edge.dst, "目标端点不在节点集合中"
                )
            )
        if not math.isfinite(edge.weight):
            issues.append(
                ValidationIssue(
                    edge.edge_id, "weight", repr(edge.weight), "权重不是有限浮点数"
                )
            )
        elif edge.weight < 0.0:
            issues.append(
                ValidationIssue(
                    edge.edge_id, "weight", repr(edge.weight), "依赖权重为负"
                )
            )

    for edge_id, phase_record in dataset.phases.items():
        if edge_id not in edge_by_id:
            issues.append(
                ValidationIssue(
                    edge_id, "phase", repr(phase_record.phase), "相位引用的边不存在于边表"
                )
            )
            continue
        if not math.isfinite(phase_record.phase):
            issues.append(
                ValidationIssue(
                    edge_id,
                    "phase",
                    repr(phase_record.phase),
                    "相位不是有限浮点数（NaN/Inf）",
                )
            )

    valid_edge_ids: list[str] = []
    valid_orig: list[int] = []
    valid_src: list[str] = []
    valid_dst: list[str] = []
    valid_weights: list[float] = []
    valid_phases: list[float] = []
    valid_kinds: list[str] = []
    valid_truth: list[dict[str, Any]] = []

    bad_edge_ids = {issue.edge_id for issue in issues}
    for edge in dataset.edges:
        phase_record = dataset.phases.get(edge.edge_id)
        phase_ok = phase_record is not None and math.isfinite(phase_record.phase)
        edge_ok = (
            edge.edge_id not in bad_edge_ids
            and edge.src in node_set
            and edge.dst in node_set
            and math.isfinite(edge.weight)
            and edge.weight >= 0.0
        )
        if not (edge_ok and phase_ok):
            continue
        assert phase_record is not None
        valid_edge_ids.append(edge.edge_id)
        valid_orig.append(edge.orig_index)
        valid_src.append(edge.src)
        valid_dst.append(edge.dst)
        valid_weights.append(float(edge.weight))
        valid_phases.append(float(phase_record.phase))
        valid_kinds.append(phase_record.kind)
        valid_truth.append(dict(phase_record.truth))

    return ValidatedGraph(
        edge_ids=valid_edge_ids,
        orig_indices=valid_orig,
        node_ids=list(dataset.node_ids),
        src=valid_src,
        dst=valid_dst,
        weights=np.asarray(valid_weights, dtype=np.float64),
        phases=np.asarray(valid_phases, dtype=np.float64),
        kinds=valid_kinds,
        truth=valid_truth,
        issues=issues,
    )


def write_normalized_sequence(graph: ValidatedGraph, path: str) -> None:
    """写出规范化相位输入序列（保留原始边序）。"""
    import csv
    from pathlib import Path

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["seq_index", "orig_index", "edge_id", "phase_float64", "kind"])
        for seq_index, (orig_index, edge_id, phase, kind) in enumerate(
            zip(graph.orig_indices, graph.edge_ids, graph.phases, graph.kinds)
        ):
            writer.writerow([seq_index, orig_index, edge_id, repr(float(phase)), kind])
