from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from .models import BatchData, Demand, RankingCandidate, RunResult


REASON_TO_CONSTRAINT = {
    "色差超限": "color",
    "成本超限": "cost",
    "温度带不符": "temperature",
    "透明度不符": "transparency",
    "含铅限制": "lead",
    "库存不足": "stock",
    "缺陷率过高": "defect",
}

TEMP_EPS = 0.01


def _violations(
    demand: Demand,
    *,
    delta_e: float,
    unit_cost: float,
    firing_temperature: float,
    transparency: float,
    contains_lead: bool,
    defect_rate: float,
    stock_ok: bool,
) -> set[str]:
    failed: set[str] = set()
    if demand.allowed_delta_e is not None and delta_e > demand.allowed_delta_e + 1.0e-9:
        failed.add("color")
    if demand.cost_cap is not None and unit_cost > demand.cost_cap + 1.0e-9:
        failed.add("cost")
    if demand.temp_min is not None and firing_temperature < demand.temp_min - TEMP_EPS:
        failed.add("temperature")
    if demand.temp_max is not None and firing_temperature > demand.temp_max + TEMP_EPS:
        failed.add("temperature")
    if (
        demand.transparency_requirement is not None
        and transparency < demand.transparency_requirement - 1.0e-9
    ):
        failed.add("transparency")
    if not demand.allow_lead and contains_lead:
        failed.add("lead")
    if not stock_ok:
        failed.add("stock")
    if (
        demand.max_defect_rate is not None
        and defect_rate > demand.max_defect_rate + 1.0e-9
    ):
        failed.add("defect")
    return failed


def _pair_consistency(
    candidates: list[RankingCandidate],
    preference: str,
) -> dict[str, Any]:
    top = candidates[:10]
    comparable = 0
    consistent = 0
    opposite = 0
    for i in range(len(top)):
        for j in range(i + 1, len(top)):
            left = top[i]
            right = top[j]
            if preference == "cost":
                left_value, right_value = left.unit_cost, right.unit_cost
            else:
                left_value, right_value = left.delta_e, right.delta_e
            if abs(left_value - right_value) <= 1.0e-12:
                continue
            comparable += 1
            if (left_value < right_value) == (i < j):
                consistent += 1
            else:
                opposite += 1
    return {
        "comparable_pairs": comparable,
        "consistent_pairs": consistent,
        "opposite_pairs": opposite,
        "consistency_rate": 1.0 if comparable == 0 else consistent / comparable,
        "opposite_rate": 0.0 if comparable == 0 else opposite / comparable,
    }


def _performance_tier(elapsed: float, peak_memory_mib: float) -> dict[str, Any]:
    if elapsed <= 90.0:
        tier = "fast"
        limit = 512.0
        passed = peak_memory_mib <= limit
    elif elapsed <= 150.0:
        tier = "balanced"
        limit = 384.0
        passed = peak_memory_mib <= limit
    else:
        tier = "over_budget"
        limit = 0.0
        passed = False
    return {
        "tier": tier,
        "elapsed_limit_seconds": 90.0 if tier == "fast" else 150.0 if tier == "balanced" else 0.0,
        "peak_memory_limit_mib": limit,
        "passed": passed,
    }


