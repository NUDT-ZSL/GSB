"""Frequency aggregation and exact finite-horizon theory calculations."""

from __future__ import annotations

from typing import Any

import numpy as np

from .model import Event, RarePolicy


def aggregate_counts(
    records: list[dict[str, Any]], events: list[Event]
) -> np.ndarray:
    index_by_id = {event.event_id: index for index, event in enumerate(events)}
    selected_indices = np.asarray(
        [index_by_id[record["selected_event_id"]] for record in records],
        dtype=np.int64,
    )
    return np.bincount(selected_indices, minlength=len(events))


def expected_forced_draws(
    draws: int, threshold: int, common_probability: float
) -> float:
    """Expected number of guaranteed draws in a finite horizon.

    A cycle starts after a rare result. Its next rare result is natural after
    ``l <= N`` common draws with probability ``q**(l-1)*(1-q)``, or guaranteed
    after ``N`` common draws followed by the pity draw with probability
    ``q**N``. The renewal recurrence below sums the probability that each round
    is the long, guaranteed terminal of such a cycle.
    """
    n = draws
    n_threshold = threshold
    q = float(common_probability)

    if n <= n_threshold or q <= 0.0:
        return 0.0
    if q >= 1.0:
        return float(n)

    renewal_mass = [0.0] * (n + 1)
    renewal_mass[0] = 1.0
    weighted_history = 1.0
    long_cycle_probability = q**n_threshold
    rare_probability = 1.0 - q
    expected_forced = 0.0

    for round_index in range(1, n + 1):
        renewal_at_round = rare_probability * weighted_history
        forced_probability_at_round = 0.0

        if round_index >= n_threshold + 1:
            forced_probability_at_round = (
                long_cycle_probability
                * renewal_mass[round_index - n_threshold - 1]
            )
            renewal_at_round += forced_probability_at_round
            expected_forced += forced_probability_at_round

        renewal_mass[round_index] = renewal_at_round

        next_history = renewal_at_round + q * weighted_history
        if round_index >= n_threshold:
            next_history -= (
                long_cycle_probability * renewal_mass[round_index - n_threshold]
            )
        weighted_history = next_history

    return max(0.0, min(float(n), expected_forced))


def long_run_forced_rate(threshold: int, common_probability: float) -> float:
    q = float(common_probability)
    if q >= 1.0:
        return 0.0
    if q <= 0.0:
        return 0.0

    q_power_n = q**threshold
    expected_cycle_length = (1.0 - q ** (threshold + 1)) / (1.0 - q)
    return q_power_n / expected_cycle_length


def _deviation_metrics(
    actual_count: int,
    actual_frequency: float,
    expected_count: float,
    expected_probability: float,
    tolerance: float,
    tolerance_mode: str,
) -> dict[str, Any]:
    absolute_count_deviation = abs(actual_count - expected_count)
    absolute_frequency_deviation = abs(actual_frequency - expected_probability)

    if expected_count > 0.0:
        relative_deviation = absolute_count_deviation / expected_count
        if tolerance_mode == "absolute_frequency":
            within_tolerance = absolute_frequency_deviation <= tolerance
        else:
            within_tolerance = relative_deviation <= tolerance
        status = "within_tolerance" if within_tolerance else "outside_tolerance"
        relative_value: float | None = float(relative_deviation)
    else:
        relative_value = None
        within_tolerance = actual_count == 0
        status = "zero_expected_ok" if actual_count == 0 else "zero_expected_observed"

    return {
        "theoretical_probability": float(expected_probability),
        "expected_count": float(expected_count),
        "absolute_count_deviation": float(absolute_count_deviation),
        "absolute_frequency_deviation": float(absolute_frequency_deviation),
        "relative_deviation": relative_value,
        "within_tolerance": bool(within_tolerance),
        "tolerance_status": status,
    }


