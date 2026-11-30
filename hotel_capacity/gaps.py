from __future__ import annotations

from datetime import timedelta
from typing import Any

from .analytic import (
    minimum_analytic_servers,
    staffing_for_interval,
)
from .config import AppConfig
from .models import Shift, SimulationResult
from .timeutil import isoformat_in_zone


def _priority_for(row: dict[str, Any]) -> tuple[str, str]:
    violations = row["wait_violation_count"]
    unbounded = row["unbounded_wait_count"]
    gap = row["required_vs_existing_agent_gap"]
    rate = row["wait_violation_rate"]
    if unbounded > 0 or rate >= 0.5 or gap >= 2:
        return (
            "HIGH",
            "Add skill-capable seats in this bucket before the next peak; unresolved "
            "waits or a large seat gap dominate the risk.",
        )
    if violations > 0 or gap > 0:
        return (
            "MEDIUM",
            "Rebalance an existing seat into this bucket or add one seat after "
            "checking adjacent shift coverage.",
        )
    return (
        "LOW",
        "Retain monitoring; current observed waits are within SLA and no material "
        "directional seat gap is detected.",
    )


def build_gap_register(
    requests: list,
    shifts: list[Shift],
    simulation: SimulationResult,
    demand: dict[str, Any],
    config: AppConfig,
) -> dict[str, Any]:
    all_rows = {
        row["request_id"]: row for row in simulation.per_request
    }
    per_request = {
        row["request_id"]: row
        for row in simulation.per_request
        if row.get("in_analysis_window")
    }
    request_objects = {request.request_id: request for request in requests}
    rows: list[dict[str, Any]] = []
    start = config.analysis_origin_minutes
    end = config.analysis_end_minutes
    cursor = start
    while cursor < end - 1e-9:
        right = min(cursor + 60.0, end)
        hours = (right - cursor) / 60.0
        bucket_start = config.simulation_start + timedelta(minutes=cursor)
        bucket_end = config.simulation_start + timedelta(minutes=right)
        new_by_category = {
            category_name: [
                request
                for request in requests
                if request.category == category_name
                and cursor <= request.arrival_minutes < right
            ]
            for category_name in config.categories
        }
        backlog_by_category = {
            category_name: [
                request_objects[request_id]
                for request_id, row in all_rows.items()
                if request_objects[request_id].category == category_name
                and request_objects[request_id].arrival_minutes < cursor
                and (
                    row.get("assigned_time_minutes") is None
                    or row.get("assigned_time_minutes") >= cursor
                )
            ]
            for category_name in config.categories
        }
        aggregate_count = sum(
            len(new_by_category[name]) + len(backlog_by_category[name])
            for name in config.categories
        )
        aggregate_load = 0.0
        aggregate_service_weight = 0.0
        aggregate_wait_weight = 0.0
        aggregate_target_weight = 0.0
        for category_name in config.categories:
            new_items = new_by_category[category_name]
            backlog_items = backlog_by_category[category_name]
            if not new_items and not backlog_items:
                continue
            category = config.categories[category_name]
            mean_service = demand["categories"][category_name]["service_time"][
                "mean_minutes"
            ]
            if mean_service is None:
                continue
            item_count = len(new_items) + len(backlog_items)
            contribution = item_count * mean_service
            aggregate_load += contribution / 60.0
            aggregate_service_weight += contribution
            aggregate_wait_weight += contribution * category.sla_wait_minutes
            aggregate_target_weight += contribution * category.sla_target
        weighted_mean_service = (
            aggregate_service_weight / aggregate_count
            if aggregate_count > 0
            else None
        )
        weighted_sla_wait = (
            aggregate_wait_weight / aggregate_service_weight
            if aggregate_service_weight > 0
            else None
        )
        weighted_sla_target = (
            aggregate_target_weight / aggregate_service_weight
            if aggregate_service_weight > 0
            else None
        )
        required_shared = (
            minimum_analytic_servers(
                aggregate_load,
                weighted_mean_service,
                weighted_sla_wait,
                weighted_sla_target,
            )
            if (
                weighted_mean_service is not None
                and weighted_mean_service > 0
                and weighted_sla_wait is not None
                and weighted_sla_target is not None
            )
            else None
        )
        shared_staffing = staffing_for_interval(shifts, cursor, right)
        existing_shared = shared_staffing["average_active_agents"]
        shared_gap = (
            max(0.0, float(required_shared) - existing_shared)
            if required_shared is not None
            else None
        )
        for category_name, category in config.categories.items():
            bucket_requests = new_by_category[category_name]
            backlog_requests = backlog_by_category[category_name]
            if not bucket_requests and not backlog_requests:
                continue
            waits: list[float | None] = []
            violation_count = 0
            unbounded_count = 0
            excess_total = 0.0
            for request in bucket_requests:
                row = per_request.get(request.request_id)
                wait = row.get("wait_minutes") if row else None
                waits.append(wait)
                if wait is None:
                    unbounded_count += 1
                    violation_count += 1
                    continue
                if wait > category.sla_wait_minutes:
                    violation_count += 1
                    excess_total += wait - category.sla_wait_minutes
            finite_waits = [wait for wait in waits if wait is not None]
            mean_wait = (
                sum(finite_waits) / len(finite_waits) if finite_waits else None
            )
            mean_excess = (
                excess_total / max(1, violation_count - unbounded_count)
                if violation_count > unbounded_count
                else (0.0 if violation_count == 0 else None)
            )
            service_mean = demand["categories"][category_name]["service_time"][
                "mean_minutes"
            ]
            if service_mean is None or service_mean <= 0:
                required_effective = None
            else:
                effective_arrivals = len(bucket_requests) + len(backlog_requests)
                required_effective = minimum_analytic_servers(
                    effective_arrivals / hours * service_mean / 60.0,
                    service_mean,
                    category.sla_wait_minutes,
                    category.sla_target,
                ) if hours > 0 else None
            staffing = staffing_for_interval(
                shifts, cursor, right, category.required_skill
            )
            existing_capable = staffing["average_skill_capable_agents"]
            gap = (
                max(0.0, float(required_effective) - existing_capable)
                if required_effective is not None
                else None
            )
            operational_gap = max(gap or 0.0, shared_gap or 0.0)
            involved = [
                shift.shift_id
                for shift in shifts
                if shift.start_minutes < right
                and shift.end_minutes > cursor
                and category.required_skill in shift.skills
            ]
            violation_rate = violation_count / len(bucket_requests)
            score = (
                violation_count * 2.0
                + violation_rate * 10.0
                + (excess_total / max(1.0, category.sla_wait_minutes)) * 5.0
                + operational_gap * 1.5
                + unbounded_count * 5.0
            )
            row: dict[str, Any] = {
                "category": category_name,
                "display_name": category.display_name,
                "bucket_start": isoformat_in_zone(bucket_start, config.timezone),
                "bucket_end": isoformat_in_zone(bucket_end, config.timezone),
                "arrivals": len(bucket_requests),
                "backlog_at_bucket_start": len(backlog_requests),
                "effective_arrivals_including_backlog": (
                    len(bucket_requests) + len(backlog_requests)
                ),
                "wait_violation_count": violation_count,
                "wait_violation_rate": violation_rate,
                "unbounded_wait_count": unbounded_count,
                "excess_wait_minutes_total": excess_total,
                "mean_excess_minutes_above_sla": mean_excess,
                "mean_wait_minutes_served": mean_wait,
                "sla_wait_minutes": category.sla_wait_minutes,
                "required_effective_agents_analytic": required_effective,
                "existing_skill_capable_agents_average": existing_capable,
                "category_effective_agent_gap": gap,
                "shared_offered_load_erlangs": aggregate_load,
                "required_shared_agents_analytic": required_shared,
                "existing_shared_agents_average": existing_shared,
                "shared_agent_gap": shared_gap,
                "required_vs_existing_agent_gap": operational_gap,
                "involved_shifts": involved,
                "affected_requests_estimate": violation_count,
                "severity_score": score,
                "planning_note": (
                    "Directional Erlang C seat requirement for this category-hour; "
                    "the shared-skill simulation remains authoritative."
                ),
            }
            priority, recommendation = _priority_for(row)
            row["priority"] = priority
            row["priority_recommendation"] = recommendation
            rows.append(row)
        cursor = right

    rows.sort(
        key=lambda row: (
            -row["severity_score"],
            -row["wait_violation_count"],
            -(row["required_vs_existing_agent_gap"] or 0.0),
            row["bucket_start"],
            row["category"],
        )
    )
    ranked = []
    for rank, row in enumerate(rows, start=1):
        ranked.append({"rank": rank, **row})
    largest = ranked[0] if ranked else None
    highest_category = None
    if ranked:
        category_totals = {
            category: sum(
                row["severity_score"]
                for row in ranked
                if row["category"] == category
            )
            for category in {row["category"] for row in ranked}
        }
        highest_category = max(
            category_totals, key=lambda item: (category_totals[item], item)
        )
    return {
        "rows": ranked,
        "largest_gap_bucket": largest,
        "largest_gap_category": highest_category,
        "method": (
            "Observed violation count/excess is measured from DES assignments; the "
            "required-vs-existing seat difference is a directional category-hour "
            "Erlang C planning estimate."
        ),
        "sort_order": "severity_score descending, then violation count, agent gap, bucket time",
    }
