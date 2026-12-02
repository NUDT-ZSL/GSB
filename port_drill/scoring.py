"""Reproducible plan scoring, action prioritisation and candidate selection."""

from __future__ import annotations

from typing import Any

from .drill import window_center


def _round(value: float, digits: int = 6) -> float:
    return round(float(value) + 0.0, digits)


def compute_impact_metrics(graph: Any, main_result: dict[str, Any], scoring_cfg: dict[str, Any]) -> dict[str, Any]:
    """Downtime span and weighted dependency-edge downstream reach."""
    coverage_cfg = scoring_cfg.get("coverage", {})
    grade_factor = {int(grade): float(factor) for grade, factor in coverage_cfg.get("grade_factor", {}).items()}

    interval_table = main_result["interval_table"]
    affected_services = [
        sid for sid in graph.service_order
        if interval_table.get(sid, {}).get("intervals")
    ]
    affected_set = set(affected_services)

    edge_numerator = 0.0
    edge_denominator = 0.0
    reachable_edges: list[str] = []
    for edge in graph.edges:
        downstream_grade = int(graph.services[edge["downstream"]].get("grade", 99))
        weight = float(edge.get("weight", 1.0)) * grade_factor.get(downstream_grade, 1.0)
        edge_denominator += weight
        if edge["downstream"] in affected_set:
            edge_numerator += weight
            reachable_edges.append(edge["id"])

    service_ratio = len(affected_services) / max(1, len(graph.service_order))
    edge_ratio = edge_numerator / edge_denominator if edge_denominator else 0.0
    service_weight = float(coverage_cfg.get("service_weight", 0.6))
    edge_weight = float(coverage_cfg.get("edge_weight", 0.4))
    coverage_score = min(1.0, service_weight * service_ratio + edge_weight * edge_ratio)

    downtime_cfg = scoring_cfg.get("downtime", {})
    reference_ticks = int(downtime_cfg.get("reference_ticks", 60))
    downtime_ticks = int(main_result["total_downtime_ticks"])
    downtime_score = max(0.0, 1.0 - downtime_ticks / reference_ticks)

    return {
        "downtime_ticks": downtime_ticks,
        "downtime_reference_ticks": reference_ticks,
        "downtime_score": _round(downtime_score),
        "affected_service_count": len(affected_services),
        "total_service_count": len(graph.service_order),
        "affected_services": affected_services,
        "service_coverage_ratio": _round(service_ratio),
        "weighted_edge_reach_ratio": _round(edge_ratio),
        "weighted_edge_numerator": _round(edge_numerator),
        "weighted_edge_denominator": _round(edge_denominator),
        "reachable_edges": reachable_edges,
        "coverage_score": _round(coverage_score),
    }


def score_group(
    group: dict[str, Any],
    drill_result: dict[str, Any],
    impact: dict[str, Any],
    plan: Any,
) -> dict[str, Any]:
    scoring_cfg = plan.scoring()
    weights = scoring_cfg["weights"]
    step_count = int(drill_result["step_count"])
    center_hits = int(drill_result["center_hits"])
    success_score = center_hits / step_count if step_count else 0.0

    downtime_component = float(impact["downtime_score"])
    coverage_component = float(impact["coverage_score"])
    success_component = float(success_score)
    total = (
        float(weights["downtime"]) * downtime_component
        + float(weights["coverage"]) * coverage_component
        + float(weights["switch_success"]) * success_component
    )

    raw_conflicts = drill_result["raw_conflicts"]
    conflict_counts: dict[str, int] = {}
    for conflict in raw_conflicts:
        conflict_counts[conflict["type"]] = conflict_counts.get(conflict["type"], 0) + 1

    return {
        "group_id": group["id"],
        "group_label": group.get("label", group["id"]),
        "strategy": group.get("strategy"),
        "weights": weights,
        "components": {
            "downtime": {
                "raw_value": impact["downtime_ticks"],
                "unit": "merged_span_ticks_total",
                "component_score": _round(downtime_component),
                "weighted_contribution": _round(float(weights["downtime"]) * downtime_component),
                "formula": scoring_cfg.get("downtime", {}).get("formula", ""),
            },
            "coverage": {
                "raw_value": {
                    "affected_services": impact["affected_service_count"],
                    "total_services": impact["total_service_count"],
                    "service_ratio": impact["service_coverage_ratio"],
                    "weighted_edge_reach_ratio": impact["weighted_edge_reach_ratio"],
                },
                "component_score": _round(coverage_component),
                "weighted_contribution": _round(float(weights["coverage"]) * coverage_component),
                "formula": scoring_cfg.get("coverage", {}).get("formula", ""),
            },
            "switch_success": {
                "raw_value": {"center_hits": center_hits, "step_count": step_count},
                "component_score": _round(success_component),
                "weighted_contribution": _round(float(weights["switch_success"]) * success_component),
                "formula": scoring_cfg.get("switch_success", {}).get("formula", ""),
            },
        },
        "total_score": _round(total, 4),
        "raw_conflict_count": len(raw_conflicts),
        "conflict_counts": conflict_counts,
        "residual_conflict_count": len(drill_result["residual_conflicts"]),
        "feasible": drill_result["feasible"],
    }


