from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .models import Dataset, GroupPlan, GroupSpec, ScheduleConfig, SparseCSR


INTRA_GROUP_BLOCK = "intra_group_block"
INTER_GROUP_MERGE = "inter_group_merge"
WHOLE_GROUP_PAD = "whole_group_pad"
ALL_STRATEGIES = (INTRA_GROUP_BLOCK, INTER_GROUP_MERGE, WHOLE_GROUP_PAD)
STRATEGY_LABELS = {
    INTRA_GROUP_BLOCK: "组内分块",
    INTER_GROUP_MERGE: "组间合并",
    WHOLE_GROUP_PAD: "整组填充",
}


def _ceil_div(value: int, divisor: int) -> int:
    return 0 if value <= 0 else (value + divisor - 1) // divisor


def _padding_cause(
    *,
    strategy: str,
    implicit_zero_elements: int,
    alignment_padding_elements: int,
    allocated_elements: int,
    merge_group_count: int,
) -> str:
    if allocated_elements == 0:
        return "空组，无分配容量"
    implicit_share = (
        implicit_zero_elements / allocated_elements if allocated_elements else 0.0
    )
    alignment_share = (
        alignment_padding_elements / allocated_elements if allocated_elements else 0.0
    )
    if strategy == INTER_GROUP_MERGE and merge_group_count > 1:
        if alignment_share >= implicit_share:
            return (
                "组间合并采用共同容量并对齐尺寸，块对角权重带来结构填充"
                f"（对齐 {alignment_share:.2%}）"
            )
        return (
            "组间合并采用共同容量，低密度样本的隐式零值与块对角权重共同抬高填充"
            f"（隐式零值 {implicit_share:.2%}）"
        )
    if implicit_share >= alignment_share and implicit_share > 0.0:
        return (
            "特征矩阵稀疏，大量隐式零值在批处理缓冲区中形成填充"
            f"（隐式零值 {implicit_share:.2%}，块对齐 {alignment_share:.2%}）"
        )
    if alignment_share > 0.0:
        return (
            "尺寸未整除分块，尾部对齐形成填充"
            f"（块对齐 {alignment_share:.2%}，隐式零值 {implicit_share:.2%}）"
        )
    return "无填充"


def _common_group_metrics(
    spec: GroupSpec, features: SparseCSR, schedule: ScheduleConfig
) -> dict[str, Any]:
    rows, cols = spec.samples, spec.features
    row_capacity = _ceil_div(rows, schedule.block_rows) * schedule.block_rows
    feature_capacity = _ceil_div(cols, schedule.block_cols) * schedule.block_cols
    allocated = row_capacity * feature_capacity
    actual_cells = rows * cols
    nnz = features.nnz
    padding_elements = max(0, allocated - nnz)
    alignment_padding = max(0, allocated - actual_cells)
    implicit_zero = max(0, actual_cells - nnz)
    padding_rate = padding_elements / allocated if allocated else 0.0
    alignment_rate = alignment_padding / allocated if allocated else 0.0
    return {
        "row_capacity": row_capacity,
        "feature_capacity": feature_capacity,
        "allocated": allocated,
        "actual_cells": actual_cells,
        "nnz": nnz,
        "padding_elements": padding_elements,
        "alignment_padding_elements": alignment_padding,
        "implicit_zero_elements": implicit_zero,
        "padding_rate": padding_rate,
        "alignment_padding_rate": alignment_rate,
        "useful_ops": nnz * spec.aliases,
    }


