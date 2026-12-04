"""Benefit report against the fixed all-index baseline."""

from __future__ import annotations

from typing import Any

from .config import format_hhmm
from .costing import full_index_baseline


def _driver(read_component: float, maintenance_component: float,
            total_benefit: float) -> str:
    if total_benefit <= 0:
        return "none"
    if read_component > 0 and maintenance_component > 0:
        if read_component > maintenance_component * 1.5:
            return "read_cost_reduction"
        if maintenance_component > read_component * 1.5:
            return "maintenance_cost_reduction"
        return "mixed"
    if read_component > 0:
        return "read_cost_reduction"
    if maintenance_component > 0:
        return "maintenance_cost_reduction"
    return "none"


def build_report(config: dict[str, Any], stats_document: dict[str, Any],
                 selection_document: dict[str, Any],
                 verification: dict[str, Any],
                 incremental: dict[str, Any] | None) -> dict[str, Any]:
    stats_by_period = {
        item["period_id"]: item for item in stats_document["periods"]
    }
    selection_by_period = {
        item["period_id"]: item for item in selection_document["periods"]
    }
    baseline_ids = [
        candidate["id"] for candidate in config["index_candidates"]
    ]
    latency_unit = config["cost_model"]["latency_ms_per_cost_unit"]
    period_comparison = []
    cumulative = 0.0
    cumulative_read = 0.0
    cumulative_maintenance = 0.0

    for period in config["periods"]:
        period_id = period["id"]
        period_stats = stats_by_period[period_id]
        selection = selection_by_period[period_id]
        baseline = full_index_baseline(period_stats, config)
        segmented = selection["final_config_cost"]
        read_benefit_raw = baseline["read_cost"] - segmented["read_cost"]
        maintenance_benefit_raw = (
            baseline["maintenance_cost"] - segmented["maintenance_cost"]
        )
        read_component = (
            period_stats["load"]["read_weight"] * read_benefit_raw
        )
        maintenance_component = (
            period_stats["load"]["write_weight"] * maintenance_benefit_raw
        )
        total_benefit = baseline["total_cost"] - segmented["total_cost"]
        cumulative += total_benefit
        cumulative_read += read_component
        cumulative_maintenance += maintenance_component
        query_volume = max(float(segmented["query_volume"]), 1.0)
        period_comparison.append(
            {
                "period_id": period_id,
                "period_name": period["name"],
                "period_label": period["label"],
                "boundary": {
                    "start": period["start"],
                    "end": period["end"],
                    "start_hhmm": format_hhmm(period["start"]),
                    "end_hhmm": format_hhmm(period["end"]),
                },
                "record_count": period_stats["record_count"],
                "query_volume": segmented["query_volume"],
                "segmented_indexes": selection["final_selected"],
                "baseline_indexes": baseline_ids,
                "baseline": {
                    "read_cost": baseline["read_cost"],
                    "maintenance_cost": baseline["maintenance_cost"],
                    "total_cost": baseline["total_cost"],
                    "active_index_count": baseline["selected_count"],
                    "query_latency_estimate_ms": round(
                        baseline["read_cost"] / query_volume * latency_unit, 8
                    ),
                },
                "segmented": {
                    "read_cost": segmented["read_cost"],
                    "maintenance_cost": segmented["maintenance_cost"],
                    "total_cost": segmented["total_cost"],
                    "active_index_count": segmented["selected_count"],
                    "query_latency_estimate_ms": round(
                        segmented["read_cost"] / query_volume * latency_unit, 8
                    ),
                },
                "benefit": {
                    "read_cost_units": round(read_benefit_raw, 8),
                    "maintenance_cost_units": round(maintenance_benefit_raw, 8),
                    "weighted_read_component": round(read_component, 8),
                    "weighted_maintenance_component": round(
                        maintenance_component, 8
                    ),
                    "total_cost_units": round(total_benefit, 8),
                    "cumulative_total_cost_units": round(cumulative, 8),
                    "driver": _driver(
                        read_component,
                        maintenance_component,
                        total_benefit,
                    ),
                },
            }
        )

    verification_ok = bool(verification.get("all_match"))
    incremental_consistent = (
        None if incremental is None else bool(incremental.get("consistent"))
    )
    non_negative_periods = all(
        item["benefit"]["total_cost_units"] >= -1e-8
        for item in period_comparison
    )
    adoption_reasons = [
        f"cumulative benefit {round(cumulative, 8)} > 0"
        if cumulative > 0
        else f"cumulative benefit {round(cumulative, 8)} <= 0",
        "all period benefits non-negative"
        if non_negative_periods
        else "one or more periods have negative benefit",
        "indexed query contents match no-index scans"
        if verification_ok
        else "query content verification failed",
    ]
    if incremental_consistent is None:
        adoption_reasons.append("incremental comparison not available")
    else:
        adoption_reasons.append(
            "incremental decisions match full recomputation"
            if incremental_consistent
            else "incremental decisions diverge from full recomputation"
        )
    adopt = (
        cumulative > 0
        and non_negative_periods
        and verification_ok
        and (incremental_consistent is True or incremental_consistent is None)
    )

    if cumulative_read > cumulative_maintenance * 1.5:
        overall_driver = "read_cost_reduction"
    elif cumulative_maintenance > cumulative_read * 1.5:
        overall_driver = "maintenance_cost_reduction"
    elif cumulative > 0:
        overall_driver = "mixed"
    else:
        overall_driver = "none"

    return {
        "seed": config["seed"],
        "baseline": {
            "name": "fixed_all_index",
            "indexes": baseline_ids,
            "description": "all declared candidate indexes active in every period",
        },
        "period_comparison": period_comparison,
        "cumulative": {
            "total_cost_units": round(cumulative, 8),
            "weighted_read_component": round(cumulative_read, 8),
            "weighted_maintenance_component": round(
                cumulative_maintenance, 8
            ),
            "driver": overall_driver,
        },
        "benefit_source_summary": {
            "driver": overall_driver,
            "read_cost_reduction_units": round(cumulative_read, 8),
            "maintenance_cost_reduction_units": round(
                cumulative_maintenance, 8
            ),
            "explanation": (
                "Positive read benefit comes from fewer active-index overheads and "
                "using a selective team prefix; positive maintenance benefit comes "
                "from not maintaining unused indexes, especially in night valleys."
            ),
        },
        "verification": {
            "all_match": verification_ok,
            "first_difference": verification.get("first_difference"),
        },
        "incremental": {
            "available": incremental is not None,
            "consistent": incremental_consistent,
            "first_divergence": (
                None if incremental is None else incremental.get("first_divergence")
            ),
        },
        "recommendation": {
            "adopt_segmented_config": adopt,
            "reasons": adoption_reasons,
        },
    }


