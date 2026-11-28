"""逐束容差判定、整体轮廓度量与按发丝分摊的差异归因。"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

from .geometry import (
    contour_metrics,
    maximum_point_offset_mm,
    area_difference_mm2,
    without_strand,
)
from .models import Project, Strand, TargetHairdo, TargetStrand

# 贡献份额严格大于该阈值才进入归因候选；0 表示保留所有正贡献。
ATTRIBUTION_THRESHOLD = 0
# 把毫米点偏移折算到平方毫米量纲，形成单标量贡献份额。
OFFSET_WEIGHT = 100


def dimension_bounds(target_value: int, tolerance: int) -> List[int]:
    """返回 ``[下界, 上界]`` 闭区间。"""

    return [target_value - tolerance, target_value + tolerance]


def evaluate_strand(
    strand: Strand, target: TargetStrand
) -> Dict[str, Any]:
    """核对长度、卷曲半径与逐通道颜色，三维度同时满足才算达标。"""

    length_bounds = dimension_bounds(target.length_mm, target.length_tolerance_mm)
    radius_bounds = dimension_bounds(
        target.curl_radius_mm, target.radius_tolerance_mm
    )
    color_bounds = [
        dimension_bounds(channel, tolerance)
        for channel, tolerance in zip(target.color, target.color_tolerance)
    ]

    length_ok = length_bounds[0] <= strand.length_mm <= length_bounds[1]
    radius_ok = radius_bounds[0] <= strand.curl_radius_mm <= radius_bounds[1]
    color_channel_ok = [
        bounds[0] <= actual <= bounds[1]
        for actual, bounds in zip(strand.color, color_bounds)
    ]
    color_ok = all(color_channel_ok)
    passed = length_ok and radius_ok and color_ok

    return {
        "strand_id": strand.id,
        "name": strand.name,
        "passed": passed,
        "dimensions": {
            "length_mm": {
                "actual": strand.length_mm,
                "target": target.length_mm,
                "lower_bound": length_bounds[0],
                "upper_bound": length_bounds[1],
                "passed": length_ok,
            },
            "curl_radius_mm": {
                "actual": strand.curl_radius_mm,
                "target": target.curl_radius_mm,
                "lower_bound": radius_bounds[0],
                "upper_bound": radius_bounds[1],
                "passed": radius_ok,
            },
            "color": {
                "actual": list(strand.color),
                "target": list(target.color),
                "lower_bound": [bounds[0] for bounds in color_bounds],
                "upper_bound": [bounds[1] for bounds in color_bounds],
                "channel_passed": color_channel_ok,
                "passed": color_ok,
            },
        },
    }


def evaluate_all_strands(
    strands: Sequence[Strand], target: TargetHairdo
) -> List[Dict[str, Any]]:
    """按发丝标识稳定顺序输出逐束判定。"""

    target_by_id = {item.strand_id: item for item in target.strands}
    return [
        evaluate_strand(strand, target_by_id[strand.id])
        for strand in sorted(strands, key=lambda item: item.id)
    ]


def score(area_diff: int, max_offset: float) -> int:
    """把两项轮廓度量折算为单个可比较的整数差异分。"""

    return int(area_diff) + OFFSET_WEIGHT * int(round(float(max_offset) * 100)) // 100


def target_strands_for_geometry(project: Project) -> List[Strand]:
    """用目标值构造与当前发丝同标识、同锚点/层次的几何替身。"""

    static_by_id = {strand.id: strand for strand in project.strands}
    result: List[Strand] = []
    for target in sorted(project.target.strands, key=lambda item: item.strand_id):
        static = static_by_id[target.strand_id]
        result.append(
            Strand(
                id=static.id,
                name=static.name,
                length_mm=target.length_mm,
                curl_radius_mm=target.curl_radius_mm,
                color=list(target.color),
                root_anchor=list(static.root_anchor),
                layer_order=static.layer_order,
            )
        )
    return result


def overall_contour(
    project: Project, current_strands: Sequence[Strand]
) -> Dict[str, Any]:
    """计算整体轮廓差异，并依据目标容差给出整体是否达标。"""

    target_geometry = target_strands_for_geometry(project)
    metrics = contour_metrics(current_strands, target_geometry)
    area_diff = int(metrics["area_difference_mm2"])
    max_offset = float(metrics["max_point_offset_mm"])
    area_ok = area_diff <= project.target.area_tolerance_mm2
    offset_ok = max_offset <= project.target.offset_tolerance_mm

    return {
        "area_difference_mm2": area_diff,
        "max_point_offset_mm": max_offset,
        "area_tolerance_mm2": project.target.area_tolerance_mm2,
        "offset_tolerance_mm": project.target.offset_tolerance_mm,
        "area_within_tolerance": area_ok,
        "offset_within_tolerance": offset_ok,
        "contour_score": score(area_diff, max_offset),
        "current_contour": metrics["current_contour"],
        "target_contour": metrics["target_contour"],
    }


def _leave_one_out_scores(
    project: Project, current_strands: Sequence[Strand]
) -> Dict[str, Dict[str, Any]]:
    """移除单束发丝后重新计算轮廓差异分。"""

    target_geometry = target_strands_for_geometry(project)
    target_by_id = {strand.id: strand for strand in target_geometry}
    result: Dict[str, Dict[str, Any]] = {}
    for strand in current_strands:
        remaining = without_strand(current_strands, strand.id)
        remaining_target = without_strand(target_geometry, strand.id)
        area_diff = area_difference_mm2(remaining, remaining_target)
        max_offset = maximum_point_offset_mm(remaining, remaining_target)
        result[strand.id] = {
            "area_difference_mm2": area_diff,
            "max_point_offset_mm": max_offset,
            "contour_score": score(area_diff, max_offset),
            "target_strand_present": strand.id in target_by_id,
        }
    return result


def _reason_text(
    strand_name: str,
    strand_id: str,
    evaluation: Dict[str, Any],
    contribution: int,
) -> str:
    """结合未达标维度生成必须引用实际值与目标值的可读说明。"""

    dimensions = evaluation["dimensions"]
    reasons: List[str] = []
    if not dimensions["length_mm"]["passed"]:
        actual = dimensions["length_mm"]["actual"]
        target = dimensions["length_mm"]["target"]
        relation = "过短" if actual < target else "过长"
        reasons.append(f"{strand_name}长度{relation}：实际 {actual}mm，目标 {target}mm")
    if not dimensions["curl_radius_mm"]["passed"]:
        actual = dimensions["curl_radius_mm"]["actual"]
        target = dimensions["curl_radius_mm"]["target"]
        relation = "卷曲不足" if actual < target else "卷曲过度"
        reasons.append(
            f"{strand_name}{relation}：实际卷曲半径 {actual}mm，目标 {target}mm"
        )
    if not dimensions["color"]["passed"]:
        actual = dimensions["color"]["actual"]
        target = dimensions["color"]["target"]
        reasons.append(f"{strand_name}染色区域偏离：实际颜色 {actual}，目标颜色 {target}")
    if not reasons:
        reasons.append(
            f"{strand_name}（{strand_id}）三维度均在容差内，"
            f"但仍产生轮廓贡献分 {contribution}"
        )
    return "；".join(reasons)


def attribute_differences(
    project: Project,
    current_strands: Sequence[Strand],
    evaluations: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """按留一消融计算贡献份额，筛选候选并生成归因说明。"""

    baseline = overall_contour(project, current_strands)
    baseline_score = int(baseline["contour_score"])
    leave_one_out = _leave_one_out_scores(project, current_strands)
    evaluation_by_id = {item["strand_id"]: item for item in evaluations}
    strand_by_id = {strand.id: strand for strand in current_strands}

    contributions: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    for strand in sorted(current_strands, key=lambda item: item.id):
        ablation = leave_one_out[strand.id]
        contribution = baseline_score - int(ablation["contour_score"])
        entry = {
            "strand_id": strand.id,
            "name": strand.name,
            "baseline_score": baseline_score,
            "score_without_strand": ablation["contour_score"],
            "contribution": contribution,
            "area_difference_without_strand_mm2": ablation["area_difference_mm2"],
            "max_offset_without_strand_mm": ablation["max_point_offset_mm"],
            "is_candidate": contribution > ATTRIBUTION_THRESHOLD,
        }
        contributions.append(entry)
        if entry["is_candidate"]:
            evaluation = evaluation_by_id[strand.id]
            failed_dimensions = [
                name
                for name, detail in evaluation["dimensions"].items()
                if not detail["passed"]
            ]
            candidates.append(
                {
                    "strand_id": strand.id,
                    "name": strand.name,
                    "contribution": contribution,
                    "failed_dimensions": failed_dimensions,
                    "explanation": _reason_text(
                        strand.name, strand.id, evaluation, contribution
                    ),
                }
            )

    return {
        "threshold": ATTRIBUTION_THRESHOLD,
        "baseline_contour_score": baseline_score,
        "contributions": contributions,
        "candidates": candidates,
    }


def full_evaluation(
    project: Project, current_strands: Sequence[Strand]
) -> Dict[str, Any]:
    """一次输出逐束判定、整体轮廓与归因，供快照与 CLI 复用。"""

    evaluations = evaluate_all_strands(current_strands, project.target)
    passed_ids = [item["strand_id"] for item in evaluations if item["passed"]]
    failed_items = [item for item in evaluations if not item["passed"]]
    contour = overall_contour(project, current_strands)
    attribution = attribute_differences(project, current_strands, evaluations)
    return {
        "strand_checks": evaluations,
        "passed_strand_ids": passed_ids,
        "failed_strand_items": failed_items,
        "all_strands_passed": not failed_items,
        "contour": contour,
        "attribution": attribution,
    }


class IncrementalEvaluator:
    """撤销/重做路径上的逐束判定缓存。

    每条造型指令只影响一束发丝，因此相邻快照之间只有该束的逐束判定
    需要重算；其余发丝状态键不变，直接复用上一份已提交判定。整体轮廓
    与归因依赖全部可见发丝，仍在增量路径上统一重算一次。
    """

    def __init__(self, project: Project) -> None:
        self.project = project
        self._cache: Dict[str, tuple] = {}

    def evaluate(
        self,
        current_strands: Sequence[Strand],
        changed_strand_ids: Sequence[str],
    ) -> Dict[str, Any]:
        target_by_id = {
            item.strand_id: item for item in self.project.target.strands
        }
        changed = set(changed_strand_ids)
        evaluations: List[Dict[str, Any]] = []
        recomputed: List[str] = []
        reused: List[str] = []

        for strand in sorted(current_strands, key=lambda item: item.id):
            state_key = strand.to_dict()
            cached = self._cache.get(strand.id)
            if strand.id in changed or cached is None or cached[0] != state_key:
                check = evaluate_strand(strand, target_by_id[strand.id])
                self._cache[strand.id] = (state_key, check)
                recomputed.append(strand.id)
            else:
                check = cached[1]
                reused.append(strand.id)
            evaluations.append(check)

        passed_ids = [item["strand_id"] for item in evaluations if item["passed"]]
        failed_items = [item for item in evaluations if not item["passed"]]
        contour = overall_contour(self.project, current_strands)
        attribution = attribute_differences(
            self.project, current_strands, evaluations
        )
        return {
            "strand_checks": evaluations,
            "passed_strand_ids": passed_ids,
            "failed_strand_items": failed_items,
            "all_strands_passed": not failed_items,
            "contour": contour,
            "attribution": attribution,
            "recomputed_strand_ids": recomputed,
            "reused_strand_ids": reused,
        }
