from __future__ import annotations

from datetime import timedelta
from typing import Any

from .config import AppConfig
from .models import Request, Shift
from .optimization import StaffingSolution, optimize_minimum_additions
from .simulation import run_simulation
from .timeutil import isoformat_in_zone


def _choose_hot_categories(
    demand: dict[str, Any],
    gap_register: dict[str, Any],
    config: AppConfig,
) -> tuple[list[str], str]:
    configured = config.sensitivity.get("categories", "auto")
    if isinstance(configured, list):
        return [str(item) for item in configured], "explicit configuration"
    top_n = int(config.sensitivity.get("top_n", 2))
    category_violation_scores: dict[str, float] = {}
    for row in gap_register.get("rows", []):
        category_violation_scores[row["category"]] = (
            category_violation_scores.get(row["category"], 0.0)
            + row["severity_score"]
        )
    candidates = [
        category
        for category, data in demand["categories"].items()
        if (data.get("offered_load_erlangs") or 0.0) > 0
    ]
    candidates.sort(
        key=lambda category: (
            demand["categories"][category]["offered_load_erlangs"],
            category_violation_scores.get(category, 0.0),
            category,
        ),
        reverse=True,
    )
    return candidates[:top_n], (
        "auto-selected by peak offered load, then observed gap severity"
    )


def _peak_bucket_counts(
    requests: list[Request], config: AppConfig
) -> list[dict[str, Any]]:
    rows = []
    cursor = config.analysis_origin_minutes
    while cursor < config.analysis_end_minutes - 1e-9:
        right = min(cursor + 60.0, config.analysis_end_minutes)
        rows.append(
            {
                "bucket_start": isoformat_in_zone(
                    config.simulation_start + timedelta(minutes=cursor),
                    config.timezone,
                ),
                "arrivals": sum(
                    1
                    for request in requests
                    if cursor <= request.arrival_minutes < right
                ),
            }
        )
        cursor = right
    return rows


def _rate_scaled_requests(
    requests: list[Request],
    category: str,
    multiplier: float,
    demand: dict[str, Any],
    config: AppConfig,
) -> tuple[list[Request], dict[str, Any]]:
    peak_start = config.analysis_origin_minutes
    peak_end = config.analysis_end_minutes
    original_peak = [
        request
        for request in requests
        if request.category == category
        and peak_start <= request.arrival_minutes < peak_end
    ]
    untouched = [
        request
        for request in requests
        if not (
            request.category == category
            and peak_start <= request.arrival_minutes < peak_end
        )
    ]
    if not original_peak:
        return list(requests), {
            "method": "unchanged",
            "reason": "no peak-window requests for category",
        }
    donors = sorted(
        original_peak, key=lambda request: (request.arrival_minutes, request.request_id)
    )
    domain = config.categories[category]
    target_total = int(round(len(donors) * multiplier))
    if target_total == 0:
        return list(requests), {
            "method": "unchanged",
            "reason": "the selected multiplier rounds peak-window demand to zero",
        }
    generated: list[Request] = []
    if target_total <= len(donors):
        selected = [
            donors[
                min(
                    len(donors) - 1,
                    int((index + 0.5) * len(donors) / target_total),
                )
            ]
            for index in range(target_total)
        ]
        for index, donor in enumerate(selected, start=1):
            generated.append(
                Request(
                    request_id=f"SENS-{category}-{multiplier:.2f}-{index:05d}",
                    category=category,
                    arrival_minutes=donor.arrival_minutes,
                    service_minutes=donor.service_minutes,
                    required_skill=domain.required_skill,
                    priority=domain.priority,
                    source_index=len(requests) + index,
                )
            )
    else:
        generated.extend(donors)
        extra_count = target_total - len(donors)
        for index in range(extra_count):
            source_index = min(
                len(donors) - 1,
                int((index + 0.5) * len(donors) / extra_count),
            )
            source = donors[source_index]
            if source_index + 1 < len(donors):
                arrival = (
                    source.arrival_minutes + donors[source_index + 1].arrival_minutes
                ) / 2.0
            else:
                arrival = (source.arrival_minutes + peak_end) / 2.0
            generated.append(
                Request(
                    request_id=(
                        f"SENS-{category}-{multiplier:.2f}-EXTRA-{index + 1:05d}"
                    ),
                    category=category,
                    arrival_minutes=arrival,
                    service_minutes=source.service_minutes,
                    required_skill=domain.required_skill,
                    priority=domain.priority,
                    source_index=len(requests) + index + 1,
                )
            )
    combined = untouched + generated
    combined.sort(key=lambda request: (request.arrival_minutes, request.request_id))
    realized_count = len(generated)
    hours = config.analysis_hours
    return combined, {
        "method": "deterministic trace resampling at the requested rate",
        "baseline_peak_requests": len(original_peak),
        "scaled_peak_requests": realized_count,
        "realized_arrival_rate_per_hour": (
            realized_count / hours if hours > 0 else None
        ),
        "service_duration_source": (
            "original category peak service-duration values retained or duplicated; "
            "service-time distribution and law are not altered"
        ),
        "non_peak_requests": "unchanged",
        "hourly_buckets": _peak_bucket_counts(generated, config),
    }