def render_markdown(report: dict[str, Any], config: dict[str, Any],
                    selection_document: dict[str, Any],
                    switch_plan: dict[str, Any]) -> str:
    lines = [
        "# Ground Support Index Selection Report",
        "",
        f"- Seed: `{config['seed']}`",
        f"- Period model: half-open `[start, end)` logical minutes",
        f"- Adoption recommendation: `{report['recommendation']['adopt_segmented_config']}`",
        f"- Benefit driver: `{report['benefit_source_summary']['driver']}`",
        "",
        "## Per-period comparison",
        "",
        "| Period | Final indexes | Baseline total | Segmented total | Benefit | Read component | Maintenance component | Driver | Cumulative |",
        "|---|---|---:|---:|---:|---:|---:|---|---:|",
    ]
    for item in report["period_comparison"]:
        indexes = ", ".join(item["segmented_indexes"]) or "(none: full scan)"
        lines.append(
            "| {pid} {label} | {idx} | {bt:.4f} | {st:.4f} | {benefit:.4f} | "
            "{read:.4f} | {maint:.4f} | {driver} | {cum:.4f} |".format(
                pid=item["period_id"],
                label=item["period_label"],
                idx=indexes,
                bt=item["baseline"]["total_cost"],
                st=item["segmented"]["total_cost"],
                benefit=item["benefit"]["total_cost_units"],
                read=item["benefit"]["weighted_read_component"],
                maint=item["benefit"]["weighted_maintenance_component"],
                driver=item["benefit"]["driver"],
                cum=item["benefit"]["cumulative_total_cost_units"],
            )
        )
    lines.extend(
        [
            "",
            "## Acceptance checks",
            "",
            f"- No-index query content verification: `{report['verification']['all_match']}`",
            f"- Incremental/full decision comparison: `{report['incremental']['consistent']}`",
            "",
            "## Selected period configurations",
            "",
        ]
    )
    for selection in selection_document["periods"]:
        lines.append(
            f"- `{selection['period_id']}`: "
            f"{', '.join(selection['final_selected']) or '(none: full scan)'}; "
            f"pruned: {', '.join(item['index_id'] for item in selection['pruned']) or '(none)'}"
        )
    lines.extend(["", "## Switching summary", ""])
    for transition in switch_plan["transitions"]:
        lines.append(
            f"- `{transition['from_period']} -> {transition['to_period']}` at "
            f"{transition['cutover_hhmm']}: builds "
            f"{', '.join(transition['build_indexes']) or '(none)'}; "
            f"build cost {transition['total_build_cost']:.4f}"
        )
    lines.append("")
    return "\n".join(lines)
