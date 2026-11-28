"""Plan comparison, root-cause scoring, and executable action selection."""

from __future__ import annotations

from typing import Any

from .engine import simulate


ACTION_LABELS = {
    "repair": "抢修",
    "rate_limit": "限流",
    "isolation": "隔离",
}


def event_root_service(scenario: dict[str, Any], event: dict[str, Any]) -> str | None:
    target = event["target"]
    if target["type"] == "service":
        return target["id"]
    edge = scenario["edges"].get(target["id"])
    return edge["target"] if edge else None


def _stage_loss_map(result: dict[str, Any]) -> dict[str, float]:
    return {
        stage: info["availability_loss_ratio"]
        for stage, info in result["stage_summary"].items()
    }


def compare_plan(
    scenario: dict[str, Any],
    baseline: dict[str, Any],
    plan_type: str,
    target: str,
) -> dict[str, Any]:
    if plan_type == "rate_limit":
        plan = {
            "type": "rate_limit",
            "target": target,
            "ratio": scenario["policy"]["rate_limit_ratio"],
        }
    elif plan_type == "isolation":
        plan = {"type": "isolation", "target": target}
    else:
        raise ValueError(f"unsupported plan type: {plan_type}")

    after = simulate(scenario, plan, include_trace=False)
    baseline_stage_loss = _stage_loss_map(baseline)
    after_stage_loss = _stage_loss_map(after)
    stage_delta = {
        stage: round(after_stage_loss.get(stage, 0.0) - baseline_stage_loss.get(stage, 0.0), 6)
        for stage in sorted(set(baseline_stage_loss) | set(after_stage_loss))
    }
    delta = {
        "affected_service_count": after["affected_count"] - baseline["affected_count"],
        "affected_station_count": (
            after["affected_station_count"] - baseline["affected_station_count"]
        ),
        "total_stage_availability_loss": round(
            after["total_stage_availability_loss"]
            - baseline["total_stage_availability_loss"],
            6,
        ),
        "stage_availability_loss": stage_delta,
    }
    subset = set(after["affected_services"]).issubset(set(baseline["affected_services"]))
    return {
        "plan_type": plan_type,
        "target": target,
        "parameters": plan,
        "before": {
            "affected_service_count": baseline["affected_count"],
            "affected_station_count": baseline["affected_station_count"],
            "total_stage_availability_loss": baseline["total_stage_availability_loss"],
            "stage_availability_loss": baseline_stage_loss,
        },
        "after": {
            "affected_services": after["affected_services"],
            "affected_service_count": after["affected_count"],
            "affected_station_count": after["affected_station_count"],
            "total_stage_availability_loss": after["total_stage_availability_loss"],
            "stage_availability_loss": after_stage_loss,
        },
        "deltas": delta,
        "affected_services_subset_of_baseline": subset,
        "isolation_nonincrease_ok": (
            after["affected_count"] <= baseline["affected_count"]
            if plan_type == "isolation"
            else None
        ),
    }


def _candidate_statistics(
    scenario: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}
    for event in scenario["events"]:
        if event["kind"] != "failure" or not event["active"]:
            continue
        root = event_root_service(scenario, event)
        if root is None:
            continue
        stats = candidates.setdefault(
            root,
            {
                "service_id": root,
                "business_level": scenario["services"][root]["business_level"],
                "active_failure_events": [],
                "affected_requests": 0.0,
                "peak_affected_services": 0,
                "downstream_blast_radius": 0,
                "max_propagation_depth": 0,
            },
        )
        stats["active_failure_events"].append(event["event_id"])
        stats["affected_requests"] += float(event["affected_requests"])

    for trace_event in baseline.get("trace", []):
        direct = set(trace_event["direct_fault_services"])
        for service_id in direct.intersection(candidates):
            stats = candidates[service_id]
            stats["peak_affected_services"] = max(
                stats["peak_affected_services"], trace_event["affected_count"]
            )
            stats["downstream_blast_radius"] = max(
                stats["downstream_blast_radius"],
                max(0, trace_event["affected_count"] - 1),
            )
            depth = max(
                (
                    path["depth"]
                    for path in trace_event["first_failure_paths"].values()
                ),
                default=0,
            )
            stats["max_propagation_depth"] = max(
                stats["max_propagation_depth"], depth
            )

    for stats in candidates.values():
        stats["affected_requests"] = round(stats["affected_requests"], 6)
        stats["active_failure_events"] = sorted(set(stats["active_failure_events"]))
        stats["dc"] = scenario["services"][stats["service_id"]]["dc"]
        stats["team"] = scenario["services"][stats["service_id"]]["team"]
    return candidates


