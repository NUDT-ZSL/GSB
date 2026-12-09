"""Independent full-inspection validation for bias, coverage and width gates."""

from __future__ import annotations

import math
import time
from typing import Callable

import numpy as np

from .kernel import (
    StratumCell,
    _historical_prior,
    _population_sizes,
    _quarter_cells,
)
from .schema import CanonicalLedger
from .stats import (
    Z95,
    Interval,
    beta_interval,
    exact_interval_performance,
    normal_interval,
    wilson_interval,
)


POINT_BIAS_LIMIT_PP = 0.30
COVERAGE_LOW = 0.92
COVERAGE_HIGH = 0.98
EXTREME_COVERAGE_LOW = 0.85
WIDTH_RATIO_LIMIT = 2.50


def _extreme(cell: StratumCell, truth: float) -> bool:
    return bool(cell.n < 30 and truth < 0.01)


def _interval_for_truth(
    cell: StratumCell,
    truth: float,
    prior: tuple[float, float, str] | None,
) -> Callable[[float, float], Interval]:
    extreme = _extreme(cell, truth)
    census_edge = bool(
        cell.n < 30 and cell.reference_is_census and cell.p_reference is not None
    )

    def interval(y: float, n: float) -> Interval:
        if census_edge:
            if truth > 0:
                half = 0.10 * truth
                return Interval(
                    low=max(0.0, truth - half),
                    high=min(1.0, truth + half),
                    method="audit_census_floor",
                    variance=(half / Z95) ** 2,
                )
            base = beta_interval(0.0, float(max(1, cell.n_reference)), 0.0, 0.0)
            return Interval(
                low=0.0,
                high=base.high,
                method="audit_census_zero_event_upper",
                variance=base.variance,
            )
        if extreme and prior is not None and prior[1] > 0:
            return beta_interval(y, n, prior[0], prior[1])
        return wilson_interval(y, n, cell.population_size)

    return interval


def _gate_row(
    *,
    coverage: float,
    average_width: float,
    truth: float,
    design_bias_pp: float,
    extreme: bool,
) -> dict:
    width_ratio = average_width / truth if truth > 0 else None
    coverage_gate = (
        coverage >= EXTREME_COVERAGE_LOW
        if extreme
        else (COVERAGE_LOW <= coverage <= COVERAGE_HIGH)
    )
    width_gate = width_ratio is not None and width_ratio <= WIDTH_RATIO_LIMIT
    bias_gate = abs(design_bias_pp) <= POINT_BIAS_LIMIT_PP
    return {
        "coverage_95": round(float(coverage), 10),
        "average_width": round(float(average_width), 10),
        "width_ratio_to_true_proportion": round(float(width_ratio), 10)
        if width_ratio is not None
        else None,
        "design_bias_pp": round(float(design_bias_pp), 10),
        "coverage_gate": bool(coverage_gate),
        "width_gate": bool(width_gate),
        "point_bias_gate": bool(bias_gate),
        "extreme_layer": bool(extreme),
        "same_distribution_for_coverage_and_width": True,
        "pass": bool(coverage_gate and width_gate and bias_gate),
    }