def _make_intra_plan(
    *,
    spec: GroupSpec,
    features: SparseCSR,
    schedule: ScheduleConfig,
    rationale: str,
    selection_inputs: dict[str, Any],
    row_ratio: float,
    footprint_ratio: float,
) -> GroupPlan:
    metrics = _common_group_metrics(spec, features, schedule)
    rows, cols = spec.samples, spec.features
    row_blocks = _ceil_div(rows, schedule.block_rows)
    feature_blocks = _ceil_div(cols, schedule.block_cols)
    _, active = features.nonempty_block_counts(
        schedule.block_rows, schedule.block_cols
    )
    padded_ops = 0
    for rb, cb, _count in active:
        block_height = min(schedule.block_rows, max(0, rows - rb * schedule.block_rows))
        block_width = min(
            schedule.block_cols, max(0, cols - cb * schedule.block_cols)
        )
        padded_ops += block_height * block_width * spec.aliases
    estimated_bytes = (
        metrics["allocated"]
        + spec.features * spec.aliases
        + spec.samples * spec.aliases
    ) * np.dtype(np.float64).itemsize
    return GroupPlan(
        group_id=spec.group_id,
        strategy=INTRA_GROUP_BLOCK,
        row_blocks=row_blocks,
        feature_blocks=feature_blocks,
        block_rows=schedule.block_rows,
        block_cols=schedule.block_cols,
        capacity_rows=metrics["row_capacity"],
        capacity_features=metrics["feature_capacity"],
        alias_capacity=spec.aliases,
        allocated_elements=metrics["allocated"],
        padding_elements=metrics["padding_elements"],
        alignment_padding_elements=metrics["alignment_padding_elements"],
        implicit_zero_elements=metrics["implicit_zero_elements"],
        padding_rate=metrics["padding_rate"],
        alignment_padding_rate=metrics["alignment_padding_rate"],
        useful_ops=metrics["useful_ops"],
        padded_ops=padded_ops,
        estimated_bytes=estimated_bytes,
        row_size_ratio=row_ratio,
        footprint_size_ratio=footprint_ratio,
        rationale=rationale,
        selection_inputs=selection_inputs,
        actual_block_shape=(
            min(schedule.block_rows, rows),
            min(schedule.block_cols, cols),
        ),
        padding_cause=_padding_cause(
            strategy=INTRA_GROUP_BLOCK,
            implicit_zero_elements=metrics["implicit_zero_elements"],
            alignment_padding_elements=metrics["alignment_padding_elements"],
            allocated_elements=metrics["allocated"],
            merge_group_count=1,
        ),
    )


def _make_whole_plan(
    *,
    spec: GroupSpec,
    features: SparseCSR,
    schedule: ScheduleConfig,
    rationale: str,
    selection_inputs: dict[str, Any],
    row_ratio: float,
    footprint_ratio: float,
) -> GroupPlan:
    metrics = _common_group_metrics(spec, features, schedule)
    padded_ops = metrics["allocated"] * spec.aliases
    estimated_bytes = (
        metrics["allocated"]
        + spec.features * spec.aliases
        + spec.samples * spec.aliases
    ) * np.dtype(np.float64).itemsize
    return GroupPlan(
        group_id=spec.group_id,
        strategy=WHOLE_GROUP_PAD,
        row_blocks=0 if spec.samples == 0 else 1,
        feature_blocks=0 if spec.features == 0 else 1,
        block_rows=max(spec.samples, metrics["row_capacity"]),
        block_cols=max(spec.features, metrics["feature_capacity"]),
        capacity_rows=metrics["row_capacity"],
        capacity_features=metrics["feature_capacity"],
        alias_capacity=spec.aliases,
        allocated_elements=metrics["allocated"],
        padding_elements=metrics["padding_elements"],
        alignment_padding_elements=metrics["alignment_padding_elements"],
        implicit_zero_elements=metrics["implicit_zero_elements"],
        padding_rate=metrics["padding_rate"],
        alignment_padding_rate=metrics["alignment_padding_rate"],
        useful_ops=metrics["useful_ops"],
        padded_ops=padded_ops,
        estimated_bytes=estimated_bytes,
        row_size_ratio=row_ratio,
        footprint_size_ratio=footprint_ratio,
        rationale=rationale,
        selection_inputs=selection_inputs,
        actual_block_shape=(metrics["row_capacity"], metrics["feature_capacity"]),
        padding_cause=_padding_cause(
            strategy=WHOLE_GROUP_PAD,
            implicit_zero_elements=metrics["implicit_zero_elements"],
            alignment_padding_elements=metrics["alignment_padding_elements"],
            allocated_elements=metrics["allocated"],
            merge_group_count=1,
        ),
    )