def _plan_gain(comparison: dict[str, Any]) -> float:
    delta = comparison["deltas"]
    return round(
        3.0 * (-delta["affected_service_count"])
        + 2.0 * (-delta["affected_station_count"])
        + 5.0 * (-delta["total_stage_availability_loss"]),
        6,
    )


def build_analysis(scenario: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Run both mitigation plans for every active root and rank repair work."""

    candidates = _candidate_statistics(scenario, baseline)
    weights = scenario["policy"]["score_weights"]
    plans: dict[str, dict[str, Any]] = {}
    actions: list[dict[str, Any]] = []

    for service_id in sorted(candidates):
        stats = candidates[service_id]
        rate_limit = compare_plan(scenario, baseline, "rate_limit", service_id)
        isolation = compare_plan(scenario, baseline, "isolation", service_id)
        plans[service_id] = {
            "rate_limit": rate_limit,
            "isolation": isolation,
        }

        score = round(
            weights["affected_requests"] * stats["affected_requests"]
            + weights["downstream_blast_radius"] * stats["downstream_blast_radius"]
            + weights["propagation_depth"] * stats["max_propagation_depth"]
            + weights["business_level"] * stats["business_level"],
            6,
        )
        iso_gain = _plan_gain(isolation)
        rate_gain = _plan_gain(rate_limit)
        if iso_gain > 0 and iso_gain >= rate_gain:
            action_type = "isolation"
            selected = isolation
            reason = "隔离可截断传播且相对限流带来更大的综合影响下降"
        elif rate_gain > 0:
            action_type = "rate_limit"
            selected = rate_limit
            reason = "对入边限流可降低当前影响且未发现隔离的额外收益"
        else:
            action_type = "repair"
            selected = None
            reason = "两类预案均未降低影响，优先直接抢修根因服务"

        actions.append(
            {
                "rank": 0,
                "service_id": service_id,
                "dc": stats["dc"],
                "team": stats["team"],
                "business_level": stats["business_level"],
                "score": score,
                "score_components": {
                    "affected_requests": stats["affected_requests"],
                    "downstream_blast_radius": stats["downstream_blast_radius"],
                    "max_propagation_depth": stats["max_propagation_depth"],
                    "business_level": stats["business_level"],
                    "weights": weights,
                },
                "active_failure_events": stats["active_failure_events"],
                "action_type": action_type,
                "action_label": ACTION_LABELS[action_type],
                "reason": reason,
                "supporting_plan_deltas": (
                    selected["deltas"] if selected is not None else None
                ),
            }
        )

    actions.sort(
        key=lambda action: (
            -action["score"],
            -action["business_level"],
            action["service_id"],
        )
    )
    for rank, action in enumerate(actions, start=1):
        action["rank"] = rank

    isolation_checks = {
        service_id: bool(plans[service_id]["isolation"]["isolation_nonincrease_ok"])
        for service_id in sorted(plans)
    }
    return {
        "candidate_roots": sorted(candidates),
        "score_formula": (
            "score = w_affected_requests*affected_requests + "
            "w_downstream_blast_radius*downstream_blast_radius + "
            "w_propagation_depth*max_propagation_depth + "
            "w_business_level*business_level"
        ),
        "score_weights": weights,
        "plans": plans,
        "repair_actions": actions,
        "isolation_nonincrease_checks": isolation_checks,
        "isolation_nonincrease_ok": all(isolation_checks.values()),
    }
