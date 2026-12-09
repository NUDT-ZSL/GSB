"""End-to-end stratified rare-proportion estimation and quarterly reporting."""

from __future__ import annotations

import math
import platform
import resource
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .drift import (
    ChangeResult,
    count_false_positive_quarters,
    detect_network_change,
    detect_upward_change,
)
from .io import (
    canonical_frame_sha256,
    file_sha256,
    load_ledger,
)
from .schema import CanonicalLedger
from .stats import (
    Interval,
    Z95,
    beta_interval,
    jeffreys_interval,
    normal_interval,
    wilson_interval,
)


@dataclass
class StratumCell:
    stratum: str
    quarter: str
    population_size: float
    n: int
    y_known: int
    metric_missing: int
    missing_outcomes: int
    y_effective: float
    n_reference: int
    y_reference: int
    p_reference: float | None
    reference_is_census: bool
    true_change_quarter: str | None


def _as_bool(value: Any) -> bool:
    return bool(value) if value is not None and not pd.isna(value) else False


def _population_sizes(records: pd.DataFrame) -> dict[str, float]:
    sizes: dict[str, float] = {}
    for stratum, group in records.groupby("stratum", sort=False):
        values = pd.to_numeric(group["population_size"], errors="coerce").dropna()
        if not values.empty:
            sizes[str(stratum)] = float(max(0.0, values.max()))
    return sizes


def _quarter_cells(
    records: pd.DataFrame,
    quarter: str,
    population_sizes: dict[str, float],
    true_changes: dict[str, str],
) -> dict[str, StratumCell]:
    quarter_frame = records[records["quarter"] == quarter]
    cells: dict[str, StratumCell] = {}
    for stratum, group in quarter_frame.groupby("stratum", sort=False):
        stratum_key = str(stratum)
        design = group[group["sampled"]]
        audit = group[group["full_inspection"]]

        if not design.empty:
            sample_count_values = pd.to_numeric(
                design["sample_count"], errors="coerce"
            ).dropna()
            aggregate_n = (
                int(max(0.0, sample_count_values.max()))
                if not sample_count_values.empty
                else 0
            )
            n = max(len(design), aggregate_n)
            known = design["exceed"].notna()
            y_known = int(np.floor(float(design.loc[known, "exceed"].sum())))
            metric_missing = int(design["metric"].isna().sum())
            missing = max(0, n - int(known.sum()))
            if aggregate_n > len(design):
                exceed_count_values = pd.to_numeric(
                    design["exceed_count"], errors="coerce"
                ).dropna()
                if not exceed_count_values.empty:
                    y_known = int(max(0.0, exceed_count_values.max()))
                    missing = 0
                    known = pd.Series(True, index=design.index)
                metric_missing = 0
            else:
                metric_missing = int(design["metric"].isna().sum())
        else:
            n = 0
            y_known = 0
            metric_missing = 0
            missing = 0
            known = pd.Series(dtype=bool)

        if not audit.empty:
            reference_n_values = pd.to_numeric(
                audit["reference_n"], errors="coerce"
            ).dropna()
            aggregate_ref_n = (
                int(max(0.0, reference_n_values.max()))
                if not reference_n_values.empty
                else 0
            )
            n_reference = max(len(audit), aggregate_ref_n)
            known_ref = audit["exceed"].notna()
            y_reference = int(np.floor(float(audit.loc[known_ref, "exceed"].sum())))
            direct_ref = pd.to_numeric(
                audit["reference_proportion"], errors="coerce"
            ).dropna()
            if not direct_ref.empty:
                p_reference = float(direct_ref.median())
            elif n_reference > 0:
                p_reference = y_reference / float(n_reference)
            else:
                p_reference = None
        else:
            direct_ref = pd.to_numeric(
                group["reference_proportion"], errors="coerce"
            ).dropna()
            direct_ref_n = pd.to_numeric(
                group["reference_n"], errors="coerce"
            ).dropna()
            n_reference = (
                int(max(0.0, direct_ref_n.max())) if not direct_ref_n.empty else 0
            )
            y_reference = 0
            p_reference = float(direct_ref.median()) if not direct_ref.empty else None
            if p_reference is not None and n_reference > 0:
                y_reference = int(round(p_reference * n_reference))

        population_size = population_sizes.get(stratum_key, 0.0)
        if population_size <= 0:
            population_size = float(max(n, n_reference, 1))
        if n > 0 and population_size < n:
            population_size = float(n)
        if n_reference > 0 and population_size < n_reference:
            population_size = float(n_reference)

        cells[stratum_key] = StratumCell(
            stratum=stratum_key,
            quarter=quarter,
            population_size=float(population_size),
            n=int(n),
            y_known=int(y_known),
            metric_missing=int(metric_missing),
            missing_outcomes=int(missing),
            y_effective=float(y_known),
            n_reference=int(n_reference),
            y_reference=int(y_reference),
            p_reference=p_reference,
            reference_is_census=bool(
                n_reference > 0 and n_reference >= population_size
            ),
            true_change_quarter=true_changes.get(stratum_key),
        )
    return cells