def build_action_priorities(
    graph: Any,
    main_result: dict[str, Any],
    recommended_drill: dict[str, Any] | None,
    plan: Any,
) -> list[dict[str, Any]]:
    scoring_cfg = plan.scoring()
    grade_factor = {int(grade): float(factor) for grade, factor in
                     scoring_cfg.get("coverage", {}).get("grade_factor", {}).items()}
    priority_cfg = scoring_cfg.get("priority", {})
    interval_table = main_result["interval_table"]

    anchor_time_by_service: dict[str, int] = {}
    if recommended_drill is not None:
        for entry in recommended_drill["timeline"]:
            if entry.get("phase") == "inject" and entry["service"] not in anchor_time_by_service:
                anchor_time_by_service[entry["service"]] = entry["scheduled_time"]
        for entry in recommended_drill["timeline"]:
            anchor_time_by_service.setdefault(entry["service"], entry["scheduled_time"])

    actions = []
    for sid in graph.service_order:
        service = graph.services[sid]
        row = interval_table.get(sid, {})
        span = int(row.get("total_span_ticks", 0))
        grade = int(service.get("grade", 99))
        downstream_count = sum(1 for edge in graph.edges if edge["upstream"] == sid)
        factor = grade_factor.get(grade, 1.0)
        priority = factor * (1 + span) * (1 + downstream_count)
        window = graph.window_of(sid)
        planned_time = anchor_time_by_service.get(
            sid, window_center(window) if window else None
        )
        actions.append(
            {
                "action_id": f"ACT-{sid.upper()}",
                "service": sid,
                "service_name": service.get("name", sid),
                "region": service.get("region"),
                "region_name": graph.regions.get(service.get("region"), {}).get("name", service.get("region")),
                "owner_team": service.get("owner_team", ""),
                "business_grade": grade,
                "criticality": service.get("criticality"),
                "merged_outage_span_ticks": span,
                "downstream_edge_count": downstream_count,
                "grade_factor": factor,
                "priority_score": _round(priority, 4),
                "window": [window["start"], window["end"]] if window else None,
                "planned_switch_time": planned_time,
                "action": f"在窗口内对 {service.get('name', sid)} 执行故障注入与切换验证",
                "priority_formula": priority_cfg.get("formula", ""),
            }
        )

    actions.sort(
        key=lambda action: (
            -float(action["priority_score"]),
            int(action["business_grade"]),
            str(action["service"]),
        )
    )
    for rank, action in enumerate(actions, start=1):
        action["priority_rank"] = rank
    return actions


