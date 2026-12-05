"""Merge intervals by link and produce reproducible maintenance priorities."""

from __future__ import annotations
from typing import Any

from .metrics import GRADE_RANK


def _priority_for_score(score: float, bands: list[dict[str, Any]]) -> dict[str, Any]:
    for band in sorted(bands, key=lambda item: -float(item["min_score"])):
        if score >= float(band["min_score"]):
            return {"priority": band["priority"], "priority_band_min_score": float(band["min_score"])}
    return {"priority": bands[-1]["priority"], "priority_band_min_score": float(bands[-1]["min_score"])}


def _factor_contributions(factors: dict[str, float], weights: dict[str, float]) -> dict[str, float]:
    return {
        name: round(100.0 * float(weights[name]) * factors[name], 1)
        for name in ("severity", "duration", "recurrence", "direction_asymmetry")
    }


def build_maintenance_decisions(
    intervals: list[dict[str, Any]],
    windows: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    rules = config["maintenance_rules"]
    weights = rules["rank_weights"]
    link_names = {
        link["link_id"]: link.get("link_name", link["link_id"])
        for link in config["generator"]["links"]
    }
    window_by_id = {window["window_id"]: window for window in windows}
    intervals_by_link: dict[str, list[dict[str, Any]]] = {}
    for interval in intervals:
        intervals_by_link.setdefault(interval["link_id"], []).append(interval)

    actions: list[dict[str, Any]] = []
    for link_id in sorted(intervals_by_link):
        link_intervals = sorted(
            intervals_by_link[link_id], key=lambda item: item["start_cycle_index"]
        )
        link_code = link_id.split("-")[-1]

        worst_rank = max(GRADE_RANK[interval["worst_grade"]] for interval in link_intervals)
        total_window_count = sum(int(interval["window_count"]) for interval in link_intervals)
        interrupted_window_count = sum(
            sum(
                1
                for window_id in interval["window_ids"]
                if window_by_id.get(window_id, {}).get("grade") == "interrupted"
            )
            for interval in link_intervals
        )
        severity_factor = round(
            0.60 * (worst_rank / 2.0)
            + 0.40 * (interrupted_window_count / max(total_window_count, 1)),
            4,
        )

        total_duration_cycles = sum(int(interval["duration_cycles"]) for interval in link_intervals)
        duration_target = float(rules["duration_target_cycles"])
        duration_factor = round(min(total_duration_cycles / duration_target, 1.0), 4)

        max_score_margin = max(
            float(interval["evidence"]["direction_scores"]["margin"]) for interval in link_intervals
        )
        has_bidirectional_interval = any(
            interval["attribution_type"] == "bidirectional_common_cause"
            for interval in link_intervals
        )
        direction_scope_factor = 1.0 if has_bidirectional_interval else 0.5
        direction_margin_factor = round(min(max_score_margin / 100.0, 1.0), 4)
        direction_asymmetry_factor = round(
            0.60 * direction_scope_factor + 0.40 * direction_margin_factor,
            4,
        )

        all_segments = [
            segment
            for interval in link_intervals
            for segment in interval["evidence"]["segments"]
        ]
        max_same_link_occurrence = max(
            (int(segment.get("same_link_occurrence_count") or 1) for segment in all_segments),
            default=1,
        )
        periodic_pattern = any(bool(segment.get("periodic_pattern_expected")) for segment in all_segments)
        recurrence_factor = round(
            0.35 * min(max_same_link_occurrence / 2.0, 1.0)
            + 0.35 * (1.0 if periodic_pattern else 0.0)
            + 0.30 * min(len(link_intervals) / 2.0, 1.0),
            4,
        )

        factors = {
            "severity": severity_factor,
            "duration": duration_factor,
            "recurrence": recurrence_factor,
            "direction_asymmetry": direction_asymmetry_factor,
        }
        contributions = _factor_contributions(factors, weights)
        priority_score = round(sum(contributions.values()), 1)
        priority_info = _priority_for_score(priority_score, rules["priority_bands"])

        task_groups: dict[str, dict[str, Any]] = {}
        for interval in link_intervals:
            attribution = interval["attribution_type"]
            group = task_groups.setdefault(
                attribution,
                {
                    "task_key": attribution,
                    "action": rules["task_templates"].get(
                        attribution, rules["task_templates"]["undetermined"]
                    ),
                    "merged_interval_ids": [],
                    "affected_cycle_ranges": [],
                    "evidence_scores": [],
                    "segments": [],
                },
            )
            group["merged_interval_ids"].append(interval["interval_id"])
            group["affected_cycle_ranges"].append(
                {
                    "start_cycle_id": interval["start_cycle_id"],
                    "end_cycle_id": interval["end_cycle_id"],
                    "start_cycle_index": interval["start_cycle_index"],
                    "end_cycle_index": interval["end_cycle_index"],
                    "duration_minutes": interval["duration_minutes"],
                }
            )
            group["evidence_scores"].append(interval["evidence"]["direction_scores"])
            for segment in interval["evidence"]["segments"]:
                if segment["segment_id"] not in {item["segment_id"] for item in group["segments"]}:
                    group["segments"].append(segment)

        action_items = []
        for task_index, (attribution, group) in enumerate(
            sorted(
                task_groups.items(),
                key=lambda item: max(
                    GRADE_RANK[interval["worst_grade"]]
                    for interval in link_intervals
                    if interval["interval_id"] in item[1]["merged_interval_ids"]
                ),
                reverse=True,
            ),
            start=1,
        ):
            related = [
                interval
                for interval in link_intervals
                if interval["interval_id"] in group["merged_interval_ids"]
            ]
            related.sort(key=lambda item: (-GRADE_RANK[item["worst_grade"]], item["start_cycle_index"]))
            action_items.append(
                {
                    "task_id": f"TASK-{link_code}-{task_index:02d}",
                    "task_key": attribution,
                    "attribution_label": next(
                        interval["attribution_label"] for interval in related
                    ),
                    "recommended_action": group["action"],
                    "merged_interval_ids": group["merged_interval_ids"],
                    "affected_cycle_ranges": group["affected_cycle_ranges"],
                    "direction_evidence": group["evidence_scores"],
                    "operational_segments": [
                        {
                            "segment_id": segment["segment_id"],
                            "label": segment["label"],
                            "segment_key": segment["segment_key"],
                            "same_link_occurrence_count": segment.get("same_link_occurrence_count"),
                            "periodic_pattern_expected": segment.get("periodic_pattern_expected"),
                        }
                        for segment in sorted(group["segments"], key=lambda item: item["segment_id"])
                    ],
                    "execution_order": task_index,
                }
            )

        attribution_counts: dict[str, int] = {}
        for interval in link_intervals:
            attribution_counts[interval["attribution_type"]] = (
                attribution_counts.get(interval["attribution_type"], 0) + 1
            )

        actions.append(
            {
                "action_id": f"MA-{link_id}",
                "link_id": link_id,
                "link_name": link_names.get(link_id, link_id),
                "title": (
                    f"{link_names.get(link_id, link_id)}：合并处置 {len(link_intervals)} 个劣化区间"
                ),
                "priority": priority_info["priority"],
                "priority_score": priority_score,
                "priority_band_min_score": priority_info["priority_band_min_score"],
                "merged_interval_ids": [interval["interval_id"] for interval in link_intervals],
                "attribution_counts": attribution_counts,
                "summary": (
                    f"同一链路 {len(link_intervals)} 处连续劣化已合并为一条维护动作；"
                    f"归因分布 {attribution_counts}；累计影响 {total_duration_cycles} 个周期"
                ),
                "action_items": action_items,
                "verification_steps": [
                    "使用相同配置与最新本机样本重跑 `python main.py run`，确认受影响窗口 grade 恢复 normal",
                    "通过 `python main.py query-cycle --link "
                    f"{link_id} --cycle <周期>` 复核原劣化周期不再返回区间归因",
                    "现场修复后保留船侧/岸侧双向探测与缆绳作业时段记录，再次执行回归核对",
                ],
                "ranking_basis": {
                    "weights": weights,
                    "factor_values": factors,
                    "factor_contributions": contributions,
                    "raw_evidence": {
                        "interval_count": len(link_intervals),
                        "worst_grade": max(link_intervals, key=lambda item: GRADE_RANK[item["worst_grade"]])[
                            "worst_grade"
                        ],
                        "total_window_count": total_window_count,
                        "interrupted_window_count": interrupted_window_count,
                        "total_duration_cycles": total_duration_cycles,
                        "duration_target_cycles": duration_target,
                        "max_direction_score_margin": max_score_margin,
                        "direction_scope_factor": direction_scope_factor,
                        "direction_margin_factor": direction_margin_factor,
                        "max_same_link_segment_occurrence_count": max_same_link_occurrence,
                        "periodic_pattern_expected": periodic_pattern,
                    },
                    "comparison_notes": [
                        "严重度按最高分级与中断窗口占比计算",
                        "持续时长按各合并区间覆盖周期数求和，并以配置目标周期归一化",
                        "方向维度综合影响范围（单方向0.5/双向共因1.0）与上行/下行评分最大差值归一化",
                        "复发依据按同链路同类作业段出现次数、潮汐/缆绳周期模式与合并区间数计算",
                    ],
                },
            }
        )

    actions.sort(key=lambda action: (-float(action["priority_score"]), action["link_id"]))
    for rank, action in enumerate(actions, start=1):
        action["rank"] = rank
        previous = actions[rank - 2] if rank >= 2 else None
        following = actions[rank] if rank < len(actions) else None
        action["ranking_comparison"] = {
            "rank_rule": "priority_score 降序；同分按 link_id 升序，保证可复现",
            "score_gap_to_previous": (
                round(action["priority_score"] - previous["priority_score"], 1) if previous else None
            ),
            "score_gap_to_next": (
                round(action["priority_score"] - following["priority_score"], 1) if following else None
            ),
            "ordered_after": previous["action_id"] if previous else None,
            "ordered_before": following["action_id"] if following else None,
        }

    return {
        "ranking_method": "按严重度、持续时长、复发可能性与方向差异的加权得分降序；同链路区间已合并",
        "actions": actions,
    }
