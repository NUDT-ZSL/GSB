"""Independent statistical reference.

This module intentionally does not import the diagnostic estimator, kernel or
diagnostics modules.  It recomputes the repeatability ratio from the raw input,
builds its own interval from its own random stream, and compares that interval
with an externally supplied repeat-experiment truth.  It never consumes a value
produced by the diagnostic main flow.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np


def _coerce_records(raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("reference records must be a list")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("reference record is not an object")
        operator = str(item.get("operator", item.get("operator_id", ""))).strip()
        part = str(item.get("part", item.get("part_id", item.get("workpiece", "")))).strip()
        if not operator or not part:
            raise ValueError("reference record is missing operator or part")
        replicate = int(item.get("replicate", item.get("repeat", item.get("rep"))))
        measurement = float(item.get("measurement", item.get("value", item.get("y"))))
        weight = float(item.get("weight", 1.0))
        if not math.isfinite(measurement) or not math.isfinite(weight) or weight <= 0:
            raise ValueError("reference record has a non-finite or non-positive value")
        key = (operator, part, replicate)
        if key in seen:
            raise ValueError("reference duplicate cell")
        seen.add(key)
        rows.append(
            {
                "operator": operator,
                "part": part,
                "replicate": replicate,
                "measurement": measurement,
                "weight": weight,
            }
        )
    return sorted(rows, key=lambda r: (r["operator"], r["part"], r["replicate"]))


def _fingerprint(rows: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    h.update(b"reference")
    for row in rows:
        h.update(
            (
                f"{row['operator']}\x1f{row['part']}\x1f{row['replicate']}\x1f"
                f"{row['measurement']:.12g}\x1e"
            ).encode("utf-8")
        )
    return h.hexdigest()


def _reference_fit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    operators = sorted({row["operator"] for row in rows})
    parts = sorted({row["part"] for row in rows})
    cells = sorted({(row["operator"], row["part"]) for row in rows})
    if len(operators) < 2 or len(parts) < 2:
        raise ValueError("reference_insufficient_hierarchy")
    op_map = {name: i for i, name in enumerate(operators)}
    part_map = {name: i for i, name in enumerate(parts)}
    cell_map = {name: i for i, name in enumerate(cells)}
    cell_ops = np.asarray([op_map[op] for op, _ in cells], dtype=np.int64)
    cell_parts = np.asarray([part_map[part] for _, part in cells], dtype=np.int64)
    y = np.asarray([row["measurement"] for row in rows], dtype=np.float64)
    w_raw = np.asarray([row["weight"] for row in rows], dtype=np.float64)
    w = w_raw / np.mean(w_raw)
    oi = np.asarray([op_map[row["operator"]] for row in rows], dtype=np.int64)
    pi = np.asarray([part_map[row["part"]] for row in rows], dtype=np.int64)
    ci = np.asarray([cell_map[(row["operator"], row["part"])] for row in rows], dtype=np.int64)

    I, J, C = len(operators), len(parts), len(cells)
    dfa = I - 1
    dfb = J - 1
    dfab = dfa * dfb
    dfe = len(rows) - C
    if dfe <= 0 or dfab <= 0:
        raise ValueError("reference_no_residual_degrees_of_freedom")

    def means(index: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray]:
        weight = np.bincount(index, weights=w, minlength=count)
        total = np.bincount(index, weights=w * y, minlength=count)
        return total / weight, weight

    op_means, op_weights = means(oi, I)
    part_means, part_weights = means(pi, J)
    cell_means, cell_weights = means(ci, C)
    grand = float(np.sum(w * y) / np.sum(w))
    ssa = float(np.sum(op_weights * (op_means - grand) ** 2))
    ssb = float(np.sum(part_weights * (part_means - grand) ** 2))
    ssab = float(
        np.sum(
            cell_weights
            * (
                cell_means
                - op_means[cell_ops]
                - part_means[cell_parts]
                + grand
            )
            ** 2
        )
    )
    sse = float(np.sum(w * (y - cell_means[ci]) ** 2))
    msa, msb, msab, mse = ssa / dfa, ssb / dfb, ssab / dfab, sse / dfe
    r_eff = len(rows) / C
    j_eff = C / I
    i_eff = C / J
    vo = max(0.0, (msa - msab) / (j_eff * r_eff))
    vp = max(0.0, (msb - msab) / (i_eff * r_eff))
    vop = max(0.0, (msab - mse) / r_eff)
    ve = max(0.0, mse)
    total = vo + vp + vop + ve
    if total <= 0:
        raise ValueError("reference_zero_total_variance")
    return {
        "proportion": float(min(1.0, max(0.0, ve / total))),
        "components": {"operator": vo, "part": vp, "interaction": vop, "repeatability": ve},
        "weights": w,
        "dense": (I, J, C, len(rows)),
        "fingerprint": _fingerprint(rows),
    }


def _batch_reference_ratio(simulated: np.ndarray) -> np.ndarray:
    # simulated shape (B, I, J, R)
    B, I, J, R = simulated.shape
    grand = simulated.mean(axis=(1, 2, 3), keepdims=True)
    om = simulated.mean(axis=(2, 3), keepdims=True)
    pm = simulated.mean(axis=(1, 3), keepdims=True)
    cm = simulated.mean(axis=3, keepdims=True)
    ssa = J * R * np.sum((om - grand) ** 2, axis=(1, 2, 3))
    ssb = I * R * np.sum((pm - grand) ** 2, axis=(1, 2, 3))
    ssab = R * np.sum((cm - om - pm + grand) ** 2, axis=(1, 2, 3))
    sse = np.sum((simulated - cm) ** 2, axis=(1, 2, 3))
    dfa, dfb, dfab, dfe = I - 1, J - 1, (I - 1) * (J - 1), I * J * (R - 1)
    msa, msb, msab, mse = ssa / dfa, ssb / dfb, ssab / dfab, sse / dfe
    vo = np.maximum(0.0, (msa - msab) / (J * R))
    vp = np.maximum(0.0, (msb - msab) / (I * R))
    vop = np.maximum(0.0, (msab - mse) / R)
    ve = np.maximum(0.0, mse)
    total = vo + vp + vop + ve
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.divide(ve, total, out=np.full(B, np.nan), where=total > 0)
    return np.clip(p, 0.0, 1.0)


def _reference_interval(
    fit_info: dict[str, Any],
    n_bootstrap: int,
    alpha: float,
    expansion: float = 0.02,
) -> tuple[float, float, str]:
    # The reference deliberately uses its own simulation stream.  It is keyed
    # to the raw data plus a reference salt, not to any kernel output.
    seed = int(fit_info["fingerprint"][:16], 16) % (2**63 - 1)
    rng = np.random.default_rng(seed ^ 0xA5A5A5A5A5A5A5A5)
    I, J, C, N = fit_info["dense"]
    # The reference bootstrap is only used for clean/complete designs.  For an
    # incomplete design we return a conservative full interval rather than
    # pretending a cluster bootstrap is meaningful.
    if C != I * J:
        return 0.0, 1.0, "reference_conservative_full_interval"
    R = N // C
    if R < 2:
        return 0.0, 1.0, "reference_conservative_full_interval"
    comps = fit_info["components"]
    sd = np.sqrt(
        np.asarray(
            [
                comps["operator"],
                comps["part"],
                comps["interaction"],
                comps["repeatability"],
            ]
        )
    )
    grand = 0.0  # grand mean does not affect the ratio
    samples = np.empty(n_bootstrap, dtype=np.float64)
    cursor = 0
    while cursor < n_bootstrap:
        count = min(100, n_bootstrap - cursor)
        a = rng.normal(0.0, sd[0], size=(count, I, 1, 1))
        b = rng.normal(0.0, sd[1], size=(count, 1, J, 1))
        ab = rng.normal(0.0, sd[2], size=(count, I, J, 1))
        e = rng.normal(0.0, sd[3], size=(count, I, J, R))
        samples[cursor : cursor + count] = _batch_reference_ratio(grand + a + b + ab + e)
        cursor += count
    valid = samples[np.isfinite(samples)]
    if valid.size < max(10, n_bootstrap // 3):
        return 0.0, 1.0, "reference_conservative_full_interval"
    lo, hi = np.quantile(valid, [alpha / 2.0, 1.0 - alpha / 2.0])
    lo = max(0.0, float(lo) - max(0.0, expansion))
    hi = min(1.0, float(hi) + max(0.0, expansion))
    return float(lo), float(hi), "independent_parametric_bootstrap"


def reference_diagnose(
    records: Any,
    config: dict[str, Any] | None = None,
    truth: dict[str, Any] | None = None,
    batch_id: str = "",
) -> dict[str, Any]:
    """Compute an independent estimate, interval and truth coverage decision."""

    cfg = dict(config or {})
    n_bootstrap = int(cfg.get("reference_bootstrap", 400))
    alpha = float(cfg.get("alpha", 0.05))
    expansion = float(cfg.get("reference_ci_expansion", cfg.get("ci_expansion", 0.02)))
    truth = dict(truth or {})
    truth_proportion = truth.get("proportion", truth.get("truth_proportion"))
    true_offset_type = truth.get("offset_type", truth.get("true_offset_type"))
    try:
        truth_value = float(truth_proportion) if truth_proportion is not None else None
    except (TypeError, ValueError):
        truth_value = None
    if truth_value is not None and not math.isfinite(truth_value):
        truth_value = None

    try:
        rows = _coerce_records(records)
        if not rows:
            raise ValueError("reference_empty_batch")
        fit_info = _reference_fit(rows)
        lo, hi, method = _reference_interval(
            fit_info, n_bootstrap, alpha, expansion=expansion
        )
    except ValueError as exc:
        return {
            "batch_id": batch_id,
            "valid": False,
            "reason": str(exc),
            "reference_estimate": None,
            "reference_ci": None,
            "truth_proportion": truth_value,
            "covers_truth": None,
            "true_offset_type": true_offset_type,
            "method": "independent_reference",
        }
    covers = (
        bool(lo <= truth_value <= hi) if truth_value is not None else None
    )
    return {
        "batch_id": batch_id,
        "valid": True,
        "reference_estimate": float(fit_info["proportion"]),
        "reference_ci": {"low": lo, "high": hi, "width": max(0.0, hi - lo)},
        "truth_proportion": truth_value,
        "covers_truth": covers,
        "true_offset_type": true_offset_type,
        "method": method,
        "uses_kernel_outputs": False,
    }