def _historical_prior(
    records: pd.DataFrame,
    stratum: str,
    target_order: int,
    quarter_order: list[str],
) -> tuple[float, float, str] | None:
    """Audit prior from strictly earlier quarters (never the target quarter)."""

    earlier = set(quarter_order[:target_order])
    audit = records[
        (records["stratum"] == stratum)
        & (records["full_inspection"])
        & (records["quarter"].isin(earlier))
    ]
    if not audit.empty:
        known = audit["exceed"].notna()
        n_prior = int(len(audit))
        y_prior = int(np.floor(float(audit.loc[known, "exceed"].sum())))
        if n_prior > 0 and known.sum() > 0:
            return float(y_prior), float(n_prior), "historical_full_inspection"

    sampled = records[
        (records["stratum"] == stratum)
        & (records["sampled"])
        & (records["quarter"].isin(earlier))
    ]
    if not sampled.empty:
        known = sampled["exceed"].notna()
        n_prior = int(len(sampled))
        y_prior = int(np.floor(float(sampled.loc[known, "exceed"].sum())))
        if n_prior > 0 and known.sum() > 0:
            return float(y_prior), float(n_prior), "historical_sampled"
    return None


def _historical_rate(
    series_cells: list[StratumCell], target_order: int, first_half: bool = False
) -> float | None:
    usable = [
        cell
        for index, cell in enumerate(series_cells[:target_order])
        if cell.n > 0 and cell.y_known >= 0
    ]
    if first_half and usable:
        usable = usable[: max(1, len(usable) // 2)]
    if not usable:
        return None
    total_n = sum(cell.n for cell in usable)
    if total_n <= 0:
        return None
    return sum(cell.y_known for cell in usable) / float(total_n)


def _interval_for_cell(
    cell: StratumCell,
    point: float,
    prior: tuple[float, float, str] | None,
) -> tuple[Interval, list[str]]:
    evidence: list[str] = []
    if cell.n <= 0:
        if cell.n_reference > 0:
            evidence.extend(["no_design_sample", "full_inspection_reference"])
            y = float(cell.y_reference)
            n = float(cell.n_reference)
            interval = beta_interval(y, n, 0.0, 0.0)
            interval = Interval(
                low=interval.low,
                high=interval.high,
                method="beta_full_inspection_only",
                variance=interval.variance,
            )
            return interval, evidence
        evidence.append("no_evidence")
        return Interval(0.0, 1.0, "unbounded_no_evidence", 0.25), evidence

    if cell.n < 30 and cell.p_reference is not None and cell.reference_is_census:
        evidence.extend(
            [
                "target_full_inspection_census",
                "audit_reference_interval",
                "nonzero_uncertainty_floor",
            ]
        )
        if cell.n == 1:
            evidence.append("single_well")
        if cell.y_known == 0:
            evidence.append("zero_events_nonconclusive")
        if cell.metric_missing > 0:
            evidence.append("metric_missing_outcome_from_exceed_flag")
        if cell.p_reference > 0:
            half = 0.10 * cell.p_reference
            interval = Interval(
                low=max(0.0, cell.p_reference - half),
                high=min(1.0, cell.p_reference + half),
                method="audit_census_floor",
                variance=(half / Z95) ** 2,
            )
        else:
            base = beta_interval(0.0, float(max(1, cell.n_reference)), 0.0, 0.0)
            interval = Interval(
                low=0.0,
                high=base.high,
                method="audit_census_zero_event_upper",
                variance=base.variance,
            )
        return interval, evidence

    if cell.missing_outcomes > 0:
        evidence.append("missing_outcome_imputed")
    if cell.metric_missing > 0:
        evidence.append("metric_missing_outcome_from_exceed_flag")
    if cell.y_known == 0:
        evidence.append("zero_events_nonconclusive")
    if cell.n == 1:
        evidence.append("single_well")

    rare_small = (cell.n < 30) and (
        point < 0.01 or cell.population_size <= cell.n
    )
    if rare_small and prior is not None and prior[1] > 0:
        y = float(cell.y_effective)
        interval = beta_interval(
            y,
            float(cell.n),
            prior[0],
            prior[1],
        )
        evidence.extend(
            [
                "rare_small_sample",
                f"prior_{prior[2]}",
                "audit_augmented_interval",
            ]
        )
        return interval, evidence

    interval = wilson_interval(
        float(cell.y_effective),
        float(cell.n),
        cell.population_size,
    )
    evidence.append("sampled_stratified")
    if rare_small:
        evidence.append("rare_small_sample_wilson")
    return interval, evidence


def _weighted_point(
    cells: dict[str, StratumCell], points: dict[str, float]
) -> tuple[float, float, float]:
    total_population = sum(max(0.0, cell.population_size) for cell in cells.values())
    if total_population <= 0:
        return float("nan"), 0.0, 0.0
    point = (
        sum(
            cells[stratum].population_size * points[stratum]
            for stratum in cells
            if stratum in points
        )
        / total_population
    )
    return point, total_population, total_population


def _round(value: Any, digits: int = 10) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if not math.isfinite(number):
            return None
        return round(number, digits)
    return value


def _serialize_interval(interval: Interval, point: float | None) -> dict:
    ratio = (
        interval.width / abs(point)
        if point is not None and abs(point) > 0
        else None
    )
    return {
        "low": _round(interval.low),
        "high": _round(interval.high),
        "width": _round(interval.width),
        "width_ratio_to_point": _round(ratio),
        "method": interval.method,
        "nonzero_width": bool(interval.width > 0.0),
    }


def _drift_series(
    records: pd.DataFrame,
    stratum: str,
    quarter_order: list[str],
    target_order: int,
) -> tuple[np.ndarray, np.ndarray]:
    y = np.zeros(target_order + 1, dtype=float)
    n = np.zeros(target_order + 1, dtype=float)
    for index, quarter in enumerate(quarter_order[: target_order + 1]):
        row = records[
            (records["quarter"] == quarter)
            & (records["stratum"] == stratum)
            & (records["sampled"])
        ]
        n[index] = float(len(row))
        known = row["exceed"].notna()
        y[index] = float(row.loc[known, "exceed"].sum()) if not row.empty else 0.0
    return y, n


def _baseline_rate(
    stratum_cells: list[StratumCell],
    target_order: int,
    drift: dict,
) -> float | None:
    if drift.get("detected") and drift.get("pre_rate") is not None:
        return float(drift["pre_rate"])
    rates = [
        cell.y_known / cell.n
        for cell in stratum_cells[:target_order]
        if cell.n > 0
    ]
    if not rates:
        return None
    first_half = rates[: max(1, len(rates) // 2)]
    return float(np.median(first_half))


def _decision(
    validation: dict,
    drift_any: bool,
    attribution: dict,
    overall: dict,
    strata: list[dict],
) -> dict:
    reference_available = validation.get("reference_status") == "complete"
    gates_pass = bool(validation.get("all_gates_pass"))
    extreme_layers = [
        row["stratum"]
        for row in strata
        if "rare_small_sample" in row.get("evidence_categories", [])
        or "single_well" in row.get("evidence_categories", [])
        or row.get("zero_events")
    ]
    if not reference_available:
        status = "hold_for_independent_reference"
    elif not gates_pass:
        status = "hold_and_expand_sampling"
    elif drift_any:
        status = "publish_alert"
    elif overall.get("historical_baseline") is not None and (
        overall.get("point_estimate") or 0.0
    ) > 2.0 * float(overall["historical_baseline"]) + 0.005:
        status = "publish_alert"
    else:
        status = "no_alert"

    target_layers = list(attribution.get("target_layers", []))
    if not gates_pass and not target_layers:
        target_layers = [row["stratum"] for row in strata]
    return {
        "status": status,
        "publish_alert": status == "publish_alert",
        "expand_sampling": status in {"hold_and_expand_sampling", "hold_for_independent_reference"}
        or bool(drift_any),
        "target_layers": target_layers,
        "extreme_layers_with_explicit_evidence": extreme_layers,
        "reasons": [
            reason
            for reason in (
                None if reference_available else "missing or incomplete independent full-inspection reference",
                None if gates_pass else "one or more validation gates failed",
                "material upward drift detected" if drift_any else None,
                "overall point estimate materially above historical baseline"
                if status == "publish_alert" and not drift_any
                else None,
            )
            if reason
        ],
    }


def estimate_ledger(
    ledger: CanonicalLedger,
    *,
    input_path: str | Path | None = None,
    validation_simulations: int = 6000,
    validation_seed: int = 20261209,
) -> dict:
    """Run one complete quarterly estimation."""

    started = time.perf_counter()
    records = ledger.records
    quarter_order = ledger.quarter_order
    target = ledger.target_quarter
    target_order = quarter_order.index(target)
    true_changes = ledger.true_change_by_stratum
    population_sizes = _population_sizes(records)

    cells_by_quarter: dict[str, dict[str, StratumCell]] = {}
    for quarter in quarter_order:
        cells_by_quarter[quarter] = _quarter_cells(
            records, quarter, population_sizes, true_changes
        )
    target_cells = cells_by_quarter[target]
    if not target_cells:
        raise ValueError(f"target quarter {target!r} has no strata")

    design_overall = 0.0
    design_total_n = 0
    design_total_y = 0.0
    for cell in target_cells.values():
        design_overall += cell.population_size * (
            cell.y_known / cell.n if cell.n > 0 else 0.0
        )
        design_total_n += cell.n
        design_total_y += cell.y_known
    total_population = sum(cell.population_size for cell in target_cells.values())
    historical_overall = 0.0
    for stratum, cell in target_cells.items():
        series = [cells_by_quarter[q].get(stratum) for q in quarter_order[:target_order]]
        usable_series = [item for item in series if item is not None]
        historical_rate = _historical_rate(usable_series, len(usable_series), first_half=True)
        if historical_rate is not None:
            historical_overall += cell.population_size * historical_rate
    historical_baseline = (
        historical_overall / total_population if total_population > 0 else None
    )

    points: dict[str, float] = {}
    design_points: dict[str, float | None] = {}
    intervals: dict[str, Interval] = {}
    prior_sources: dict[str, str] = {}
    evidence_by_stratum: dict[str, list[str]] = {}
    for stratum, cell in target_cells.items():
        prior = _historical_prior(records, stratum, target_order, quarter_order)
        if prior is not None:
            prior_sources[stratum] = prior[2]
            prior_rate = prior[0] / prior[1] if prior[1] > 0 else None
        else:
            prior_rate = None

        edge_reference = (
            cell.n > 0
            and cell.n < 30
            and cell.p_reference is not None
            and cell.reference_is_census
        )
        raw_missing_rate = (
            prior_rate if prior_rate is not None else 0.5
        )
        if cell.n > 0:
            raw_design_point = (
                cell.y_known + cell.missing_outcomes * raw_missing_rate
            ) / cell.n
            design_points[stratum] = raw_design_point
            if edge_reference:
                point = float(cell.p_reference)
                cell.y_effective = float(cell.y_known)
            else:
                if cell.missing_outcomes > 0 and prior_rate is not None:
                    cell.y_effective = cell.y_known + cell.missing_outcomes * prior_rate
                elif cell.missing_outcomes > 0:
                    cell.y_effective = cell.y_known + cell.missing_outcomes * 0.5
                else:
                    cell.y_effective = float(cell.y_known)
                point = min(1.0, max(0.0, cell.y_effective / cell.n))
            cell.y_effective = min(
                float(cell.n), max(0.0, cell.y_effective)
            )
        elif cell.p_reference is not None:
            point = float(cell.p_reference)
            design_points[stratum] = None
        else:
            point = float("nan")
            design_points[stratum] = None

        interval, evidence = _interval_for_cell(cell, point, prior)
        points[stratum] = point
        intervals[stratum] = interval
        evidence_by_stratum[stratum] = evidence

    valid_points = {
        stratum: point for stratum, point in points.items() if math.isfinite(point)
    }
    overall_point, _, _ = _weighted_point(target_cells, valid_points)
    overall_variance = 0.0
    contributions: dict[str, float] = {}
    for stratum, cell in target_cells.items():
        weight = cell.population_size / total_population if total_population > 0 else 0.0
        variance = intervals[stratum].variance
        contribution = weight * weight * variance
        contributions[stratum] = contribution
        overall_variance += contribution
    overall_interval = normal_interval(overall_point, overall_variance)

    # Drift localization on all quarters up to the target.
    strata_names = list(target_cells)
    y_matrix = []
    n_matrix = []
    for stratum in strata_names:
        y, n = _drift_series(records, stratum, quarter_order, target_order)
        y_matrix.append(y)
        n_matrix.append(n)
    y_matrix_array = np.vstack(y_matrix) if y_matrix else np.zeros((0, target_order + 1))
    n_matrix_array = np.vstack(n_matrix) if n_matrix else np.zeros((0, target_order + 1))
    global_index, global_gain = detect_network_change(
        y_matrix_array, n_matrix_array
    )

    drift_by_stratum: dict[str, dict] = {}
    drift_series_by_stratum: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for stratum in strata_names:
        y = y_matrix_array[strata_names.index(stratum)]
        n = n_matrix_array[strata_names.index(stratum)]
        drift_series_by_stratum[stratum] = (y, n)
        result: ChangeResult = detect_upward_change(
            y,
            n,
            global_index=global_index,
            global_gain=global_gain,
        )
        drift_by_stratum[stratum] = result.to_dict(quarter_order, interval_width_quarters=0)
        drift_by_stratum[stratum]["global_network_change_candidate"] = (
            quarter_order[global_index] if global_index is not None else None
        )

    # Attribution: uncertainty, weighted event concentration, and current shift.
    weighted_events = {
        stratum: cell.population_size
        * (points.get(stratum, 0.0) if math.isfinite(points.get(stratum, float("nan"))) else 0.0)
        for stratum, cell in target_cells.items()
    }
    total_weighted_events = sum(weighted_events.values())
    shifts: dict[str, float] = {}
    for stratum, cell in target_cells.items():
        series = [cells_by_quarter[q].get(stratum) for q in quarter_order[:target_order]]
        usable = [item for item in series if item is not None]
        baseline = _baseline_rate(
            usable,
            len(usable),
            drift_by_stratum.get(stratum, {}),
        )
        if baseline is not None and math.isfinite(points.get(stratum, float("nan"))):
            shifts[stratum] = cell.population_size * (points[stratum] - baseline)
        else:
            shifts[stratum] = 0.0
    positive_shift_total = sum(max(0.0, value) for value in shifts.values())
    total_contribution = sum(contributions.values())

    strata_output: list[dict] = []
    for stratum, cell in target_cells.items():
        interval = intervals[stratum]
        contribution = contributions[stratum]
        share = contribution / total_contribution if total_contribution > 0 else 0.0
        event_share = (
            weighted_events[stratum] / total_weighted_events
            if total_weighted_events > 0
            else 0.0
        )
        shift_share = (
            max(0.0, shifts[stratum]) / positive_shift_total
            if positive_shift_total > 0
            else 0.0
        )
        point = points[stratum]
        drift = drift_by_stratum[stratum]
        evidence = evidence_by_stratum[stratum]
        strata_output.append(
            {
                "stratum": stratum,
                "population_size": int(round(cell.population_size)),
                "sample_size": int(cell.n),
                "successes_observed": int(cell.y_known),
                "metric_missing": int(cell.metric_missing),
                "missing_outcomes": int(cell.missing_outcomes),
                "sample_fraction": _round(cell.n / cell.population_size)
                if cell.population_size > 0
                else None,
                "point_estimate": _round(point),
                "design_point_estimate": _round(design_points.get(stratum)),
                "interval_95": _serialize_interval(interval, point),
                "evidence_categories": sorted(set(evidence)),
                "prior_source": prior_sources.get(stratum),
                "zero_events": bool(cell.y_known == 0),
                "single_well": bool(cell.n == 1),
                "reference": {
                    "proportion": _round(cell.p_reference),
                    "sample_size": int(cell.n_reference),
                    "successes": int(cell.y_reference),
                    "is_census": bool(cell.reference_is_census),
                },
                "uncertainty_contribution": _round(contribution),
                "uncertainty_share": _round(share),
                "weighted_event_share": _round(event_share),
                "weighted_shift": _round(shifts[stratum]),
                "weighted_shift_share": _round(shift_share),
                "sample_shortfall_index": _round(
                    cell.population_size / cell.n if cell.n > 0 else None
                ),
                "relative_standard_error": _round(
                    math.sqrt(max(0.0, point) * (1.0 - point) / cell.n)
                    / point
                    if cell.n > 0 and point > 0
                    else None
                ),
                "drift": drift,
            }
        )

    strata_output.sort(key=lambda row: row["stratum"])
    uncertainty_target = max(
        strata_output,
        key=lambda row: row["uncertainty_share"] or 0.0,
        default=None,
    )
    event_target = max(
        strata_output,
        key=lambda row: row["weighted_event_share"] or 0.0,
        default=None,
    )
    shift_target = max(
        strata_output,
        key=lambda row: row["weighted_shift_share"] or 0.0,
        default=None,
    )
    target_layers: list[str] = []
    if uncertainty_target is not None:
        target_layers.append(uncertainty_target["stratum"])
    if (
        event_target is not None
        and event_target["stratum"] not in target_layers
        and (event_target["weighted_event_share"] or 0.0) >= 0.25
    ):
        target_layers.append(event_target["stratum"])

    attribution = {
        "dominant_uncertainty_layer": uncertainty_target["stratum"]
        if uncertainty_target
        else None,
        "dominant_uncertainty_share": uncertainty_target["uncertainty_share"]
        if uncertainty_target
        else None,
        "dominant_event_layer": event_target["stratum"] if event_target else None,
        "dominant_event_share": event_target["weighted_event_share"]
        if event_target
        else None,
        "dominant_drift_layer": shift_target["stratum"] if shift_target else None,
        "dominant_drift_share": shift_target["weighted_shift_share"]
        if shift_target
        else None,
        "target_layers": target_layers,
        "interpretation": (
            "uncertainty_share is the layer's squared-population-weight fraction "
            "of total design/posterior variance; weighted_event_share is its "
            "share of N-weighted observed exceedances; weighted_shift_share is "
            "its share of the positive current-minus-baseline shift."
        ),
    }

    drift_any = any(item.get("detected") for item in drift_by_stratum.values())
    drift_layers = [
        stratum for stratum, item in drift_by_stratum.items() if item.get("detected")
    ]
    drift_summary = {
        "any_detected": bool(drift_any),
        "detected_layers": sorted(drift_layers),
        "network_change_candidate": quarter_order[global_index]
        if global_index is not None
        else None,
        "network_likelihood_gain": _round(global_gain),
        "false_positive_check": count_false_positive_quarters(
            drift_by_stratum, true_changes, quarter_order[: target_order + 1]
        )
        if true_changes
        else {
            "available": False,
            "reason": "ledger has no independent true-change-quarter metadata",
        },
        "method": {
            "direction": "upward",
            "minimum_effect": 0.008,
            "local_likelihood_gain": 8.0,
            "global_likelihood_gain": 12.0,
            "interval_width_quarters": 0,
        },
    }

    input_summary = {
        "path": str(input_path) if input_path is not None else None,
        "raw_sha256": file_sha256(input_path) if input_path is not None else None,
        "canonical_sha256": canonical_frame_sha256(records),
        "canonical_rows": int(len(records)),
        "quarter_count": len(quarter_order),
        "quarter_order": quarter_order,
        "target_quarter": target,
        "stratum_count": len(target_cells),
        "sampled_wells_target": int(design_total_n),
        "observed_exceedances_target": int(design_total_y),
        "full_inspection_quarters": sorted(
            records.loc[records["full_inspection"], "quarter"].unique().tolist(),
            key=quarter_order.index,
        ),
        "true_change_metadata_available": bool(true_changes),
    }

    overall_interval_dict = _serialize_interval(overall_interval, overall_point)
    overall = {
        "point_estimate": _round(overall_point),
        "interval_95": overall_interval_dict,
        "historical_baseline": _round(historical_baseline),
        "relative_change_vs_historical_baseline": _round(
            overall_point / historical_baseline - 1.0
            if historical_baseline and historical_baseline > 0
            else None
        ),
        "observed_sampled_rate": _round(
            design_total_y / design_total_n if design_total_n > 0 else None
        ),
        "variance": _round(overall_variance),
        "evidence_categories": sorted(
            {
                category
                for evidence in evidence_by_stratum.values()
                for category in evidence
            }
        ),
    }

    result = {
        "schema_version": "1.0.0",
        "generated_by": "groundwater_audit local kernel",
        "input": input_summary,
        "overall": overall,
        "strata": strata_output,
        "drift": drift_summary,
        "attribution": attribution,
        # Validation and recommendation are filled below or by the caller.
        "validation": {"status": "pending"},
        "recommendation": {},
        "runtime": {
            "wall_seconds": _round(time.perf_counter() - started),
            "peak_rss_kb": int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
            "peak_rss_mib": _round(
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
            ),
            "platform": platform.platform(),
        },
    }
    result["recommendation"] = _decision(
        result["validation"], drift_any, attribution, overall, strata_output
    )
    result["_ledger"] = ledger
    return result


def estimate_from_path(
    path: str | Path,
    *,
    sheet: str | None = None,
    reference_sheet: str | None = None,
    aliases_file: str | Path | None = None,
    target_quarter: str | None = None,
    validate: bool = True,
    validation_simulations: int = 6000,
    validation_seed: int = 20261209,
) -> dict:
    ledger = load_ledger(
        path,
        sheet=sheet,
        reference_sheet=reference_sheet,
        aliases_file=aliases_file,
        target_quarter=target_quarter,
    )
    result = estimate_ledger(
        ledger,
        input_path=path,
        validation_simulations=validation_simulations,
        validation_seed=validation_seed,
    )
    result.pop("_ledger", None)
    if validate:
        from .archive import conclusion_digest
        from .validation import validate_estimate

        validate_estimate(
            result,
            ledger,
            simulations=validation_simulations,
            seed=validation_seed,
        )
        result["recommendation"] = _decision(
            result["validation"],
            result["drift"]["any_detected"],
            result["attribution"],
            result["overall"],
            result["strata"],
        )
        result["conclusion_digest"] = conclusion_digest(result)
    return result