def build_frequency_report(
    *,
    simulation: dict[str, Any],
    events: list[Event],
    policy: RarePolicy,
    tolerance: float,
    event_pool_sha256: str,
    tolerance_mode: str = "relative",
) -> dict[str, Any]:
    records = simulation["records"]
    draws = int(simulation["draws"])
    threshold = int(simulation["threshold"])
    counts = aggregate_counts(records, events)
    weights = np.asarray([event.weight for event in events], dtype=np.int64)
    total_weight = int(weights.sum())
    rare_mask = np.asarray(
        [event.event_id in policy.rare_ids for event in events], dtype=bool
    )
    rare_weight_total = int(weights[rare_mask].sum())
    common_weight_total = total_weight - rare_weight_total

    if policy.enabled and rare_weight_total > 0 and total_weight > 0:
        common_probability = common_weight_total / total_weight
        expected_forced_count = expected_forced_draws(
            draws, threshold, common_probability
        )
        theory_enabled = True
        long_run_rate = long_run_forced_rate(threshold, common_probability)
    else:
        common_probability = common_weight_total / total_weight if total_weight else 0.0
        expected_forced_count = 0.0
        theory_enabled = False
        long_run_rate = 0.0

    expected_normal_draws = float(draws - expected_forced_count)
    rows: list[dict[str, Any]] = []

    for index, event in enumerate(events):
        actual_count = int(counts[index])
        actual_frequency = actual_count / draws
        base_probability = event.weight / total_weight
        expected_no_pity = draws * base_probability

        no_pity_metrics = _deviation_metrics(
            actual_count,
            actual_frequency,
            expected_no_pity,
            base_probability,
            tolerance,
            tolerance_mode,
        )

        if theory_enabled and event.event_id in policy.rare_ids:
            guaranteed_probability = event.weight / rare_weight_total
            expected_pity = (
                expected_normal_draws * base_probability
                + expected_forced_count * guaranteed_probability
            )
        else:
            guaranteed_probability = 0.0
            expected_pity = expected_normal_draws * base_probability
            if not theory_enabled:
                expected_pity = expected_no_pity

        pity_probability = expected_pity / draws
        pity_metrics = _deviation_metrics(
            actual_count,
            actual_frequency,
            expected_pity,
            pity_probability,
            tolerance,
            tolerance_mode,
        )

        rows.append(
            {
                "event_id": event.event_id,
                "name": event.name,
                "rarity": event.rarity,
                "in_rare_set": event.event_id in policy.rare_ids,
                "base_weight": event.weight,
                "normal_branch_effective_weight": event.weight,
                "guaranteed_branch_effective_weight": (
                    event.weight if event.event_id in policy.rare_ids else 0
                ),
                "actual_count": actual_count,
                "actual_frequency": actual_frequency,
                "no_pity": no_pity_metrics,
                "pity_adjusted": pity_metrics,
            }
        )

    outside_pity = [
        row["event_id"]
        for row in rows
        if row["pity_adjusted"]["tolerance_status"] == "outside_tolerance"
    ]
    outside_no_pity = [
        row["event_id"]
        for row in rows
        if row["no_pity"]["tolerance_status"] == "outside_tolerance"
    ]
    max_relative = max(
        (
            row["pity_adjusted"]["relative_deviation"]
            for row in rows
            if row["pity_adjusted"]["relative_deviation"] is not None
        ),
        default=None,
    )

    return {
        "schema_version": "1.0",
        "report_type": "frequency_deviation",
        "seed": simulation["seed"],
        "threshold": threshold,
        "draws": draws,
        "tolerance": tolerance,
        "tolerance_mode": tolerance_mode,
        "tolerance_metric": (
            "absolute_frequency_deviation"
            if tolerance_mode == "absolute_frequency"
            else "relative_count_deviation_against_pity_adjusted_expectation"
        ),
        "event_pool_sha256": event_pool_sha256,
        "event_pool_total_weight": total_weight,
        "rare_policy": {
            "source": policy.source,
            "rare_event_ids": sorted(policy.rare_ids),
            "enabled": policy.enabled,
            "rare_weight_total": rare_weight_total,
            "common_weight_total": common_weight_total,
        },
        "theory_model": {
            "model": "finite_horizon_branch_mixture_with_renewal_forced_count",
            "pity_model_enabled": theory_enabled,
            "common_probability_in_normal_draw": common_probability,
            "expected_normal_draws": expected_normal_draws,
            "expected_forced_draws": expected_forced_count,
            "long_run_forced_draw_rate": long_run_rate,
            "formula_no_pity": "P_i^0 = w_i / sum(w); E_i^0 = draws * P_i^0",
            "formula_pity_adjusted": (
                "E_i^G = (draws - B) * w_i/W + B * (w_i/W_R if rare else 0); "
                "B = expected guaranteed draws in this finite horizon"
            ),
            "difference_source": (
                "保底轮在计数器达到 N 后只从稀有集合按基础权重抽取，"
                "把该轮分布从全事件基础权重分布替换为稀有子集条件分布，"
                "并强制结果属于稀有集合；因此稀有事件的修正期望通常高于无保底口径，"
                "普通事件只在普通轮获得计数，其修正期望为普通轮数乘以基础概率。"
                "有限运行起点和截断也使 B 不同于长期稳态触发率。"
            ),
        },
        "summary": {
            "event_count": len(events),
            "positive_weight_event_count": int((weights > 0).sum()),
            "zero_weight_event_count": int((weights == 0).sum()),
            "actual_total_count": int(counts.sum()),
            "outside_tolerance_event_ids": outside_pity,
            "outside_no_pity_tolerance_event_ids": outside_no_pity,
            "max_pity_relative_deviation": max_relative,
            "warning_count": len(simulation["warnings"]),
        },
        "events": rows,
        "warnings": simulation["warnings"],
    }