def _make_merge_plans(
    *,
    chunk_id: str,
    specs: list[GroupSpec],
    features: dict[str, SparseCSR],
    schedule: ScheduleConfig,
    rationale_builder,
    selection_inputs: dict[str, Any],
    ratios: dict[str, tuple[float, float]],
) -> list[GroupPlan]:
    row_capacity = max((spec.samples for spec in specs), default=0)
    feature_capacity = max((spec.features for spec in specs), default=0)
    alias_capacity = max((spec.aliases for spec in specs), default=0)
    chunk_group_ids = tuple(spec.group_id for spec in specs)
    plans: list[GroupPlan] = []
    for spec in specs:
        group_features = features[spec.group_id]
        actual_cells = spec.samples * spec.features
        allocated = row_capacity * feature_capacity
        padding_elements = max(0, allocated - group_features.nnz)
        alignment_padding = max(0, allocated - actual_cells)
        implicit_zero = max(0, actual_cells - group_features.nnz)
        padding_rate = padding_elements / allocated if allocated else 0.0
        alignment_rate = alignment_padding / allocated if allocated else 0.0
        padded_ops = allocated * alias_capacity
        weight_capacity = feature_capacity * alias_capacity
        estimated_bytes = (
            allocated
            + weight_capacity
            + weight_capacity * max(1, len(specs) - 1)
            + spec.samples * spec.aliases
        ) * np.dtype(np.float64).itemsize
        row_ratio, footprint_ratio = ratios[spec.group_id]
        group_selection = dict(selection_inputs)
        group_selection.update(
            {
                "fill_rate": round(padding_rate, 12),
                "row_size_ratio": round(row_ratio, 12),
                "footprint_size_ratio": round(footprint_ratio, 12),
            }
        )
        plans.append(
            GroupPlan(
                group_id=spec.group_id,
                strategy=INTER_GROUP_MERGE,
                row_blocks=1 if row_capacity else 0,
                feature_blocks=1 if feature_capacity else 0,
                block_rows=row_capacity,
                block_cols=feature_capacity,
                capacity_rows=row_capacity,
                capacity_features=feature_capacity,
                alias_capacity=alias_capacity,
                allocated_elements=allocated,
                padding_elements=padding_elements,
                alignment_padding_elements=alignment_padding,
                implicit_zero_elements=implicit_zero,
                padding_rate=padding_rate,
                alignment_padding_rate=alignment_rate,
                useful_ops=group_features.nnz * spec.aliases,
                padded_ops=padded_ops,
                estimated_bytes=estimated_bytes,
                row_size_ratio=row_ratio,
                footprint_size_ratio=footprint_ratio,
                rationale=rationale_builder(spec, len(specs), chunk_id),
                selection_inputs=group_selection,
                merge_chunk_id=chunk_id,
                merge_group_ids=chunk_group_ids,
                actual_block_shape=(
                    row_capacity,
                    feature_capacity,
                    alias_capacity,
                ),
                padding_cause=_padding_cause(
                    strategy=INTER_GROUP_MERGE,
                    implicit_zero_elements=implicit_zero,
                    alignment_padding_elements=alignment_padding,
                    allocated_elements=allocated,
                    merge_group_count=len(specs),
                ),
            )
        )
    return plans


def _ratio_context(
    specs: list[GroupSpec],
) -> tuple[dict[str, tuple[float, float]], int, int]:
    max_rows = max((spec.samples for spec in specs), default=0)
    max_footprint = max((spec.samples * spec.features for spec in specs), default=0)
    ratios: dict[str, tuple[float, float]] = {}
    for spec in specs:
        row_ratio = spec.samples / max_rows if max_rows else 0.0
        footprint = spec.samples * spec.features
        footprint_ratio = footprint / max_footprint if max_footprint else 0.0
        ratios[spec.group_id] = (row_ratio, footprint_ratio)
    return ratios, max_rows, max_footprint