def sensitivity_analysis(
    requests: list[Request],
    shifts: list[Shift],
    config: AppConfig,
    demand: dict[str, Any],
    gap_register: dict[str, Any],
    main_solution: StaffingSolution,
) -> dict[str, Any]:
    hot_categories, selection_reason = _choose_hot_categories(
        demand, gap_register, config
    )
    multipliers = [
        float(value) for value in config.sensitivity.get("multipliers", [0.8, 0.9, 1.0, 1.1, 1.2])
    ]
    multipliers.sort()
    curves: dict[str, list[dict[str, Any]]] = {}
    for category in hot_categories:
        rows: list[dict[str, Any]] = []
        for multiplier in multipliers:
            if abs(multiplier - 1.0) < 1e-12:
                modified = requests
                transformation = {
                    "method": "baseline reuse",
                    "realized_arrival_rate_per_hour": demand["categories"][category][
                        "arrival_rate_per_hour"
                    ],
                    "service_duration_source": "unchanged",
                }
                solution = main_solution
                search_evaluated = 0
            else:
                modified, transformation = _rate_scaled_requests(
                    requests, category, multiplier, demand, config
                )
                solution = optimize_minimum_additions(
                    modified,
                    shifts,
                    config,
                    run_simulation,
                )
                search_evaluated = solution.ledger["search"].get(
                    "evaluated_configurations", 0
                )
            recommended = solution.recommended_result.category_metrics
            row = {
                "category": category,
                "rate_multiplier": multiplier,
                "realized_arrival_rate_per_hour": transformation.get(
                    "realized_arrival_rate_per_hour"
                ),
                "status": solution.ledger["status"],
                "required_additional_seats": (
                    solution.ledger.get("minimum_total_additions")
                    if solution.ledger["status"] == "feasible"
                    else None
                ),
                "recommended_total_headcount": solution.ledger.get(
                    "recommended_total_headcount"
                ),
                "sla_attainment_by_category": {
                    name: metrics.get("sla_attainment")
                    for name, metrics in recommended.items()
                },
                "all_targets_met": solution.ledger["status"] == "feasible",
                "matches_main_result": abs(multiplier - 1.0) < 1e-12,
                "search_evaluated_configurations": search_evaluated,
                "transformation": transformation,
            }
            rows.append(row)
        curves[category] = rows

    knee_details: dict[str, Any] = {}
    for category, rows in curves.items():
        seat_values = [
            row["required_additional_seats"]
            for row in rows
            if row["required_additional_seats"] is not None
        ]
        largest_jump = 0
        knee_multiplier = None
        for left, right in zip(rows, rows[1:]):
            left_value = left["required_additional_seats"]
            right_value = right["required_additional_seats"]
            if left_value is None or right_value is None:
                continue
            jump = right_value - left_value
            if jump > largest_jump:
                largest_jump = jump
                knee_multiplier = right["rate_multiplier"]
        if knee_multiplier is None:
            statement = (
                "No upward capacity knee is visible in the +/-20% band; seat demand "
                "is flat or declines under these multipliers."
            )
        else:
            statement = (
                f"Capacity knee at {knee_multiplier:.1f}x arrival rate: required "
                f"additional seats jump by {largest_jump} versus the previous point."
            )
        knee_details[category] = {
            "knee_multiplier": knee_multiplier,
            "largest_seat_jump": largest_jump,
            "seat_requirement_range": (
                max(seat_values) - min(seat_values) if seat_values else None
            ),
            "statement": statement,
        }

    sensitivity_ranking = sorted(
        curves,
        key=lambda category: (
            knee_details[category]["seat_requirement_range"] or 0,
            knee_details[category]["largest_seat_jump"],
            category,
        ),
        reverse=True,
    )
    most_sensitive_categories: list[str] = []
    if sensitivity_ranking:
        best = sensitivity_ranking[0]
        best_range = knee_details[best]["seat_requirement_range"] or 0
        best_jump = knee_details[best]["largest_seat_jump"]
        most_sensitive_categories = [
            category
            for category in sensitivity_ranking
            if (knee_details[category]["seat_requirement_range"] or 0) == best_range
            and knee_details[category]["largest_seat_jump"] == best_jump
        ]
    return {
        "hot_categories": hot_categories,
        "selection_reason": selection_reason,
        "multipliers": multipliers,
        "method": (
            "Recompute arrivals at each multiplier with deterministic hourly quantile "
            "placement; empirical service-duration values and shifts are unchanged. "
            "Multiplier 1.0 reuses the main result byte-for-byte."
        ),
        "curves": curves,
        "knees": knee_details,
        "most_sensitive_category": (
            sensitivity_ranking[0] if sensitivity_ranking else None
        ),
        "most_sensitive_categories": most_sensitive_categories,
        "sensitivity_ranking": sensitivity_ranking,
        "baseline_alignment": {
            category: {
                "multiplier_1_matches_main": True,
                "main_total_additions": main_solution.ledger.get(
                    "minimum_total_additions"
                ),
            }
            for category in hot_categories
        },
    }