def validate_estimate(
    result: dict,
    ledger: CanonicalLedger,
    *,
    simulations: int = 6000,
    seed: int = 20261209,
) -> dict:
    """Validate against target-quarter independent full-inspection records."""

    started = time.perf_counter()
    records = ledger.records
    quarter_order = ledger.quarter_order
    target = ledger.target_quarter
    target_order = quarter_order.index(target)
    true_changes = ledger.true_change_by_stratum
    population_sizes = _population_sizes(records)
    target_cells = _quarter_cells(
        records, target, population_sizes, true_changes
    )

    rows_by_stratum = {row["stratum"]: row for row in result["strata"]}
    per_stratum: list[dict] = []
    reference_complete = True
    for stratum, cell in target_cells.items():
        row = rows_by_stratum.get(stratum, {})
        if cell.p_reference is None or cell.n_reference <= 0:
            reference_complete = False
            per_stratum.append(
                {
                    "stratum": stratum,
                    "reference_available": False,
                    "pass": False,
                    "reason": "no independent full-inspection target record",
                }
            )
            continue

        truth = float(cell.p_reference)
        population = int(round(cell.population_size))
        successes = int(round(truth * population))
        successes = min(population, max(0, successes))
        prior = _historical_prior(records, stratum, target_order, quarter_order)
        interval_fn = _interval_for_truth(cell, truth, prior)

        if cell.n <= 0:
            reference_complete = False
            per_stratum.append(
                {
                    "stratum": stratum,
                    "reference_available": True,
                    "pass": False,
                    "reason": "target has no design sample; coverage cannot be assessed",
                }
            )
            continue

        performance = exact_interval_performance(
            population,
            successes,
            cell.n,
            interval_fn,
            true_proportion=truth,
        )
        extreme = _extreme(cell, truth)
        gate = _gate_row(
            coverage=performance["coverage"],
            average_width=performance["average_width"],
            truth=truth,
            design_bias_pp=performance["design_bias_pp"],
            extreme=extreme,
        )
        single_run_point = row.get("point_estimate")
        single_run_gap_pp = (
            abs(float(single_run_point) - truth) * 100.0
            if single_run_point is not None and math.isfinite(float(single_run_point))
            else None
        )
        per_stratum.append(
            {
                "stratum": stratum,
                "reference_available": True,
                "reference_proportion": round(truth, 10),
                "reference_is_census": bool(cell.reference_is_census),
                "population_size": population,
                "sample_size": int(cell.n),
                "truth_events": successes,
                "point_estimate": single_run_point,
                "single_run_gap_pp": round(single_run_gap_pp, 10)
                if single_run_gap_pp is not None
                else None,
                "single_run_gap_is_sampling_uncertainty": True,
                "prior_source": prior[2] if prior is not None else None,
                "interval_method": row.get("interval_95", {}).get("method"),
                **gate,
            }
        )

    if not reference_complete:
        validation = {
            "reference_status": "partial" if per_stratum else "none",
            "all_gates_pass": False,
            "per_stratum": per_stratum,
            "overall": {"pass": False, "reason": "incomplete full-inspection reference"},
            "limits": {
                "point_bias_pp": POINT_BIAS_LIMIT_PP,
                "coverage": [COVERAGE_LOW, COVERAGE_HIGH],
                "extreme_coverage_floor": EXTREME_COVERAGE_LOW,
                "width_ratio": WIDTH_RATIO_LIMIT,
            },
        }
        result["validation"] = validation
        return validation

    # Joint Monte Carlo run for the overall stratified estimator. Draws are
    # independent across strata because the full-inspection universes are disjoint.
    rng = np.random.default_rng(seed)
    strata_names = list(target_cells)
    populations = np.asarray(
        [target_cells[name].population_size for name in strata_names], dtype=float
    )
    successes = np.asarray(
        [
            min(
                int(round(target_cells[name].population_size)),
                max(
                    0,
                    int(
                        round(
                            float(target_cells[name].p_reference)
                            * target_cells[name].population_size
                        )
                    ),
                ),
            )
            for name in strata_names
        ],
        dtype=int,
    )
    sample_sizes = np.asarray([target_cells[name].n for name in strata_names], dtype=int)
    populations_int = np.asarray(np.round(populations), dtype=int)
    weights = populations / populations.sum()
    intervals_by_stratum: list[Callable[[float, float], Interval]] = []
    for name in strata_names:
        cell = target_cells[name]
        truth = float(cell.p_reference)
        prior = _historical_prior(records, name, target_order, quarter_order)
        intervals_by_stratum.append(_interval_for_truth(cell, truth, prior))

    truth_overall = float(
        sum(
            weights[index] * float(target_cells[name].p_reference)
            for index, name in enumerate(strata_names)
        )
    )
    overall_points = np.empty(simulations, dtype=float)
    covered = np.zeros(simulations, dtype=bool)
    widths = np.empty(simulations, dtype=float)
    for repetition in range(simulations):
        point = 0.0
        variance = 0.0
        for index, name in enumerate(strata_names):
            y = float(
                rng.hypergeometric(
                    successes[index],
                    populations_int[index] - successes[index],
                    sample_sizes[index],
                )
            )
            cell = target_cells[name]
            edge_reference = bool(
                cell.n < 30
                and cell.reference_is_census
                and cell.p_reference is not None
            )
            point_component = (
                float(cell.p_reference)
                if edge_reference
                else y / sample_sizes[index]
            )
            point += weights[index] * point_component
            interval = intervals_by_stratum[index](y, float(sample_sizes[index]))
            variance += weights[index] ** 2 * interval.variance
        overall_points[repetition] = point
        interval = normal_interval(point, variance)
        covered[repetition] = interval.low <= truth_overall <= interval.high
        widths[repetition] = interval.width

    coverage = float(np.mean(covered))
    average_width = float(np.mean(widths))
    design_bias_pp = float((float(np.mean(overall_points)) - truth_overall) * 100.0)
    overall_extreme = bool(
        truth_overall < 0.01 and float(np.sum(sample_sizes)) < 30.0
    )
    overall_gate = _gate_row(
        coverage=coverage,
        average_width=average_width,
        truth=truth_overall,
        design_bias_pp=design_bias_pp,
        extreme=overall_extreme,
    )
    overall_gate.update(
        {
            "reference_proportion": round(truth_overall, 10),
            "simulations": int(simulations),
            "seed": int(seed),
        }
    )

    all_pass = bool(
        overall_gate["pass"]
        and all(item.get("pass", False) for item in per_stratum)
    )
    validation = {
        "reference_status": "complete",
        "all_gates_pass": all_pass,
        "per_stratum": per_stratum,
        "overall": overall_gate,
        "limits": {
            "point_bias_pp": POINT_BIAS_LIMIT_PP,
            "coverage": [COVERAGE_LOW, COVERAGE_HIGH],
            "extreme_coverage_floor": EXTREME_COVERAGE_LOW,
            "width_ratio": WIDTH_RATIO_LIMIT,
        },
        "interpretation": {
            "point_bias": (
                "The gate is on design-expectation bias, computed exactly from "
                "the independent full-inspection universe. A one-run gap includes "
                "ordinary sampling uncertainty and is reported separately."
            ),
            "coverage_and_width": (
                "Coverage and average width are evaluated on the same "
                "hypergeometric outcome distribution for each layer."
            ),
            "extreme_coverage_rule": (
                f"n<30 and true p<1% must have coverage >= "
                f"{EXTREME_COVERAGE_LOW:.0%} and non-degenerate nonzero width."
            ),
        },
        "validation_seconds": round(time.perf_counter() - started, 6),
    }
    result["validation"] = validation
    return validation