def _force_plans(
    specs: list[GroupSpec],
    features: dict[str, SparseCSR],
    schedule: ScheduleConfig,
    strategy: str,
    ratios: dict[str, tuple[float, float]],
) -> list[GroupPlan]:
    if strategy not in ALL_STRATEGIES:
        raise ValueError(
            f"unknown strategy {strategy!r}; expected one of {ALL_STRATEGIES}"
        )
    if strategy in (INTRA_GROUP_BLOCK, WHOLE_GROUP_PAD):
        maker = _make_intra_plan if strategy == INTRA_GROUP_BLOCK else _make_whole_plan
        plans = [
            maker(
                spec=spec,
                features=features[spec.group_id],
                schedule=schedule,
                rationale=f"对比模式：强制使用{STRATEGY_LABELS[strategy]}",
                selection_inputs={
                    "mode": "forced",
                    "forced_strategy": strategy,
                },
                row_ratio=ratios[spec.group_id][0],
                footprint_ratio=ratios[spec.group_id][1],
            )
            for spec in specs
        ]
        return plans

    plans = []
    for start in range(0, len(specs), schedule.merge_max_groups):
        chunk = specs[start : start + schedule.merge_max_groups]
        if not chunk:
            continue
        chunk_id = f"forced-merge-{start // schedule.merge_max_groups:02d}"
        plans.extend(
            _make_merge_plans(
                chunk_id=chunk_id,
                specs=chunk,
                features=features,
                schedule=schedule,
                rationale_builder=lambda spec, count, cid: (
                    "对比模式：强制将 "
                    f"{count} 个组按组间合并执行（块对角权重，块 {cid}）"
                ),
                selection_inputs={
                    "mode": "forced",
                    "forced_strategy": strategy,
                    "merge_max_groups": schedule.merge_max_groups,
                },
                ratios=ratios,
            )
        )
    return plans


