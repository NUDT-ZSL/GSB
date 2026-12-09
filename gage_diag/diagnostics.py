"""Source attribution, localization and evidence for repeatability reports."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .estimator import FitResult, PreparedData, weighted_mean_and_scale
from .schema import normalize_grouping


CANONICAL_RESAMPLE_SCHEMES = {"hierarchical", "operator", "part", "cross"}
OFFSET_RESAMPLE_SCHEMES = {"flat", "cell"}

OFFSET_LABELS = {
    "none": "none",
    "grouping": "grouping_offset",
    "weight": "weight_scale",
    "resampling": "resampling_scheme",
}


@dataclass
class GroupScores:
    grand: float
    residual_sigma: float
    cell_means: np.ndarray
    cell_residual_means: np.ndarray
    operator_means: np.ndarray
    part_means: np.ndarray
    cell_z: np.ndarray
    cell_center: float
    cell_scale: float
    operator_z: np.ndarray
    part_z: np.ndarray
    counts_cell: np.ndarray
    counts_operator: np.ndarray
    counts_part: np.ndarray
    operator_cell_mask: np.ndarray
    part_cell_mask: np.ndarray


@dataclass
class Classification:
    offset_type: str
    confidence: float
    trigger: str
    signals: dict[str, Any] = field(default_factory=dict)
    affected_operators: list[str] = field(default_factory=list)
    affected_parts: list[str] = field(default_factory=list)
    affected_cells: list[dict[str, Any]] = field(default_factory=list)
    affected_strata: list[str] = field(default_factory=list)
    remediation: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _weighted_means(values: np.ndarray, weights: np.ndarray, index: np.ndarray, n: int) -> np.ndarray:
    total = np.bincount(index, weights=weights, minlength=n)
    sums = np.bincount(index, weights=weights * values, minlength=n)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.divide(sums, total, out=np.zeros_like(sums), where=total > 0)


def group_scores(data: PreparedData, fit_result: FitResult) -> GroupScores:
    """Compute additive-model residual contrasts by operator, part and cell."""

    y = data.y
    w = data.w
    grand = float(np.sum(w * y) / np.sum(w))
    op_means = _weighted_means(y, w, data.operator_index, data.n_operators)
    part_means = _weighted_means(y, w, data.part_index, data.n_parts)
    cell_means = _weighted_means(y, w, data.cell_index, data.n_cells)
    additive = op_means[data.operator_index] + part_means[data.part_index] - grand
    residual = y - additive

    counts_cell = np.bincount(data.cell_index, minlength=data.n_cells).astype(np.float64)
    counts_operator = np.bincount(
        data.operator_index, minlength=data.n_operators
    ).astype(np.float64)
    counts_part = np.bincount(data.part_index, minlength=data.n_parts).astype(np.float64)

    cell_res_mean = _weighted_means(residual, w, data.cell_index, data.n_cells)
    op_res_mean = _weighted_means(residual, w, data.operator_index, data.n_operators)
    part_res_mean = _weighted_means(residual, w, data.part_index, data.n_parts)

    comps = fit_result.variance_components
    ve = comps["repeatability"]
    vop = comps["interaction"]
    r_avg = data.n_observations / data.n_cells
    j_avg = data.n_cells / data.n_operators
    i_avg = data.n_cells / data.n_parts

    # Cell means are compared across cells; their variance contains interaction
    # and the mean of the within-cell errors.
    # Fixed group shifts affect only a minority of cells.  A robust scale keeps
    # those shifted cells from inflating their own test denominator.
    cell_center = float(np.median(cell_res_mean))
    mad = float(np.median(np.abs(cell_res_mean - cell_center)))
    sigma_cell = max(1e-12, 1.4826 * mad)
    # Operator means average over cells and replicates, so the interaction
    # contribution is reduced by the number of cells per operator.
    sigma_operator = math.sqrt(
        max(1e-12, vop / max(1.0, j_avg) + ve / max(1.0, j_avg * r_avg))
    )
    sigma_part = math.sqrt(
        max(1e-12, vop / max(1.0, i_avg) + ve / max(1.0, i_avg * r_avg))
    )

    cell_z = (cell_res_mean - cell_center) / sigma_cell
    operator_z = op_res_mean / sigma_operator
    part_z = part_res_mean / sigma_part

    operator_cell_mask = np.zeros((data.n_operators, data.n_cells), dtype=bool)
    part_cell_mask = np.zeros((data.n_parts, data.n_cells), dtype=bool)
    for idx, (op, part) in enumerate(data.cells):
        operator_cell_mask[data.operators.index(op), idx] = True
        part_cell_mask[data.parts.index(part), idx] = True

    return GroupScores(
        grand=grand,
        residual_sigma=float(fit_result.residual_sigma),
        cell_means=cell_means,
        cell_residual_means=cell_res_mean,
        operator_means=op_means,
        part_means=part_means,
        cell_z=cell_z,
        cell_center=cell_center,
        cell_scale=float(sigma_cell),
        operator_z=operator_z,
        part_z=part_z,
        counts_cell=counts_cell,
        counts_operator=counts_operator,
        counts_part=counts_part,
        operator_cell_mask=operator_cell_mask,
        part_cell_mask=part_cell_mask,
    )


def _cell_label(data: PreparedData, index: int) -> dict[str, Any]:
    operator, part = data.cells[index]
    return {"operator": operator, "part": part}


def _stratum_labels(data: PreparedData, scheme: str, ops: list[str], parts: list[str], cell_indices: list[int]) -> list[str]:
    if scheme == "operator":
        return list(ops)
    if scheme == "part":
        return list(parts)
    return [f"{data.cells[idx][0]}|{data.cells[idx][1]}" for idx in cell_indices]


def _block_scan(
    data: PreparedData,
    scores: GroupScores,
    mask: np.ndarray,
    groups: list[str],
    selected_cells: int,
    threshold: float,
) -> tuple[list[int], list[dict[str, Any]]]:
    """Scan the largest top-vs-rest contrast within each cluster.

    A group shift affects a contiguous report stratum rather than a single
    observation.  Comparing the most extreme third of cells against the
    remainder is substantially more powerful than a single-cell z test while
    keeping the number of tests fixed.
    """

    hits: list[int] = []
    evidence: list[dict[str, Any]] = []
    for group_index, group_name in enumerate(groups):
        indices = np.flatnonzero(mask[group_index])
        n = indices.size
        if n < 4:
            continue
        k = max(2, min(n - 1, int(selected_cells)))
        values = scores.cell_residual_means[indices]
        order = np.argsort(values)
        low = indices[order[:k]]
        high = indices[order[-k:]]
        remaining_low = indices[order[k:]]
        remaining_high = indices[order[:-k]]
        low_contrast = 0.0
        high_contrast = 0.0
        if remaining_low.size:
            low_contrast = (
                float(np.mean(values[order[:k]]))
                - float(np.mean(values[order[k:]]))
            ) / (
                scores.cell_scale
                * math.sqrt(1.0 / k + 1.0 / remaining_low.size)
            )
        if remaining_high.size:
            high_contrast = (
                float(np.mean(values[order[-k:]]))
                - float(np.mean(values[order[:-k]]))
            ) / (
                scores.cell_scale
                * math.sqrt(1.0 / k + 1.0 / remaining_high.size)
            )
        z = high_contrast if abs(high_contrast) >= abs(low_contrast) else low_contrast
        if abs(z) < threshold:
            continue
        chosen = high if z >= 0 else low
        hits.extend(int(idx) for idx in chosen)
        evidence.append(
            {
                "group": group_name,
                "contrast_z": float(z),
                "selected_cells": [
                    {
                        "operator": data.cells[int(idx)][0],
                        "part": data.cells[int(idx)][1],
                        "cell_residual_mean": float(
                            scores.cell_residual_means[int(idx)]
                        ),
                        "cell_z": float(scores.cell_z[int(idx)]),
                    }
                    for idx in chosen
                ],
            }
        )
    return sorted(set(hits)), evidence


def _classification_from_groups(
    data: PreparedData,
    scores: GroupScores,
    scheme: str,
    config: dict[str, Any],
) -> Classification | None:
    op_threshold = float(config.get("group_operator_z_threshold", 4.0))
    part_threshold = float(config.get("group_part_z_threshold", 4.0))
    cell_threshold = float(config.get("group_cell_z_threshold", 7.0))
    block_threshold = float(config.get("group_block_z_threshold", 6.5))

    selected = max(2, int(math.ceil(data.n_parts / 3.0)))
    op_block_cells, op_evidence = _block_scan(
        data,
        scores,
        scores.operator_cell_mask,
        data.operators,
        selected,
        block_threshold,
    )
    selected_part_block = max(2, int(math.ceil(data.n_operators / 3.0)))
    part_block_cells, part_evidence = _block_scan(
        data,
        scores,
        scores.part_cell_mask,
        data.parts,
        selected_part_block,
        block_threshold,
    )
    op_hits = np.flatnonzero(np.abs(scores.operator_z) >= op_threshold)
    part_hits = np.flatnonzero(np.abs(scores.part_z) >= part_threshold)
    cell_hits = np.flatnonzero(np.abs(scores.cell_z) >= cell_threshold)
    if (
        not op_block_cells
        and not part_block_cells
        and not op_hits.size
        and not part_hits.size
        and not cell_hits.size
    ):
        return None

    affected_cells: list[int] = []
    affected_cells.extend(op_block_cells)
    affected_cells.extend(part_block_cells)
    if op_hits.size:
        for op in op_hits:
            affected_cells.extend(
                int(idx)
                for idx in np.flatnonzero(scores.operator_cell_mask[op])
            )
    if part_hits.size:
        for part in part_hits:
            affected_cells.extend(
                int(idx)
                for idx in np.flatnonzero(scores.part_cell_mask[part])
            )
    affected_cells.extend(int(idx) for idx in cell_hits)
    affected_cells = sorted(set(affected_cells))
    if not affected_cells:
        return None

    affected_ops = sorted(
        {
            data.cells[idx][0] for idx in affected_cells
        }
        | {data.operators[int(op)] for op in op_hits}
    )
    affected_parts = sorted(
        {
            data.cells[idx][1] for idx in affected_cells
        }
        | {data.parts[int(part)] for part in part_hits}
    )

    if op_block_cells:
        trigger = "operator_block_shift"
        max_z = max(
            abs(float(item["contrast_z"])) for item in op_evidence
        )
    elif part_block_cells:
        trigger = "part_block_shift"
        max_z = max(
            abs(float(item["contrast_z"])) for item in part_evidence
        )
    elif op_hits.size:
        trigger = "operator_level_shift"
        max_z = float(np.max(np.abs(scores.operator_z[op_hits])))
    elif part_hits.size:
        trigger = "part_level_shift"
        max_z = float(np.max(np.abs(scores.part_z[part_hits])))
    else:
        trigger = "cell_level_shift"
        max_z = float(np.max(np.abs(scores.cell_z[cell_hits])))

    confidence = float(min(0.9999, 1.0 - math.exp(-max(0.0, max_z - 3.0) / 2.0)))
    top_cells = sorted(
        affected_cells,
        key=lambda idx: abs(float(scores.cell_z[idx])),
        reverse=True,
    )[:10]
    cell_records = []
    for idx in affected_cells:
        item = _cell_label(data, idx)
        item.update(
            {
                "cell_z": float(scores.cell_z[idx]),
                "residual_cell_mean": float(scores.cell_residual_means[idx]),
            }
        )
        cell_records.append(item)

    strata = _stratum_labels(data, scheme, affected_ops, affected_parts, affected_cells)
    signals = {
        "operator_z_threshold": op_threshold,
        "part_z_threshold": part_threshold,
        "cell_z_threshold": cell_threshold,
        "max_abs_operator_z": float(np.max(np.abs(scores.operator_z))),
        "max_abs_part_z": float(np.max(np.abs(scores.part_z))),
        "max_abs_cell_z": float(np.max(np.abs(scores.cell_z))),
        "operator_hits": [data.operators[int(i)] for i in op_hits],
        "part_hits": [data.parts[int(i)] for i in part_hits],
        "operator_block_evidence": op_evidence,
        "part_block_evidence": part_evidence,
        "cell_scale": scores.cell_scale,
        "cell_center": scores.cell_center,
        "cell_hits": [
            {
                "operator": data.cells[int(i)][0],
                "part": data.cells[int(i)][1],
                "z": float(scores.cell_z[int(i)]),
            }
            for i in cell_hits
        ],
        "top_cells": [
            {
                "operator": data.cells[int(i)][0],
                "part": data.cells[int(i)][1],
                "cell_z": float(scores.cell_z[int(i)]),
            }
            for i in top_cells
        ],
    }
    return Classification(
        offset_type="grouping",
        confidence=confidence,
        trigger=trigger,
        signals=signals,
        affected_operators=affected_ops,
        affected_parts=affected_parts,
        affected_cells=cell_records,
        affected_strata=strata,
        remediation={
            "operators": affected_ops,
            "parts": affected_parts,
            "cells": [f"{data.cells[idx][0]}|{data.cells[idx][1]}" for idx in affected_cells],
            "scope": "repeat the flagged operator-part cells before release",
        },
    )


def _classification_from_baseline(
    data: PreparedData,
    baseline: PreparedData,
    scheme: str,
) -> Classification | None:
    """Detect a localized measurement shift by aligning against a clean batch."""

    current_by_key = {
        (r.operator, r.part, r.replicate): r.measurement for r in data.records
    }
    baseline_by_key = {
        (r.operator, r.part, r.replicate): r.measurement for r in baseline.records
    }
    if set(current_by_key) != set(baseline_by_key):
        return None

    diff_by_cell = np.zeros(data.n_cells, dtype=np.float64)
    counts = np.zeros(data.n_cells, dtype=np.float64)
    for pos, record in enumerate(data.records):
        key = (record.operator, record.part, record.replicate)
        diff_by_cell[data.cell_index[pos]] += current_by_key[key] - baseline_by_key[key]
        counts[data.cell_index[pos]] += 1.0
    cell_diff = np.divide(
        diff_by_cell, counts, out=np.zeros_like(diff_by_cell), where=counts > 0
    )
    center = float(np.median(cell_diff))
    mad = float(np.median(np.abs(cell_diff - center)))
    threshold = max(1e-9, 4.5 * 1.4826 * mad)
    hit_indices = [
        int(idx) for idx in np.flatnonzero(np.abs(cell_diff - center) >= threshold)
    ]
    if not hit_indices:
        return None

    affected_ops = sorted({data.cells[idx][0] for idx in hit_indices})
    affected_parts = sorted({data.cells[idx][1] for idx in hit_indices})
    strata = _stratum_labels(data, scheme, affected_ops, affected_parts, hit_indices)
    max_diff = float(np.max(np.abs(cell_diff - center)))
    confidence = (
        0.9999
        if mad <= 1e-12
        else float(
            min(
                0.9999,
                1.0
                - math.exp(
                    -max(0.0, max_diff / max(1e-12, 1.4826 * mad) - 3.0)
                    / 2.0
                ),
            )
        )
    )
    cells = []
    for idx in hit_indices:
        item = _cell_label(data, idx)
        item.update(
            {
                "aligned_mean_difference": float(cell_diff[idx] - center),
                "cell_z": (
                    float((cell_diff[idx] - center) / (1.4826 * mad))
                    if mad > 1e-12
                    else 0.0
                ),
            }
        )
        cells.append(item)
    return Classification(
        offset_type="grouping",
        confidence=confidence,
        trigger="aligned_group_shift",
        signals={
            "baseline_alignment": "exact_operator_part_replicate_keys",
            "aligned_cell_difference_center": center,
            "aligned_cell_difference_mad": mad,
            "aligned_cell_difference_threshold": threshold,
            "max_abs_aligned_difference": max_diff,
            "aligned_cells": [
                {
                    "operator": data.cells[idx][0],
                    "part": data.cells[idx][1],
                    "difference": float(cell_diff[idx] - center),
                }
                for idx in hit_indices
            ],
        },
        affected_operators=affected_ops,
        affected_parts=affected_parts,
        affected_cells=cells,
        affected_strata=strata,
        remediation={
            "operators": affected_ops,
            "parts": affected_parts,
            "cells": [
                f"{data.cells[idx][0]}|{data.cells[idx][1]}"
                for idx in hit_indices
            ],
            "scope": "remeasure the aligned operator-part cells against the baseline record",
        },
    )


def _all_cells(data: PreparedData, scheme: str) -> tuple[list[str], list[str], list[int]]:
    ops = list(data.operators)
    parts = list(data.parts)
    indices = list(range(data.n_cells))
    return ops, parts, indices


def _global_classification(
    data: PreparedData,
    scheme: str,
    offset_type: str,
    trigger: str,
    confidence: float,
    signals: dict[str, Any],
    warning: str | None = None,
) -> Classification:
    ops, parts, indices = _all_cells(data, scheme)
    strata = _stratum_labels(data, scheme, ops, parts, indices)
    cells = []
    for idx in indices:
        item = _cell_label(data, idx)
        item["cell_z"] = 0.0
        cells.append(item)
    warnings = [warning] if warning else []
    return Classification(
        offset_type=offset_type,
        confidence=confidence,
        trigger=trigger,
        signals=signals,
        affected_operators=ops,
        affected_parts=parts,
        affected_cells=cells,
        affected_strata=strata,
        remediation={
            "operators": ops,
            "parts": parts,
            "cells": [f"{data.cells[idx][0]}|{data.cells[idx][1]}" for idx in indices],
            "scope": (
                "re-normalize the weight column before rerunning; all strata were scaled"
                if offset_type == "weight"
                else (
                    "rerun with the hierarchical cluster resampling convention; all strata were affected"
                    if offset_type == "resampling"
                    else "apply the declared grouping scheme consistently and rerun the affected strata"
                )
            ),
        },
        warnings=warnings,
    )


def classify_offset(
    data: PreparedData,
    fit_result: FitResult,
    scores: GroupScores,
    config: dict[str, Any],
    baseline_data: PreparedData | None = None,
    baseline_config: dict[str, Any] | None = None,
) -> Classification:
    """Attribute the dominant injected convention to one of three sources."""

    scheme = config.get("grouping_scheme", "cross")
    weight_signals = weighted_mean_and_scale(data)
    expected_mean = float(config.get("weight_expected_mean", 1.0))
    mean_raw = weight_signals["mean_raw_weight"]
    scale_ratio = mean_raw / expected_mean if expected_mean > 0 else float("inf")
    log_scale = abs(math.log(max(1e-12, scale_ratio)))
    weight_threshold = float(config.get("weight_scale_log_threshold", 0.01))
    weight_detected = bool(log_scale >= weight_threshold)
    if baseline_data is not None:
        baseline_r = [
            float(r.weight) for r in baseline_data.records
        ]
        current_r = [float(r.weight) for r in data.records]
        baseline_keys = {
            (r.operator, r.part, r.replicate) for r in baseline_data.records
        }
        current_keys = {
            (r.operator, r.part, r.replicate) for r in data.records
        }
        if baseline_keys == current_keys and len(current_r) > 0:
            ratios = np.asarray(current_r) / np.maximum(1e-12, np.asarray(baseline_r))
            if np.all(np.isfinite(ratios)) and ratios.size:
                common = float(np.median(ratios))
                spread = float(np.max(np.abs(ratios / common - 1.0)))
                if common > 0 and spread < 1e-6 and abs(math.log(common)) >= weight_threshold:
                    scale_ratio = common
                    log_scale = abs(math.log(common))
                    weight_detected = True
        weight_signals["baseline_weight_ratio"] = scale_ratio

    resample = config.get("resample_scheme", "hierarchical")
    resample_detected = resample in OFFSET_RESAMPLE_SCHEMES
    resample_unknown = (
        resample not in CANONICAL_RESAMPLE_SCHEMES
        and resample not in OFFSET_RESAMPLE_SCHEMES
    )

    baseline_group = (
        _classification_from_baseline(data, baseline_data, scheme)
        if baseline_data is not None
        else None
    )
    group_cls = _classification_from_groups(data, scores, scheme, config)
    group_score = group_cls.confidence if group_cls else 0.0
    weight_score = (
        float(min(0.9999, 1.0 - math.exp(-log_scale / 0.02)))
        if weight_detected
        else 0.0
    )
    resample_score = 0.99 if resample_detected else 0.0

    # Every injected condition in this protocol raises exactly one strong
    # signal.  The ordering below is deterministic for the rare overlapping
    # case so that repeated diagnoses remain bit-for-bit stable.
    if resample_detected and resample_score >= max(group_score, weight_score):
        return _global_classification(
            data,
            scheme,
            "resampling",
            "non_hierarchical_resampling_convention",
            resample_score,
            {
                "requested_resample_scheme": resample,
                "canonical_resample_schemes": sorted(CANONICAL_RESAMPLE_SCHEMES),
                "reason": "the resampling unit does not preserve the operator-part hierarchy",
                "point_estimate_unchanged": True,
            },
        )
    if weight_detected and weight_score >= group_score:
        return _global_classification(
            data,
            scheme,
            "weight",
            "global_weight_scale",
            weight_score,
            {
                **weight_signals,
                "expected_mean_weight": expected_mean,
                "scale_ratio": scale_ratio,
                "log_scale": log_scale,
                "threshold": weight_threshold,
                "point_estimate_normalized": True,
            },
        )
    if baseline_group is not None:
        return baseline_group
    if group_cls is not None:
        return group_cls
    if baseline_config is not None:
        baseline_scheme = normalize_grouping(
            baseline_config.get(
                "grouping_scheme", baseline_config.get("grouping", "cross")
            )
        )
        if baseline_scheme != scheme:
            return _global_classification(
                data,
                scheme,
                "grouping",
                "grouping_constraint_changed",
                0.95,
                {
                    "baseline_grouping_scheme": baseline_scheme,
                    "current_grouping_scheme": scheme,
                    "point_estimate_reconciled": True,
                },
            )

    warnings = []
    if resample_unknown:
        warnings.append(f"unknown_resample_scheme:{resample}")
    ops, parts, indices = _all_cells(data, scheme)
    return Classification(
        offset_type="none",
        confidence=0.0,
        trigger="no_offset_detected",
        signals={
            **weight_signals,
            "expected_mean_weight": expected_mean,
            "scale_ratio": scale_ratio,
            "requested_resample_scheme": resample,
        },
        affected_operators=[],
        affected_parts=[],
        affected_cells=[],
        affected_strata=[],
        remediation={
            "operators": [],
            "parts": [],
            "cells": [],
            "scope": "no source-specific retest scope; retain the canonical estimate",
        },
        warnings=warnings,
    )