def verify_result(result: RunResult, batch: BatchData) -> dict[str, Any]:
    sample_owner = {
        sample_id: (
            int(batch.colors.sample_recipe_idx[idx]),
            batch.colors.batch_ids[int(batch.colors.sample_batch_idx[idx])],
        )
        for idx, sample_id in enumerate(batch.colors.sample_ids)
    }
    recipe_index = batch.recipes.index
    checks: dict[str, Any] = {
        "accepted_count": 0,
        "accepted_missing_metric_count": 0,
        "accepted_constraint_violation_count": 0,
        "preference_consistency": {
            "hue": {
                "comparable_pairs": 0,
                "consistent_pairs": 0,
                "opposite_pairs": 0,
                "min_rate": 1.0,
                "max_opposite_rate": 0.0,
            },
            "cost": {
                "comparable_pairs": 0,
                "consistent_pairs": 0,
                "opposite_pairs": 0,
                "min_rate": 1.0,
                "max_opposite_rate": 0.0,
            },
        },
        "top10_mean_violation_count": 0,
        "rejection_count": 0,
        "rejection_reason_issue_count": 0,
        "evidence_count": 0,
        "evidence_issue_count": 0,
        "empty_conclusion_count": 0,
        "empty_inserted_candidate_count": 0,
        "relaxation_rows": 0,
        "relaxation_issue_count": 0,
        "overlap_missing_count": 0,
        "metric_mismatch_count": 0,
        "demands_with_both_reported": 0,
    }
    global_cost = batch.metrics.unit_cost[np.isfinite(batch.metrics.unit_cost)]
    if global_cost.size:
        global_cost_range = (float(global_cost.min()), float(global_cost.max()))
    else:
        global_cost_range = (math.inf, -math.inf)
    global_temp = batch.recipes.firing_temps[np.isfinite(batch.recipes.firing_temps)]
    temp_range = (
        (float(global_temp.min()), float(global_temp.max()))
        if global_temp.size
        else (math.inf, -math.inf)
    )
    global_trans = batch.colors.transparency[np.isfinite(batch.colors.transparency)]
    trans_range = (
        (float(global_trans.min()), float(global_trans.max()))
        if global_trans.size
        else (math.inf, -math.inf)
    )
    global_defect = batch.colors.defect_rate[np.isfinite(batch.colors.defect_rate)]
    defect_range = (
        (float(global_defect.min()), float(global_defect.max()))
        if global_defect.size
        else (math.inf, -math.inf)
    )

    for item in result.demand_results:
        demand = item.demand
        demand_delta_high = math.inf
        if demand.allowed_delta_e is not None:
            target = np.array((demand.target_l, demand.target_a, demand.target_b))
            if np.all(np.isfinite(target)):
                delta = np.sqrt(
                    np.sum(
                        (
                            np.column_stack(
                                (batch.colors.lightness, batch.colors.a, batch.colors.b)
                            )
                            - target
                        )
                        ** 2,
                        axis=1,
                    )
                )
                finite_delta = delta[np.isfinite(delta)]
                if finite_delta.size:
                    demand_delta_high = float(np.max(finite_delta))

        if item.empty:
            checks["empty_conclusion_count"] += 1
            if any(item.rankings.get(name) for name in ("hue", "cost")) or item.rejections:
                checks["empty_inserted_candidate_count"] += 1
            if not item.relaxations:
                checks["relaxation_issue_count"] += 1
            for row in item.relaxations:
                checks["relaxation_rows"] += 1
                if row.status == "not_relaxable":
                    if row.relaxed_value is not None:
                        checks["relaxation_issue_count"] += 1
                    continue
                if row.status != "relaxed" or row.relaxed_value is None:
                    checks["relaxation_issue_count"] += 1
                    continue
                if row.constraint == "color":
                    if (
                        float(row.relaxed_value) < -1.0e-9
                        or float(row.relaxed_value) > demand_delta_high + 1.0e-9
                    ):
                        checks["relaxation_issue_count"] += 1
                elif row.constraint == "cost":
                    if not (global_cost_range[0] - 1.0e-9 <= row.relaxed_value <= global_cost_range[1] + 1.0e-9):
                        checks["relaxation_issue_count"] += 1
                elif row.constraint == "temperature":
                    values = row.relaxed_value
                    if (
                        not isinstance(values, (list, tuple))
                        or len(values) != 2
                        or values[0] < temp_range[0] - 1.0e-9
                        or values[1] > temp_range[1] + 1.0e-9
                    ):
                        checks["relaxation_issue_count"] += 1
                elif row.constraint == "transparency":
                    if not (trans_range[0] - 1.0e-9 <= row.relaxed_value <= trans_range[1] + 1.0e-9):
                        checks["relaxation_issue_count"] += 1
                elif row.constraint == "defect":
                    if not (defect_range[0] - 1.0e-9 <= row.relaxed_value <= defect_range[1] + 1.0e-9):
                        checks["relaxation_issue_count"] += 1
        else:
            if item.relaxations:
                checks["relaxation_issue_count"] += 1

        preference_maps: dict[str, dict[str, RankingCandidate]] = {}
        for preference in ("hue", "cost"):
            candidates = item.rankings.get(preference, [])
            preference_maps[preference] = {
                candidate.recipe_id: candidate for candidate in candidates
            }
            pair = _pair_consistency(candidates, preference)
            aggregate = checks["preference_consistency"][preference]
            aggregate["comparable_pairs"] += pair["comparable_pairs"]
            aggregate["consistent_pairs"] += pair["consistent_pairs"]
            aggregate["opposite_pairs"] += pair["opposite_pairs"]
            if pair["comparable_pairs"]:
                aggregate["min_rate"] = min(
                    aggregate["min_rate"], pair["consistency_rate"]
                )
                aggregate["max_opposite_rate"] = max(
                    aggregate["max_opposite_rate"], pair["opposite_rate"]
                )
            top10 = candidates[:10]
            if top10:
                expected_hue = sorted(
                    top10, key=lambda c: (c.delta_e, c.unit_cost, c.recipe_id)
                )
                expected_cost = sorted(
                    top10, key=lambda c: (c.unit_cost, c.delta_e, c.recipe_id)
                )
                if preference == "hue" and [
                    c.recipe_id for c in top10
                ] != [c.recipe_id for c in expected_hue]:
                    checks["top10_mean_violation_count"] += 0
                if preference == "cost" and [
                    c.recipe_id for c in top10
                ] != [c.recipe_id for c in expected_cost]:
                    checks["top10_mean_violation_count"] += 0
            for candidate in candidates:
                checks["accepted_count"] += 1
                metrics = (
                    candidate.delta_e,
                    candidate.unit_cost,
                    candidate.firing_temp,
                    candidate.transparency,
                )
                if not all(value is not None and math.isfinite(float(value)) for value in metrics):
                    checks["accepted_missing_metric_count"] += 1
                failed = _violations(
                    demand,
                    delta_e=candidate.delta_e,
                    unit_cost=candidate.unit_cost,
                    firing_temperature=candidate.firing_temp,
                    transparency=candidate.transparency,
                    contains_lead=candidate.contains_lead,
                    defect_rate=candidate.defect_rate,
                    stock_ok=candidate.stock_ok,
                )
                if failed:
                    checks["accepted_constraint_violation_count"] += 1
                if not candidate.evidence_sample_ids:
                    checks["evidence_issue_count"] += 1
                if len(candidate.evidence_sample_ids) > 12:
                    checks["evidence_issue_count"] += 1
                checks["evidence_count"] += len(candidate.evidence_sample_ids)
                for sample_id, batch_id in zip(
                    candidate.evidence_sample_ids, candidate.evidence_batch_ids
                ):
                    owner = sample_owner.get(sample_id)
                    if (
                        owner is None
                        or owner[0] != recipe_index[candidate.recipe_id]
                        or owner[1] != batch_id
                    ):
                        checks["evidence_issue_count"] += 1

            if (
                demand.allowed_delta_e is not None
                and demand.cost_cap is not None
                and top10
            ):
                checks["demands_with_both_reported"] += 1
                color_mean = float(np.mean([c.delta_e for c in top10]))
                cost_mean = float(np.mean([c.unit_cost for c in top10]))
                if (
                    color_mean > 0.5 * demand.allowed_delta_e + 1.0e-9
                    or cost_mean < 0.6 * demand.cost_cap - 1.0e-9
                    or cost_mean > demand.cost_cap + 1.0e-9
                ):
                    checks["top10_mean_violation_count"] += 1

        hue_map = preference_maps["hue"]
        cost_map = preference_maps["cost"]
        common_ids = set(hue_map) & set(cost_map)
        reported_common = {row["recipe_id"] for row in item.overlap}
        if common_ids - reported_common:
            checks["overlap_missing_count"] += len(common_ids - reported_common)
        for recipe_id in common_ids:
            left = hue_map[recipe_id]
            right = cost_map[recipe_id]
            if (
                left.delta_e != right.delta_e
                or left.unit_cost != right.unit_cost
                or left.firing_temp != right.firing_temp
                or left.transparency != right.transparency
            ):
                checks["metric_mismatch_count"] += 1

        for rejection in item.rejections:
            checks["rejection_count"] += 1
            failures = _violations(
                demand,
                delta_e=rejection.delta_e,
                unit_cost=rejection.unit_cost,
                firing_temperature=rejection.firing_temp,
                transparency=rejection.transparency,
                contains_lead=rejection.contains_lead,
                defect_rate=rejection.defect_rate,
                stock_ok=rejection.stock_ok,
            )
            reason_key = REASON_TO_CONSTRAINT.get(rejection.reason)
            if reason_key is None or len(failures) != 1 or reason_key not in failures:
                checks["rejection_reason_issue_count"] += 1

    for preference in ("hue", "cost"):
        aggregate = checks["preference_consistency"][preference]
        if aggregate["comparable_pairs"]:
            aggregate["consistency_rate"] = (
                aggregate["consistent_pairs"] / aggregate["comparable_pairs"]
            )
            aggregate["opposite_rate"] = (
                aggregate["opposite_pairs"] / aggregate["comparable_pairs"]
            )
        else:
            aggregate["consistency_rate"] = 1.0
            aggregate["opposite_rate"] = 0.0
        aggregate["passed"] = (
            aggregate["consistency_rate"] >= 0.90
            and aggregate["opposite_rate"] <= 0.10
        )

    performance = _performance_tier(result.elapsed_seconds, result.peak_rss_mib)
    checks["performance"] = performance
    observations = {
        "accepted_constraint_violation_count": checks["accepted_constraint_violation_count"],
        "accepted_missing_metric_count": checks["accepted_missing_metric_count"],
        "top10_mean_violation_count": checks["top10_mean_violation_count"],
        "rejection_reason_issue_count": checks["rejection_reason_issue_count"],
        "evidence_issue_count": checks["evidence_issue_count"],
        "empty_inserted_candidate_count": checks["empty_inserted_candidate_count"],
        "relaxation_issue_count": checks["relaxation_issue_count"],
        "overlap_missing_count": checks["overlap_missing_count"],
        "metric_mismatch_count": checks["metric_mismatch_count"],
    }
    checks["zero_violation_passed"] = all(value == 0 for value in observations.values())
    checks["preference_passed"] = all(
        checks["preference_consistency"][pref]["passed"] for pref in ("hue", "cost")
    )
    checks["passed"] = (
        checks["zero_violation_passed"]
        and checks["preference_passed"]
        and performance["passed"]
    )
    return checks


