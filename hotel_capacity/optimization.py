from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator

from .config import AppConfig
from .models import Request, Shift, SimulationResult


Simulator = Callable[
    [list[Request], list[Shift], AppConfig, dict[str, int] | None],
    SimulationResult,
]


@dataclass
class StaffingSolution:
    ledger: dict[str, Any]
    recommended_result: SimulationResult
    baseline_result: SimulationResult


def _required_categories(result: SimulationResult) -> list[str]:
    return [
        category
        for category, metrics in result.category_metrics.items()
        if metrics.get("requests", 0) > 0
    ]


def _failure_details(
    result: SimulationResult, config: AppConfig
) -> dict[str, dict[str, Any]]:
    failures: dict[str, dict[str, Any]] = {}
    for category in _required_categories(result):
        metrics = result.category_metrics[category]
        target = config.categories[category].sla_target
        attainment = metrics.get("sla_attainment")
        if attainment is None or attainment < target - 1e-12:
            failures[category] = {
                "category": category,
                "sla_attainment": attainment,
                "sla_target": target,
                "shortfall": (
                    None if attainment is None else max(0.0, target - attainment)
                ),
                "unresolved_requests": metrics.get("unresolved_requests"),
            }
    return failures


def _minimum_margin(result: SimulationResult, config: AppConfig) -> float:
    required = _required_categories(result)
    if not required:
        return float("inf")
    margins = []
    for category in required:
        metrics = result.category_metrics[category]
        attainment = metrics.get("sla_attainment")
        if attainment is None:
            margins.append(-1.0)
        else:
            margins.append(
                (attainment - config.categories[category].sla_target)
                / config.categories[category].sla_target
            )
    return min(margins)


def _weak_compositions(
    total: int, slots: int, caps: list[int]
) -> Iterator[tuple[int, ...]]:
    if slots == 0:
        if total == 0:
            yield ()
        return
    if total < 0 or total > sum(caps):
        return
    if slots == 1:
        if 0 <= total <= caps[0]:
            yield (total,)
        return
    for value in range(min(caps[0], total) + 1):
        for rest in _weak_compositions(total - value, slots - 1, caps[1:]):
            yield (value,) + rest


def _allocation_dict(
    shifts: list[Shift], candidate_ids: list[str], values: tuple[int, ...]
) -> dict[str, int]:
    allocated = {shift_id: 0 for shift_id in (shift.shift_id for shift in shifts)}
    for shift_id, value in zip(candidate_ids, values):
        allocated[shift_id] = value
    return allocated


def _shift_recommendations(
    shifts: list[Shift], additions: dict[str, int], config: AppConfig
) -> list[dict[str, Any]]:
    rows = []
    for shift in sorted(shifts, key=lambda item: (item.start_minutes, item.shift_id)):
        extra = int(additions.get(shift.shift_id, 0))
        rows.append(
            {
                "shift_id": shift.shift_id,
                "start_minutes": shift.start_minutes,
                "end_minutes": shift.end_minutes,
                "skills": list(shift.skills),
                "current_headcount": shift.headcount,
                "recommended_addition": extra,
                "recommended_headcount": shift.headcount + extra,
                "covers_analysis_window": (
                    shift.start_minutes < config.analysis_end_minutes
                    and shift.end_minutes > config.analysis_origin_minutes
                ),
            }
        )
    return rows


def _metrics_snapshot(
    result: SimulationResult, config: AppConfig
) -> dict[str, dict[str, Any]]:
    return {
        category: {
            "requests": metrics.get("requests"),
            "mean_wait_minutes": metrics.get("mean_wait_minutes"),
            "p50_wait_minutes": metrics.get("wait_quantiles_minutes", {}).get("p50"),
            "p90_wait_minutes": metrics.get("wait_quantiles_minutes", {}).get("p90"),
            "p95_wait_minutes": metrics.get("wait_quantiles_minutes", {}).get("p95"),
            "sla_attainment": metrics.get("sla_attainment"),
            "sla_target": config.categories[category].sla_target,
            "sla_met": metrics.get("sla_met"),
            "unresolved_requests": metrics.get("unresolved_requests"),
        }
        for category, metrics in result.category_metrics.items()
    }


