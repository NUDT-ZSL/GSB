from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from .model import bypass_routes, effective_rate_limits
from .simulation import assign_detection_windows, detection_event_count, ordered_control_events


ROUND_DIGITS = 9


def _round(value: float) -> float:
    return round(float(value), ROUND_DIGITS)


def _numeric(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _section_weights(raw: dict[str, Any]) -> dict[str, float]:
    return {section["id"]: float(section["weight"]) for section in raw["ledger"]["sections"]}


def _service_capacities(raw: dict[str, Any]) -> dict[str, float]:
    result: dict[str, float] = {}
    for node in raw["graph"]["nodes"]:
        if node["type"] == "service" and "capacity" in node:
            result[node["id"]] = _numeric(node.get("capacity"), math.inf)
    return result


def _clamp_limits(raw: dict[str, Any], limits: dict[str, float]) -> dict[str, float]:
    sections = {section["id"]: section for section in raw["ledger"]["sections"]}
    result = {}
    for section_id, limit in limits.items():
        declared = _numeric(sections.get(section_id, {}).get("declared_capacity"), limit)
        result[section_id] = max(0.0, min(float(limit), declared))
    return result


def _impacted_services(
    failed_services: set[str],
    window_service_load: dict[str, float],
    service_capacities: dict[str, float],
) -> list[str]:
    overloaded = {
        service_id
        for service_id, load in window_service_load.items()
        if load > service_capacities.get(service_id, math.inf)
    }
    return sorted(failed_services | overloaded)


def _empty_plan(plan_id: str) -> dict[str, Any]:
    return {
        "id": plan_id,
        "demand_by_section": defaultdict(float),
        "blocked_by_section": defaultdict(float),
        "service_load": defaultdict(float),
        "peak_service_load": defaultdict(float),
        "failed_service_ids": set(),
        "overloaded_service_ids": set(),
        "bypass_usage_by_event": defaultdict(lambda: defaultdict(float)),
        "bypass_slice_usage": defaultdict(lambda: defaultdict(lambda: defaultdict(float))),
        "per_event": [],
        "blocked_detection_count": 0.0,
        "delivered_detection_count": 0.0,
        "total_detections": 0.0,
    }


def _accept_available(event: dict[str, Any], failed_services: set[str], failed_sections: set[str]) -> bool:
    return event["section"] not in failed_sections and event["service"] not in failed_services


def _run_plan(
    raw: dict[str, Any],
    simulation: dict[str, Any],
    limits: dict[str, float],
    routes: dict[str, list[str]],
) -> dict[str, Any]:
    weights = _section_weights(raw)
    sections = list(raw["ledger"]["sections"])
    service_caps = _service_capacities(raw)
    link_caps = {
        node["id"]: _numeric(node.get("capacity"), 0.0)
        for node in raw["graph"]["nodes"]
        if node["type"] == "link" and "capacity" in node
    }
    controls, windows = assign_detection_windows(raw)
    if len(controls) != len(simulation["events"]):
        raise ValueError("control windows and simulation snapshots are not aligned")

    plans = {
        "baseline": _empty_plan("baseline"),
        "throttle": _empty_plan("throttle"),
        "bypass": _empty_plan("bypass"),
    }

    for position, (control, window_events) in enumerate(zip(controls, windows)):
        snapshot = simulation["events"][position]
        failed_services = set(snapshot["failed_services"])
        failed_sections = set(snapshot["failed_sections"])
        ordered_events = sorted(
            window_events,
            key=lambda item: (
                float(item.get("time", 0)),
                item["section"],
                str(item.get("id", "")),
                str(item.get("service", "")),
            ),
        )

        accepted = {
            "baseline": defaultdict(float),
            "throttle": defaultdict(float),
            "bypass": defaultdict(float),
        }
        service_load_by_plan: dict[str, dict[str, float]] = {
            "baseline": defaultdict(float),
            "throttle": defaultdict(float),
            "bypass": defaultdict(float),
        }
        bypass_usage_this_event: dict[str, float] = defaultdict(float)
        bypass_slice_usage: dict[float, dict[str, float]] = {}

        grouped_by_time: dict[float, list[dict[str, Any]]] = defaultdict(list)
        for event in ordered_events:
            grouped_by_time[float(event.get("time", 0))].append(event)
        for event_time in sorted(grouped_by_time):
            time_events = grouped_by_time[event_time]
            throttle_remaining = defaultdict(float, limits)
            bypass_remaining = defaultdict(float, link_caps)
            slice_usage: dict[str, float] = defaultdict(float)
            for event in time_events:
                section_id = event["section"]
                service_id = event["service"]
                count = float(detection_event_count(event))
                available = _accept_available(event, failed_services, failed_sections)
                if not available or count <= 0:
                    continue

                accepted["baseline"][section_id] += count
                service_load_by_plan["baseline"][service_id] += count

                throttle_count = min(
                    count,
                    float(math.floor(max(0.0, throttle_remaining[section_id]))),
                )
                accepted["throttle"][section_id] += throttle_count
                throttle_remaining[section_id] -= throttle_count
                if throttle_count > 0:
                    service_load_by_plan["throttle"][service_id] += throttle_count

                section_routes = routes.get(section_id, [])
                if section_routes:
                    bypass_count = 0.0
                    for route in section_routes:
                        if bypass_remaining[route] <= 0:
                            continue
                        take = min(
                            count - bypass_count,
                            float(math.floor(max(0.0, bypass_remaining[route]))),
                        )
                        if take > 0:
                            bypass_count += take
                            bypass_remaining[route] -= take
                            slice_usage[route] += take
                            bypass_usage_this_event[route] += take
                        if bypass_count >= count:
                            break
                    accepted["bypass"][section_id] += bypass_count
                    if bypass_count > 0:
                        service_load_by_plan["bypass"][service_id] += bypass_count
                else:
                    accepted["bypass"][section_id] += count
                    service_load_by_plan["bypass"][service_id] += count
            bypass_slice_usage[event_time] = dict(slice_usage)

        window_demand = defaultdict(float)
        for event in ordered_events:
            window_demand[event["section"]] += float(detection_event_count(event))
        window_detection_count = sum(window_demand.values())

        window_service_load: dict[str, dict[str, float]] = {}
        for plan_id, plan in plans.items():
            delivered_total = sum(accepted[plan_id].values())
            for section in sections:
                section_id = section["id"]
                total = window_demand[section_id]
                delivered = accepted[plan_id][section_id]
                plan["demand_by_section"][section_id] += total
                plan["blocked_by_section"][section_id] += total - delivered
                plan["delivered_detection_count"] += delivered
                plan["total_detections"] += total
            plan["blocked_detection_count"] += window_detection_count - delivered_total
            plan["failed_service_ids"].update(failed_services)

            service_load = dict(service_load_by_plan[plan_id])
            window_service_load[plan_id] = dict(service_load)
            for service_id, load in service_load.items():
                plan["service_load"][service_id] += load
                plan["peak_service_load"][service_id] = max(
                    plan["peak_service_load"][service_id], load
                )
                if load > service_caps.get(service_id, math.inf):
                    plan["overloaded_service_ids"].add(service_id)

            if plan_id == "bypass":
                for route, amount in sorted(bypass_usage_this_event.items()):
                    plan["bypass_usage_by_event"][position][route] += amount
                for event_time, slice_usage in sorted(bypass_slice_usage.items()):
                    for route, amount in sorted(slice_usage.items()):
                        plan["bypass_slice_usage"][position][event_time][route] += amount

            plan["per_event"].append(
                {
                    "event_index": position,
                    "event_id": snapshot["event_id"],
                    "time": snapshot["time"],
                    "window_detections": window_detection_count,
                    "delivered": delivered_total,
                    "blocked": window_detection_count - delivered_total,
                    "failed_service_count": len(failed_services),
                    "impacted_service_count": len(
                        _impacted_services(
                            failed_services,
                            window_service_load[plan_id],
                            service_caps,
                        )
                    ),
                }
            )

    weight_sum = sum(weights.values())
    total_loss_by_plan: dict[str, float] = {}
    for plan_id, plan in plans.items():
        weighted = 0.0
        total_demand = sum(plan["demand_by_section"].values())
        for section_id, weight in weights.items():
            demand = plan["demand_by_section"][section_id]
            blocked = plan["blocked_by_section"][section_id]
            loss = blocked / demand if demand else 0.0
            share = demand / total_demand if total_demand else 0.0
            normalized_weight = weight / weight_sum if weight_sum else 0.0
            weighted += normalized_weight * share * loss
        total_loss_by_plan[plan_id] = weighted
        plan["impacted_service_ids"] = sorted(
            plan["failed_service_ids"] | plan["overloaded_service_ids"]
        )

    throttle_indices = {
        event["event_index"]: event for event in plans["throttle"]["per_event"]
    }
    violations = []
    for event in plans["baseline"]["per_event"]:
        throttle_event = throttle_indices[event["event_index"]]
        if throttle_event["impacted_service_count"] > event["impacted_service_count"]:
            violations.append(
                {
                    "event_index": event["event_index"],
                    "event_id": event["event_id"],
                    "baseline_impacted_service_count": event["impacted_service_count"],
                    "throttle_impacted_service_count": throttle_event["impacted_service_count"],
                }
            )

    max_usage = defaultdict(float)
    violations_by_link = []
    for event_slices in plans["bypass"]["bypass_slice_usage"].values():
        for event_usage in event_slices.values():
            for link_id, amount in event_usage.items():
                max_usage[link_id] = max(max_usage[link_id], amount)
                capacity = link_caps.get(link_id, 0.0)
                if amount > capacity + 1e-9:
                    violations_by_link.append(
                        {
                            "link_id": link_id,
                            "allocated": _round(amount),
                            "capacity": _round(capacity),
                        }
                    )

    rows = []
    for plan_id in ("baseline", "throttle", "bypass"):
        plan = plans[plan_id]
        rows.append(
            {
                "plan": plan_id,
                "candidate": plan_id in {"throttle", "bypass"},
                "weighted_availability_loss": _round(total_loss_by_plan[plan_id]),
                "blocked_detections": _round(plan["blocked_detection_count"]),
                "delivered_detections": _round(plan["delivered_detection_count"]),
                "total_detections": _round(plan["total_detections"]),
                "service_load": {
                    service_id: _round(load)
                    for service_id, load in sorted(plan["service_load"].items())
                },
                "peak_service_load": {
                    service_id: _round(load)
                    for service_id, load in sorted(plan["peak_service_load"].items())
                },
                "impacted_service_ids": plan["impacted_service_ids"],
                "impacted_service_count": len(plan["impacted_service_ids"]),
            }
        )

    candidates = [row for row in rows if row["candidate"]]
    preference = raw.get("config", {}).get("tie_break_preference", "throttle")
    if preference not in {"throttle", "bypass"}:
        preference = "throttle"
    candidates.sort(
        key=lambda row: (
            row["weighted_availability_loss"],
            row["impacted_service_count"],
            sum(row["service_load"].values()),
            0 if row["plan"] == preference else 1,
            row["plan"],
        )
    )
    recommended = candidates[0]["plan"]
    other = candidates[1]
    reason = (
        f"{recommended} 的权重可用性损失为 {candidates[0]['weighted_availability_loss']:.6f}，"
        f"低于 {other['plan']} 的 {other['weighted_availability_loss']:.6f}；"
        f"如损失相同则依次比较受影响服务数、服务负载与稳定优先项。"
    )

    return {
        "plans": plans,
        "comparison_table": rows,
        "total_loss_by_plan": {
            plan_id: _round(value) for plan_id, value in total_loss_by_plan.items()
        },
        "recommended_plan": recommended,
        "recommendation_reason": reason,
        "effective_rate_limits": {
            section_id: _round(limit) for section_id, limit in sorted(limits.items())
        },
        "bypass_routes": {section_id: list(routes) for section_id, routes in sorted(routes.items())},
        "bypass_capacity": {
            link_id: _round(capacity) for link_id, capacity in sorted(link_caps.items())
        },
        "throttle_impact_monotonicity": {
            "ok": not violations,
            "violations": violations,
            "checked_event_count": len(plans["baseline"]["per_event"]),
        },
        "bypass_capacity_audit": {
            "ok": not violations_by_link,
            "violations": violations_by_link,
            "max_single_window_usage": {
                link_id: _round(amount) for link_id, amount in sorted(max_usage.items())
            },
            "capacity": {link_id: _round(capacity) for link_id, capacity in sorted(link_caps.items())},
        },
    }


def _bypass_monotonicity(
    raw: dict[str, Any],
    simulation: dict[str, Any],
    limits: dict[str, float],
    routes: dict[str, list[str]],
) -> dict[str, Any]:
    link_caps = {
        node["id"]: _numeric(node.get("capacity"), 0.0)
        for node in raw["graph"]["nodes"]
        if node["type"] == "link" and "capacity" in node
    }
    controls, windows = assign_detection_windows(raw)
    levels = [0.25, 0.5, 0.75, 1.0, 1.25]
    per_link: dict[str, list[float]] = defaultdict(list)
    for level in levels:
        level_peak_usage = defaultdict(float)
        for position, window_events in enumerate(windows):
            snapshot = simulation["events"][position]
            failed_services = set(snapshot["failed_services"])
            failed_sections = set(snapshot["failed_sections"])
            ordered_events = sorted(
                window_events,
                key=lambda item: (
                    float(item.get("time", 0)),
                    item["section"],
                    str(item.get("id", "")),
                ),
            )
            grouped_by_time: dict[float, list[dict[str, Any]]] = defaultdict(list)
            for event in ordered_events:
                grouped_by_time[float(event.get("time", 0))].append(event)
            for event_time in sorted(grouped_by_time):
                remaining = defaultdict(float, link_caps)
                slice_usage = defaultdict(float)
                for event in grouped_by_time[event_time]:
                    if not _accept_available(event, failed_services, failed_sections):
                        continue
                    section_routes = routes.get(event["section"], [])
                    if not section_routes:
                        continue
                    demand = float(detection_event_count(event)) * level
                    delivered = 0.0
                    for route in section_routes:
                        take = min(
                            demand - delivered,
                            float(math.floor(max(0.0, remaining[route]))),
                        )
                        if take > 0:
                            delivered += take
                            remaining[route] -= take
                            slice_usage[route] += take
                        if delivered >= demand:
                            break
                for link_id, amount in slice_usage.items():
                    level_peak_usage[link_id] = max(level_peak_usage[link_id], amount)
        for link_id in link_caps:
            per_link[link_id].append(level_peak_usage[link_id])
    violations = []
    result_rows = {}
    for link_id, values in sorted(per_link.items()):
        monotone = all(
            values[index] <= values[index + 1] + 1e-9 for index in range(len(values) - 1)
        )
        capacity_ok = all(value <= link_caps[link_id] + 1e-9 for value in values)
        result_rows[link_id] = {
            "levels": levels,
            "demand_scales": [_round(value) for value in values],
            "monotonic_non_decreasing": monotone,
            "within_capacity": capacity_ok,
            "capacity": _round(link_caps[link_id]),
        }
        if not monotone:
            violations.append({"link_id": link_id, "kind": "non_monotonic"})
        if not capacity_ok:
            violations.append({"link_id": link_id, "kind": "capacity_exceeded"})
    return {
        "ok": not violations,
        "violations": violations,
        "by_link": result_rows,
    }


def simulate_plans(
    raw: dict[str, Any],
    simulation: dict[str, Any],
    rate_limit_scale: float = 1.0,
) -> dict[str, Any]:
    base_limits = effective_rate_limits(raw)
    scaled_limits = {
        section_id: min(limit * rate_limit_scale, float(
            next(
                (
                    section["declared_capacity"]
                    for section in raw["ledger"]["sections"]
                    if section["id"] == section_id
                ),
                limit,
            )
        ))
        for section_id, limit in base_limits.items()
    }
    limits = _clamp_limits(raw, scaled_limits)
    routes = bypass_routes(raw)
    result = _run_plan(raw, simulation, limits, routes)
    result["rate_limit_scale"] = rate_limit_scale
    result["bypass_monotonicity"] = _bypass_monotonicity(raw, simulation, limits, routes)

    sweep = raw.get("config", {}).get("threshold_sweep", [0.25, 0.5, 0.75, 1.0])
    sensitivity_base_limits = _clamp_limits(raw, base_limits)
    if not isinstance(sweep, list):
        sweep = [0.25, 0.5, 0.75, 1.0]
    rows = []
    for scale in sweep:
        if not isinstance(scale, (int, float)) or isinstance(scale, bool) or scale < 0:
            continue
        current_limits = _clamp_limits(
            raw,
            {
                section_id: limit * float(scale)
                for section_id, limit in sensitivity_base_limits.items()
            },
        )
        sweep_result = _run_plan(raw, simulation, current_limits, routes)
        rows.append(
            {
                "threshold_scale": float(scale),
                "effective_rate_limits": sweep_result["effective_rate_limits"],
                "throttle_loss": sweep_result["total_loss_by_plan"]["throttle"],
                "bypass_loss": sweep_result["total_loss_by_plan"]["bypass"],
                "recommendation": sweep_result["recommended_plan"],
            }
        )
    recommendations = {row["recommendation"] for row in rows}
    result["threshold_sensitivity"] = {
        "rows": rows,
        "recommendations_observed": sorted(recommendations),
        "recommendation_changes_with_threshold": len(recommendations) > 1,
    }

    public_plans = {}
    for plan_id, plan in result["plans"].items():
        public_plans[plan_id] = {
            "demand_by_section": {
                section_id: _round(value)
                for section_id, value in sorted(plan["demand_by_section"].items())
            },
            "blocked_by_section": {
                section_id: _round(value)
                for section_id, value in sorted(plan["blocked_by_section"].items())
            },
            "service_load": {
                service_id: _round(value)
                for service_id, value in sorted(plan["service_load"].items())
            },
            "peak_service_load": {
                service_id: _round(value)
                for service_id, value in sorted(plan["peak_service_load"].items())
            },
            "failed_service_ids": sorted(plan["failed_service_ids"]),
            "overloaded_service_ids": sorted(plan["overloaded_service_ids"]),
            "impacted_service_ids": plan["impacted_service_ids"],
            "bypass_usage_by_event": {
                str(event_index): {
                    link_id: _round(amount)
                    for link_id, amount in sorted(usage.items())
                }
                for event_index, usage in sorted(plan["bypass_usage_by_event"].items())
            },
            "per_event": plan["per_event"],
        }
    result["plans"] = public_plans
    return result
