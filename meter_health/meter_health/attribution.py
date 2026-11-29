"""超限缺口的链路环节归因（业务要求 4）。

归因依据：
1. 缺口内每个未成功上报时刻，读取终端、集中器、主站通道的整型健康分；
2. 健康分 <= 策略 unhealthy_score_max 判定为不健康，统计各环节不健康占比（千分比）；
3. 结合链路依赖边（segment -> upstream）标记根因环节：上游不健康会连带下游
   不可达，没有不健康上游的嫌疑环节记为根因；
4. 所有不健康环节都作为候选，按不健康占比用最大余数法归一到置信度和为 1000；
   仅一个候选时置信度 1000；没有任何不健康采样时不强行归因，
   三个环节等权列为候选。
"""
from __future__ import annotations

from typing import Any

from .common import SEGMENTS, largest_remainder
from .model import NormalizedModel, Policy


def _health_lookup(model: NormalizedModel) -> dict[tuple[str, int, str], int]:
    return {
        (sample.meter_id, sample.tick, sample.segment): sample.score
        for sample in model.health
    }


def _upstream_map(policy: Policy) -> dict[str, str]:
    return {edge["segment"]: edge["upstream"] for edge in policy.edges}


def _dependency_path(segment: str, upstream: dict[str, str]) -> list[dict[str, str]]:
    """从终端侧沿依赖边走到候选根因环节的链路说明。"""
    path: list[dict[str, str]] = []
    current = segment
    seen = {current}
    while current in upstream:
        parent = upstream[current]
        path.append({"segment": current, "upstream": parent})
        current = parent
        if current in seen:
            break
        seen.add(current)
    return path


def attribute_gap(
    gap: dict[str, Any],
    model: NormalizedModel,
    policy: Policy,
    health_index: dict[tuple[str, int, str], int],
    upstream: dict[str, str],
) -> dict[str, Any]:
    meter = model.meters[gap["meter_id"]]
    ticks = list(range(gap["tick_start"], gap["tick_end"], meter.period))
    threshold = policy.unhealthy_score_max

    segment_stats: dict[str, dict[str, Any]] = {}
    for segment in SEGMENTS:
        bad_ticks: list[int] = []
        missing_ticks: list[int] = []
        for tick in ticks:
            key = (gap["meter_id"], tick, segment)
            if key not in health_index:
                missing_ticks.append(tick)
            elif health_index[key] <= threshold:
                bad_ticks.append(tick)
        observed = len(ticks) - len(missing_ticks)
        bad_ratio = (
            len(bad_ticks) * 1000 // observed if observed > 0 else 0
        )
        segment_stats[segment] = {
            "segment": segment,
            "observed_ticks": observed,
            "sample_missing_ticks": missing_ticks,
            "unhealthy_ticks": bad_ticks,
            "unhealthy_permille": bad_ratio,
            "is_suspect": len(bad_ticks) > 0,
        }

    suspects = [segment for segment in SEGMENTS if segment_stats[segment]["is_suspect"]]
    roots = {
        segment
        for segment in suspects
        if upstream.get(segment) not in suspects
    }

    unique = len(suspects) == 1
    if suspects:
        candidates = suspects
        weights = [segment_stats[segment]["unhealthy_permille"] for segment in suspects]
        basis_mode = "unhealthy"
    else:
        candidates = list(SEGMENTS)
        weights = [1] * len(SEGMENTS)
        basis_mode = "no_unhealthy_sample"

    confidences = largest_remainder(weights, 1000)
    candidate_entries = []
    for segment, confidence in zip(candidates, confidences):
        stats = segment_stats[segment]
        if basis_mode == "no_unhealthy_sample":
            basis = (
                "缺口内各环节均无不健康采样，无法唯一归因，按等权候选输出"
            )
        elif segment in roots:
            basis = (
                f"缺口 {len(ticks)} 个采样时刻中环节 {segment} 有 "
                f"{len(stats['unhealthy_ticks'])} 个时刻健康分 <= {threshold}，"
                f"不健康占比 {stats['unhealthy_permille']}‰，"
                f"其声明上游无更靠根的不健康环节，判定为根因环节"
            )
        else:
            basis = (
                f"缺口 {len(ticks)} 个采样时刻中环节 {segment} 有 "
                f"{len(stats['unhealthy_ticks'])} 个时刻健康分 <= {threshold}，"
                f"不健康占比 {stats['unhealthy_permille']}‰，"
                f"可能受依赖链上游环节连带影响"
            )
        candidate_entries.append(
            {
                "segment": segment,
                "confidence_permille": confidence,
                "basis": basis,
                "is_root": segment in roots,
                "unhealthy_ticks": stats["unhealthy_ticks"],
                "unhealthy_permille": stats["unhealthy_permille"],
                "dependency_path": _dependency_path(segment, upstream),
            }
        )

    candidate_entries.sort(key=lambda item: (-item["confidence_permille"], item["segment"]))
    return {
        "gap_id": gap["gap_id"],
        "meter_id": gap["meter_id"],
        "tick_start": gap["tick_start"],
        "tick_end": gap["tick_end"],
        "unique_attribution": unique and basis_mode == "unhealthy",
        "attributed_segment": candidate_entries[0]["segment"]
        if unique and basis_mode == "unhealthy"
        else None,
        "candidates": candidate_entries,
        "segment_health": [segment_stats[segment] for segment in SEGMENTS],
        "edges_used": [dict(edge) for edge in policy.edges],
    }


def attribute_all(
    gaps: list[dict[str, Any]],
    model: NormalizedModel,
    policy: Policy,
) -> list[dict[str, Any]]:
    health_index = _health_lookup(model)
    upstream = _upstream_map(policy)
    return [
        attribute_gap(gap, model, policy, health_index, upstream)
        for gap in gaps
    ]