def optimize_minimum_additions(
    requests: list[Request],
    shifts: list[Shift],
    config: AppConfig,
    simulate: Simulator,
    baseline_result: SimulationResult | None = None,
) -> StaffingSolution:
    baseline = baseline_result or simulate(requests, shifts, config, None)
    baseline_failures = _failure_details(baseline, config)
    base_ledger: dict[str, Any] = {
        "sla_targets": {
            category: spec.sla_target for category, spec in config.categories.items()
        },
        "sla_wait_minutes": {
            category: spec.sla_wait_minutes
            for category, spec in config.categories.items()
        },
        "baseline": _metrics_snapshot(baseline, config),
        "baseline_failures": baseline_failures,
        "max_total_additions": config.max_total_additions,
        "max_addition_per_shift": config.max_addition_per_shift,
    }
    if not baseline_failures:
        additions = {shift.shift_id: 0 for shift in shifts}
        ledger = {
            **base_ledger,
            "status": "feasible",
            "method": "no_search_required",
            "optimal_within_model": True,
            "recommended_additions_per_shift": additions,
            "recommended_shifts": _shift_recommendations(shifts, additions, config),
            "total_additions": 0,
            "minimum_total_additions": 0,
            "current_total_headcount": sum(shift.headcount for shift in shifts),
            "recommended_total_headcount": sum(shift.headcount for shift in shifts),
            "unreachable_categories": [],
            "reason": "All peak-window category SLAs are already met.",
            "search": {"evaluated_configurations": 1, "budget_exhausted": False},
        }
        return StaffingSolution(ledger, baseline, baseline)

    relevant_shifts = [
        shift
        for shift in shifts
        if shift.end_minutes > config.analysis_origin_minutes
        and shift.start_minutes < config.simulation_end_minutes
    ]
    candidate_ids = [shift.shift_id for shift in relevant_shifts]
    caps = [
        min(
            config.max_addition_per_shift,
            config.max_total_additions,
        )
        for _ in candidate_ids
    ]
    cap_total = min(config.max_total_additions, sum(caps))
    all_shift_ids = [shift.shift_id for shift in shifts]
    evaluated = 0
    budget_exhausted = False
    best_feasible: dict[str, Any] | None = None
    best_by_margin: dict[str, Any] | None = None
    evaluated_cache: dict[tuple[int, ...], SimulationResult] = {}

    def evaluate(values: tuple[int, ...]) -> SimulationResult:
        nonlocal evaluated
        cached = evaluated_cache.get(values)
        if cached is not None:
            return cached
        evaluated += 1
        additions = _allocation_dict(shifts, candidate_ids, values)
        result = simulate(requests, shifts, config, additions)
        evaluated_cache[values] = result
        return result

    candidate_ledger = [
        {
            "shift_id": shift.shift_id,
            "skills": list(shift.skills),
            "start_minutes": shift.start_minutes,
            "end_minutes": shift.end_minutes,
            "headcount": shift.headcount,
        }
        for shift in relevant_shifts
    ]
    base_ledger["search_candidates"] = candidate_ledger
    base_ledger["search_filter"] = (
        "All shifts ending after the analysis-window start are eligible, including "
        "indirect relief from shifts that support a non-failing category. Shifts that "
        "end before the first peak arrival cannot affect any peak wait and are excluded."
    )

    if not relevant_shifts:
        ledger = {
            **base_ledger,
            "status": "unreachable",
            "method": "exact_monotone_composition_search",
            "optimal_within_model": True,
            "recommended_additions_per_shift": {
                shift.shift_id: 0 for shift in shifts
            },
            "recommended_shifts": _shift_recommendations(
                shifts, {shift.shift_id: 0 for shift in shifts}, config
            ),
            "total_additions": 0,
            "minimum_total_additions": None,
            "current_total_headcount": sum(shift.headcount for shift in shifts),
            "recommended_total_headcount": sum(shift.headcount for shift in shifts),
            "unreachable_categories": list(baseline_failures),
            "unreachable_reasons": {
                category: "no shift after peak start declares a skill for a failing category"
                for category in baseline_failures
            },
            "reason": "No admissible shift can receive capacity for the failing categories.",
            "search": {
                "evaluated_configurations": 1,
                "budget_exhausted": False,
            },
        }
        return StaffingSolution(ledger, baseline, baseline)

    stop_search = False
    for total in range(1, cap_total + 1):
        if stop_search:
            break
        feasible_at_total: list[tuple[float, tuple[int, ...], SimulationResult]] = []
        for values in _weak_compositions(total, len(candidate_ids), caps):
            if evaluated >= config.search_max_nodes:
                budget_exhausted = True
                stop_search = True
                break
            result = evaluate(values)
            margin = _minimum_margin(result, config)
            if best_by_margin is None or margin > best_by_margin["margin"]:
                best_by_margin = {
                    "margin": margin,
                    "values": values,
                    "result": result,
                }
            if not _failure_details(result, config):
                feasible_at_total.append((margin, values, result))
        if feasible_at_total:
            margin, values, result = max(
                feasible_at_total,
                key=lambda item: (item[0], tuple(-value for value in item[1])),
            )
            additions = _allocation_dict(shifts, candidate_ids, values)
            best_feasible = {
                "margin": margin,
                "values": values,
                "result": result,
                "additions": additions,
                "total": total,
            }
            break

    if best_feasible is not None:
        additions = best_feasible["additions"]
        result = best_feasible["result"]
        ledger = {
            **base_ledger,
            "status": "feasible",
            "method": "exact_monotone_composition_search",
            "optimal_within_model": not budget_exhausted,
            "recommended_additions_per_shift": additions,
            "recommended_shifts": _shift_recommendations(shifts, additions, config),
            "total_additions": best_feasible["total"],
            "minimum_total_additions": best_feasible["total"],
            "current_total_headcount": sum(shift.headcount for shift in shifts),
            "recommended_total_headcount": (
                sum(shift.headcount for shift in shifts) + best_feasible["total"]
            ),
            "recommended_metrics": _metrics_snapshot(result, config),
            "remaining_failures": _failure_details(result, config),
            "unreachable_categories": [],
            "reason": (
                "Smallest total addition count whose best distribution satisfies all "
                "peak-window category SLAs."
            ),
            "search": {
                "evaluated_configurations": evaluated,
                "budget_exhausted": budget_exhausted,
                "minimum_total_additions": best_feasible["total"],
            },
        }
        return StaffingSolution(ledger, result, baseline)

    best = best_by_margin
    if best is not None:
        additions = _allocation_dict(shifts, candidate_ids, best["values"])
        result = best["result"]
    else:
        additions = {
            shift_id: (
                min(
                    config.max_addition_per_shift,
                    config.max_total_additions // max(1, len(candidate_ids)),
                )
                if shift_id in candidate_ids
                else 0
            )
            for shift_id in all_shift_ids
        }
        result = simulate(requests, shifts, config, additions)
        evaluated += 1
    failures = _failure_details(result, config)
    status = (
        "search_incomplete" if budget_exhausted else "unreachable_within_cap"
    )
    ledger = {
        **base_ledger,
        "status": status,
        "method": "exact_monotone_composition_search",
        "optimal_within_model": not budget_exhausted,
        "recommended_additions_per_shift": additions,
        "recommended_shifts": _shift_recommendations(shifts, additions, config),
        "total_additions": sum(additions.values()),
        "minimum_total_additions": None,
        "current_total_headcount": sum(shift.headcount for shift in shifts),
        "recommended_total_headcount": (
            sum(shift.headcount for shift in shifts) + sum(additions.values())
        ),
        "best_effort_metrics": _metrics_snapshot(result, config),
        "unreachable_categories": list(failures),
        "unreachable_reasons": {
            category: (
                f"still below target after the admission cap; attainment="
                f"{data['sla_attainment']}, target={data['sla_target']}"
            )
            for category, data in failures.items()
        },
        "reason": (
            "No allocation within max_total_additions satisfies every category SLA."
            if not budget_exhausted
            else "The exact search budget ended before feasibility could be proven."
        ),
        "search": {
            "evaluated_configurations": evaluated,
            "budget_exhausted": budget_exhausted,
            "cap_total_additions": cap_total,
        },
    }
    return StaffingSolution(ledger, result, baseline)