def compare_candidates(score_results: list[dict[str, Any]],
                       drill_results: list[dict[str, Any]],
                       plan: Any) -> dict[str, Any]:
    by_id = {score["group_id"]: score for score in score_results}
    ids = [group["id"] for group in plan.candidate_groups]
    alpha_id, beta_id = ids[0], ids[1]
    alpha, beta = by_id[alpha_id], by_id[beta_id]

    def component(score: dict[str, Any], name: str) -> float:
        return float(score["components"][name]["component_score"])

    delta = {
        "total_score": _round(alpha["total_score"] - beta["total_score"], 4),
        "downtime_component": _round(
            component(alpha, "downtime") - component(beta, "downtime"), 6
        ),
        "coverage_component": _round(
            component(alpha, "coverage") - component(beta, "coverage"), 6
        ),
        "switch_success_component": _round(
            component(alpha, "switch_success") - component(beta, "switch_success"), 6
        ),
        "switch_success_ratio": {
            alpha_id: alpha["components"]["switch_success"]["raw_value"],
            beta_id: beta["components"]["switch_success"]["raw_value"],
        },
        "downtime_ticks": {
            alpha_id: alpha["components"]["downtime"]["raw_value"],
            beta_id: beta["components"]["downtime"]["raw_value"],
        },
        "coverage_raw": {
            alpha_id: alpha["components"]["coverage"]["raw_value"],
            beta_id: beta["components"]["coverage"]["raw_value"],
        },
    }

    tie_break = plan.scoring().get("group_tie_break", ["total_score_desc", "group_id_asc"])
    ranked = sorted(
        score_results,
        key=lambda score: (
            -float(score["total_score"]),
            -float(score["components"]["switch_success"]["component_score"]),
            str(score["group_id"]),
        ),
    )
    recommended = ranked[0]["group_id"]
    winner = by_id[recommended]
    loser = next(score for score in score_results if score["group_id"] != recommended)

    difference_details = [
        {
            "component": "downtime",
            "alpha_value": alpha["components"]["downtime"]["component_score"],
            "beta_value": beta["components"]["downtime"]["component_score"],
            "delta_alpha_minus_beta": delta["downtime_component"],
            "explanation": (
                f"两组候选共用同一次缆绳事件推演的合并区间，停摆总跨度均为 "
                f"{delta['downtime_ticks'][alpha_id]} 个逻辑时刻，"
                f"停摆得分差值为 {delta['downtime_component']:+.4f}"
            ),
        },
        {
            "component": "coverage",
            "alpha_value": alpha["components"]["coverage"]["component_score"],
            "beta_value": beta["components"]["coverage"]["component_score"],
            "delta_alpha_minus_beta": delta["coverage_component"],
            "explanation": (
                f"影响范围来自同一依赖推演：受影响服务 "
                f"{alpha['components']['coverage']['raw_value']['affected_services']}/"
                f"{alpha['components']['coverage']['raw_value']['total_services']}，"
                f"加权边波及率 {alpha['components']['coverage']['raw_value']['weighted_edge_reach_ratio']}；"
                f"覆盖得分差值为 {delta['coverage_component']:+.4f}"
            ),
        },
        {
            "component": "switch_success",
            "alpha_value": alpha["components"]["switch_success"]["component_score"],
            "beta_value": beta["components"]["switch_success"]["component_score"],
            "delta_alpha_minus_beta": delta["switch_success_component"],
            "explanation": (
                f"窗口中心命中：{alpha_id} "
                f"{alpha['components']['switch_success']['raw_value']['center_hits']}/"
                f"{alpha['components']['switch_success']['raw_value']['step_count']} "
                f"={alpha['components']['switch_success']['component_score']:.3f}；"
                f"{beta_id} "
                f"{beta['components']['switch_success']['raw_value']['center_hits']}/"
                f"{beta['components']['switch_success']['raw_value']['step_count']} "
                f"={beta['components']['switch_success']['component_score']:.3f}；"
                f"成功率差值 {delta['switch_success_component']:+.3f}，"
                f"按权重 0.30 折算总分差 "
                f"{_round(0.30 * delta['switch_success_component'], 4):+.4f}"
            ),
        },
    ]

    alpha_drill = next(item for item in drill_results if item["group_id"] == alpha_id)
    beta_drill = next(item for item in drill_results if item["group_id"] == beta_id)
    recommendation_reason = (
        f"推荐执行 {recommended}（{winner['group_label']}）：总分 {winner['total_score']:.4f} "
        f"高于 {loser['group_id']} 的 {loser['total_score']:.4f}，"
        f"差值 {_round(winner['total_score'] - loser['total_score'], 4):+.4f}；"
        f"三项构成差值为 停摆 {delta['downtime_component']:+.4f}、"
        f"影响范围 {delta['coverage_component']:+.4f}、"
        f"切换成功率 {delta['switch_success_component']:+.3f}"
        f"（权重折算 {_round(float(plan.scoring()['weights']['switch_success']) * delta['switch_success_component'], 4):+.4f}）。"
        f"两组求解后残余冲突均为 0；{recommended} 的原始冲突 "
        f"{winner['raw_conflict_count']} 项、调整步骤 {len(next(d for d in drill_results if d['group_id']==recommended)['adjustments'])} 个。"
    )

    return {
        "group_order": [alpha_id, beta_id],
        "scores_ranked": ranked,
        "delta_alpha_minus_beta": delta,
        "difference_details": difference_details,
        "recommended_group": recommended,
        "tie_break_rule": tie_break,
        "recommendation_reason": recommendation_reason,
        "group_summary": {
            alpha_id: {
                "label": alpha["group_label"],
                "total_score": alpha["total_score"],
                "raw_conflicts": alpha["raw_conflict_count"],
                "residual_conflicts": alpha["residual_conflict_count"],
                "center_hits": alpha_drill["center_hits"],
                "steps": alpha_drill["step_count"],
                "adjustments": len(alpha_drill["adjustments"]),
                "target_services": sorted({step["service"] for step in alpha_drill["timeline"]}),
            },
            beta_id: {
                "label": beta["group_label"],
                "total_score": beta["total_score"],
                "raw_conflicts": beta["raw_conflict_count"],
                "residual_conflicts": beta["residual_conflict_count"],
                "center_hits": beta_drill["center_hits"],
                "steps": beta_drill["step_count"],
                "adjustments": len(beta_drill["adjustments"]),
                "target_services": sorted({step["service"] for step in beta_drill["timeline"]}),
            },
        },
    }