def plan_groups(
    dataset: Dataset,
    valid_group_ids: Iterable[str],
    schedule: ScheduleConfig,
    *,
    forced_strategy: str | None = None,
) -> list[GroupPlan]:
    """Create a deterministic plan table for valid groups only."""
    errors = schedule.validate()
    if errors:
        raise ValueError("; ".join(errors))
    valid_set = set(valid_group_ids)
    specs = [
        spec
        for spec in dataset.specs
        if spec.group_id in valid_set
        and dataset.features.get(spec.group_id) is not None
        and dataset.weights.get(spec.group_id) is not None
    ]
    features = {
        spec.group_id: dataset.features[spec.group_id]
        for spec in specs
        if dataset.features[spec.group_id] is not None
    }
    ratios, _max_rows, _max_footprint = _ratio_context(specs)
    if forced_strategy is not None:
        return _force_plans(
            specs, features, schedule, forced_strategy, ratios
        )
    if not specs:
        return []

    decisions: dict[str, str] = {}
    for spec in specs:
        group_features = features[spec.group_id]
        metrics = _common_group_metrics(spec, group_features, schedule)
        row_ratio, footprint_ratio = ratios[spec.group_id]
        fill_rate = metrics["padding_rate"]
        if spec.samples == 0:
            decisions[spec.group_id] = WHOLE_GROUP_PAD
        elif (
            spec.samples >= schedule.block_rows
            and fill_rate >= schedule.block_padding_threshold
        ):
            decisions[spec.group_id] = INTRA_GROUP_BLOCK
        elif (
            0 < spec.samples <= schedule.merge_max_rows
            and row_ratio <= schedule.merge_size_ratio_threshold
            and footprint_ratio <= schedule.merge_size_ratio_threshold
        ):
            decisions[spec.group_id] = INTER_GROUP_MERGE
        else:
            decisions[spec.group_id] = WHOLE_GROUP_PAD

    merge_specs = [
        spec for spec in specs if decisions[spec.group_id] == INTER_GROUP_MERGE
    ]
    if len(merge_specs) < 2:
        for spec in merge_specs:
            metrics = _common_group_metrics(
                spec, features[spec.group_id], schedule
            )
            if (
                spec.samples >= schedule.block_rows
                and metrics["padding_rate"]
                >= schedule.block_padding_threshold
            ):
                decisions[spec.group_id] = INTRA_GROUP_BLOCK
            else:
                decisions[spec.group_id] = WHOLE_GROUP_PAD
        merge_specs = []

    plans_by_id: dict[str, GroupPlan] = {}
    for spec in specs:
        strategy = decisions[spec.group_id]
        group_features = features[spec.group_id]
        metrics = _common_group_metrics(spec, group_features, schedule)
        row_ratio, footprint_ratio = ratios[spec.group_id]
        selection = {
            "mode": "adaptive",
            "fill_rate": round(metrics["padding_rate"], 12),
            "block_padding_threshold": schedule.block_padding_threshold,
            "row_size_ratio": round(row_ratio, 12),
            "footprint_size_ratio": round(footprint_ratio, 12),
            "merge_size_ratio_threshold": schedule.merge_size_ratio_threshold,
            "merge_max_rows": schedule.merge_max_rows,
            "block_rows": schedule.block_rows,
            "block_cols": schedule.block_cols,
            "alignment_padding_elements": metrics["alignment_padding_elements"],
            "implicit_zero_elements": metrics["implicit_zero_elements"],
        }
        if strategy == INTRA_GROUP_BLOCK:
            rationale = (
                f"填充率 {metrics['padding_rate']:.4f} >= 阈值 "
                f"{schedule.block_padding_threshold:.4f} 且样本数 "
                f"{spec.samples} >= 行块 {schedule.block_rows}："
                f"按 {schedule.block_rows}x{schedule.block_cols} 分块，"
                "按活跃特征块跳过零块"
            )
            plans_by_id[spec.group_id] = _make_intra_plan(
                spec=spec,
                features=group_features,
                schedule=schedule,
                rationale=rationale,
                selection_inputs=selection,
                row_ratio=row_ratio,
                footprint_ratio=footprint_ratio,
            )
        elif strategy == WHOLE_GROUP_PAD:
            if spec.samples == 0:
                rationale = "空组边界：样本数为 0，整组缓冲区与计算量均为 0"
            else:
                rationale = (
                    f"填充率 {metrics['padding_rate']:.4f} < 分块阈值 "
                    f"{schedule.block_padding_threshold:.4f}，且不满足小组合并条件："
                    f"整组对齐到 {metrics['row_capacity']}x"
                    f"{metrics['feature_capacity']} 后单次稠密乘"
                )
            plans_by_id[spec.group_id] = _make_whole_plan(
                spec=spec,
                features=group_features,
                schedule=schedule,
                rationale=rationale,
                selection_inputs=selection,
                row_ratio=row_ratio,
                footprint_ratio=footprint_ratio,
            )

    for chunk_index, start in enumerate(
        range(0, len(merge_specs), schedule.merge_max_groups)
    ):
        chunk = merge_specs[start : start + schedule.merge_max_groups]
        chunk_id = f"adaptive-merge-{chunk_index:02d}"
        chunk_ids = tuple(spec.group_id for spec in chunk)
        common_selection = {
            "mode": "adaptive",
            "block_padding_threshold": schedule.block_padding_threshold,
            "merge_size_ratio_threshold": schedule.merge_size_ratio_threshold,
            "merge_max_rows": schedule.merge_max_rows,
            "merge_max_groups": schedule.merge_max_groups,
            "merge_group_ids": list(chunk_ids),
        }

        def rationale_builder(spec, count, cid, _chunk=chunk):
            row_ratio, footprint_ratio = ratios[spec.group_id]
            return (
                f"样本数 {spec.samples} <= 合并行上限 "
                f"{schedule.merge_max_rows}，行尺寸比 {row_ratio:.4f} 与"
                f"足迹比 {footprint_ratio:.4f} 均 <= "
                f"{schedule.merge_size_ratio_threshold:.4f}："
                f"与同块 {count} 个小组按共同容量组间合并（块 {cid}）"
            )

        for plan in _make_merge_plans(
            chunk_id=chunk_id,
            specs=chunk,
            features=features,
            schedule=schedule,
            rationale_builder=rationale_builder,
            selection_inputs=common_selection,
            ratios=ratios,
        ):
            plans_by_id[plan.group_id] = plan

    return [plans_by_id[spec.group_id] for spec in specs]


def expected_block_count(spec: GroupSpec, schedule: ScheduleConfig) -> int:
    if spec.samples == 0 or spec.features == 0:
        return 0
    return math.ceil(spec.samples / schedule.block_rows) * math.ceil(
        spec.features / schedule.block_cols
    )