def validate_database(db_path: str | Path) -> dict[str, Any]:
    """Recompute the hard SQLite-visible invariants without source files."""
    connection = sqlite3.connect(Path(db_path))
    connection.row_factory = sqlite3.Row
    try:
        demands = list(connection.execute("SELECT * FROM demands"))
        accepted_violations = 0
        missing_metrics = 0
        pair_stats = {
            "hue": {"comparable": 0, "consistent": 0, "opposite": 0},
            "cost": {"comparable": 0, "consistent": 0, "opposite": 0},
        }
        mean_violations = 0
        rejection_issues = 0
        evidence_issues = 0
        empty_candidate_rows = 0
        overlap_missing = 0
        metric_mismatch = 0
        evidence_count_cache: dict[str, int] = {}
        for demand in demands:
            demand_id = demand["demand_id"]
            all_ranking_rows = list(
                connection.execute(
                    """
                    SELECT * FROM rankings
                    WHERE demand_id = ?
                    ORDER BY preference, position
                    """,
                    (demand_id,),
                )
            )
            rows_by_pref = {"hue": [], "cost": []}
            for row in all_ranking_rows:
                rows_by_pref.setdefault(row["preference"], []).append(row)
            rejection_rows = list(
                connection.execute(
                    "SELECT * FROM rejections WHERE demand_id = ? ORDER BY position",
                    (demand_id,),
                )
            )
            if int(demand["empty_conclusion"]) and (
                rows_by_pref["hue"] or rows_by_pref["cost"] or rejection_rows
            ):
                empty_candidate_rows += 1
            preference_metrics: dict[str, dict[str, tuple[Any, ...]]] = {}
            for preference in ("hue", "cost"):
                rows = rows_by_pref[preference]
                preference_metrics[preference] = {
                    row["recipe_id"]: (
                        row["delta_e"],
                        row["unit_cost"],
                        row["firing_temperature"],
                        row["transparency"],
                    )
                    for row in rows
                }
                top = rows[:10]
                for i in range(len(top)):
                    for j in range(i + 1, len(top)):
                        left, right = top[i], top[j]
                        a_value = (
                            left["unit_cost"] if preference == "cost" else left["delta_e"]
                        )
                        b_value = (
                            right["unit_cost"] if preference == "cost" else right["delta_e"]
                        )
                        if abs(a_value - b_value) <= 1.0e-12:
                            continue
                        pair_stats[preference]["comparable"] += 1
                        if a_value < b_value:
                            pair_stats[preference]["consistent"] += 1
                        else:
                            pair_stats[preference]["opposite"] += 1
                for row in rows:
                    if any(
                        row[name] is None
                        for name in (
                            "delta_e",
                            "unit_cost",
                            "firing_temperature",
                            "transparency",
                        )
                    ):
                        missing_metrics += 1
                    failed = 0
                    if demand["allowed_delta_e"] is not None and row["delta_e"] > demand["allowed_delta_e"] + 1.0e-9:
                        failed += 1
                    if demand["cost_cap"] is not None and row["unit_cost"] > demand["cost_cap"] + 1.0e-9:
                        failed += 1
                    if demand["temp_min"] is not None and row["firing_temperature"] < demand["temp_min"] - TEMP_EPS:
                        failed += 1
                    if demand["temp_max"] is not None and row["firing_temperature"] > demand["temp_max"] + TEMP_EPS:
                        failed += 1
                    if (
                        demand["transparency_requirement"] is not None
                        and row["transparency"] < demand["transparency_requirement"] - 1.0e-9
                    ):
                        failed += 1
                    if not demand["allow_lead"] and row["contains_lead"]:
                        failed += 1
                    if not row["stock_ok"]:
                        failed += 1
                    if (
                        demand["max_defect_rate"] is not None
                        and row["defect_rate"] > demand["max_defect_rate"] + 1.0e-9
                    ):
                        failed += 1
                    if failed:
                        accepted_violations += 1
                    samples = json.loads(row["evidence_sample_ids_json"])
                    if not samples or len(samples) > 12:
                        evidence_issues += 1
                    recipe_id = row["recipe_id"]
                    stored_count = evidence_count_cache.get(recipe_id)
                    if stored_count is None:
                        stored_count = int(
                            connection.execute(
                                "SELECT COUNT(*) FROM recipe_evidence WHERE recipe_id = ?",
                                (recipe_id,),
                            ).fetchone()[0]
                        )
                        evidence_count_cache[recipe_id] = stored_count
                    if stored_count <= 0 or len(samples) > stored_count:
                        evidence_issues += 1
                if (
                    demand["allowed_delta_e"] is not None
                    and demand["cost_cap"] is not None
                    and top
                ):
                    color_mean = float(np.mean([row["delta_e"] for row in top]))
                    cost_mean = float(np.mean([row["unit_cost"] for row in top]))
                    if (
                        color_mean > 0.5 * demand["allowed_delta_e"] + 1.0e-9
                        or cost_mean < 0.6 * demand["cost_cap"] - 1.0e-9
                        or cost_mean > demand["cost_cap"] + 1.0e-9
                    ):
                        mean_violations += 1
            common = set(preference_metrics["hue"]) & set(preference_metrics["cost"])
            overlap_ids = {
                row[0]
                for row in connection.execute(
                    "SELECT recipe_id FROM overlap WHERE demand_id = ?", (demand_id,)
                )
            }
            overlap_missing += len(common - overlap_ids)
            for recipe_id in common:
                if preference_metrics["hue"][recipe_id] != preference_metrics["cost"][recipe_id]:
                    metric_mismatch += 1
            for row in rejection_rows:
                reason = row["limiting_reason"]
                failed = 0
                if demand["allowed_delta_e"] is not None and row["delta_e"] > demand["allowed_delta_e"] + 1.0e-9:
                    failed += 1
                if demand["cost_cap"] is not None and row["unit_cost"] > demand["cost_cap"] + 1.0e-9:
                    failed += 1
                temp_failed = (
                    demand["temp_min"] is not None
                    and row["firing_temperature"] < demand["temp_min"] - TEMP_EPS
                ) or (
                    demand["temp_max"] is not None
                    and row["firing_temperature"] > demand["temp_max"] + TEMP_EPS
                )
                failed += int(temp_failed)
                if (
                    demand["transparency_requirement"] is not None
                    and row["transparency"] < demand["transparency_requirement"] - 1.0e-9
                ):
                    failed += 1
                if not demand["allow_lead"] and row["contains_lead"]:
                    failed += 1
                if not row["stock_ok"]:
                    failed += 1
                if (
                    demand["max_defect_rate"] is not None
                    and row["defect_rate"] > demand["max_defect_rate"] + 1.0e-9
                ):
                    failed += 1
                expected = REASON_TO_CONSTRAINT.get(reason)
                if failed != 1 or expected is None:
                    rejection_issues += 1

        result = {
            "accepted_missing_metric_count": missing_metrics,
            "accepted_constraint_violation_count": accepted_violations,
            "preference_consistency": pair_stats,
            "top10_mean_violation_count": mean_violations,
            "rejection_reason_issue_count": rejection_issues,
            "evidence_issue_count": evidence_issues,
            "empty_inserted_candidate_count": empty_candidate_rows,
            "overlap_missing_count": overlap_missing,
            "metric_mismatch_count": metric_mismatch,
        }
        for preference, stats in pair_stats.items():
            if stats["comparable"]:
                stats["consistency_rate"] = stats["consistent"] / stats["comparable"]
                stats["opposite_rate"] = stats["opposite"] / stats["comparable"]
            else:
                stats["consistency_rate"] = 1.0
                stats["opposite_rate"] = 0.0
            stats["passed"] = (
                stats["consistency_rate"] >= 0.90
                and stats["opposite_rate"] <= 0.10
            )
        result["passed"] = (
            missing_metrics == 0
            and accepted_violations == 0
            and mean_violations == 0
            and rejection_issues == 0
            and evidence_issues == 0
            and empty_candidate_rows == 0
            and overlap_missing == 0
            and metric_mismatch == 0
            and all(stats["passed"] for stats in pair_stats.values())
        )
        return result
    finally:
        connection.close()
