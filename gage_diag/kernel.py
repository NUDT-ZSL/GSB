"""Public diagnostic kernel.

The kernel publishes a canonical estimate whose point value is invariant to the
reporting grouping scheme, a common rescaling of sample weights, and the
resampling convention.  It separately records which convention caused the
observed shift so that an engineer can define the retest scope.
"""

from __future__ import annotations

import math
from typing import Any

from .diagnostics import (
    OFFSET_LABELS,
    Classification,
    classify_offset,
    group_scores,
)
from .estimator import (
    FitResult,
    PreparedData,
    bootstrap_interval,
    fit,
    prepare,
    weighted_mean_and_scale,
)
from .schema import (
    Record,
    config_defaults,
    parse_records,
    validate_records,
)


KERNEL_VERSION = "1.0.0"


def _empty_offset() -> dict[str, Any]:
    return {
        "type": "none",
        "label": OFFSET_LABELS["none"],
        "confidence": 0.0,
        "trigger": "none",
        "signals": {},
        "affected_operators": [],
        "affected_parts": [],
        "affected_cells": [],
        "affected_strata": [],
        "remediation": {"scope": "none"},
        "warnings": [],
    }


def _coerce_records(records: Any) -> tuple[list[Record], list[str]]:
    if records is None:
        return [], ["empty_batch"]
    if isinstance(records, list) and all(isinstance(item, Record) for item in records):
        return list(records), []
    return parse_records(records)


def _rejected_result(
    batch_id: str,
    cfg: dict[str, Any],
    reasons: list[str],
    warnings: list[str],
    validation: Any = None,
) -> dict[str, Any]:
    return {
        "kernel_version": KERNEL_VERSION,
        "batch_id": batch_id,
        "status": "rejected",
        "decision": "reject",
        "low_confidence": True,
        "estimate": None,
        "ci": None,
        "grouping_scheme": cfg.get("grouping_scheme", "cross"),
        "resample_scheme": cfg.get("resample_scheme", "hierarchical"),
        "validation": _validation_dict(validation) if validation is not None else None,
        "fit": None,
        "strata": {
            "scheme": cfg.get("grouping_scheme", "cross"),
            "n_strata": 0,
            "strata": [],
            "affected": [],
        },
        "offset": _empty_offset(),
        "evidence": {
            "type": "none",
            "reason": "batch rejected before estimation",
            "reject_reasons": reasons,
        },
        "warnings": sorted(set(warnings + reasons)),
        "release_basis": {
            "eligible": False,
            "reason": "structural validation failed; no repeatability ratio was published",
        },
    }


def _validation_dict(validation: Any) -> dict[str, Any]:
    return {
        "valid": bool(validation.valid),
        "reasons": list(validation.reasons),
        "warnings": list(validation.warnings),
        "n_operators": int(validation.n_operators),
        "n_parts": int(validation.n_parts),
        "n_cells": int(validation.n_cells),
        "n_replicates": int(validation.n_replicates),
        "min_reps_per_cell": int(validation.min_reps_per_cell),
        "max_reps_per_cell": int(validation.max_reps_per_cell),
        "expected_cells": validation.expected_cells,
        "observed_cells": validation.observed_cells,
        "empty_strata": list(validation.empty_strata),
        "low_confidence": bool(validation.low_confidence),
    }


def _fit_dict(fit_result: FitResult) -> dict[str, Any]:
    return {
        "proportion": fit_result.proportion,
        "variance_components": fit_result.variance_components,
        "mean_squares": fit_result.mean_squares,
        "degrees_of_freedom": fit_result.degrees_of_freedom,
        "sums_of_squares": fit_result.sums_of_squares,
        "total_variance": fit_result.total_variance,
        "residual_sigma": fit_result.residual_sigma,
        "n_effective": fit_result.n_effective,
        "warnings": list(fit_result.warnings),
    }


def _classification_dict(classification: Classification) -> dict[str, Any]:
    return {
        "type": classification.offset_type,
        "label": OFFSET_LABELS.get(classification.offset_type, classification.offset_type),
        "confidence": float(classification.confidence),
        "trigger": classification.trigger,
        "signals": classification.signals,
        "affected_operators": list(classification.affected_operators),
        "affected_parts": list(classification.affected_parts),
        "affected_cells": list(classification.affected_cells),
        "affected_strata": list(classification.affected_strata),
        "remediation": classification.remediation,
        "warnings": list(classification.warnings),
    }


def _scheme_strata(data: PreparedData, scheme: str) -> list[str]:
    if scheme == "operator":
        return list(data.operators)
    if scheme == "part":
        return list(data.parts)
    return [f"{op}|{part}" for op, part in data.cells]


def diagnose_batch(
    records: Any,
    config: dict[str, Any] | None = None,
    batch_id: str = "",
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Diagnose one batch.

    Parameters are raw JSON-like records and a configuration dictionary.  Any
    ``truth`` field in the payload is intentionally ignored: the true offset
    class is only consumed by the independent reference/benchmark path.
    """

    cfg = config_defaults(config)
    batch_id = str(batch_id or (config or {}).get("batch_id") or "batch")
    try:
        rows, parse_warnings = _coerce_records(records)
    except ValueError as exc:
        return _rejected_result(
            batch_id, cfg, ["invalid_record_structure"], [str(exc)]
        )

    validation = validate_records(rows, cfg, parse_warnings=parse_warnings)
    if not validation.valid:
        return _rejected_result(
            batch_id,
            cfg,
            validation.reasons,
            validation.warnings,
            validation=validation,
        )

    try:
        data = prepare(rows, batch_id=batch_id)
        point = fit(data)
    except ValueError as exc:
        return _rejected_result(
            batch_id,
            cfg,
            [str(exc) or "estimation_failure"],
            validation.warnings,
            validation=validation,
        )

    n_bootstrap = max(1, int(cfg.get("n_bootstrap", 400)))
    alpha = float(cfg.get("alpha", 0.05))
    interval = bootstrap_interval(
        data,
        point,
        n_bootstrap=n_bootstrap,
        alpha=alpha,
        min_valid=int(cfg.get("min_ci_count", 200)),
        ci_expansion=float(cfg.get("ci_expansion", 0.02)),
    )
    scores = group_scores(data, point)

    baseline_data: PreparedData | None = None
    baseline_config: dict[str, Any] | None = None
    if isinstance(baseline, dict) and baseline.get("records"):
        try:
            base_rows, _ = _coerce_records(baseline.get("records"))
            if len(base_rows) == len(rows):
                baseline_data = prepare(
                    base_rows, batch_id=str(baseline.get("batch_id", "baseline"))
                )
                raw_baseline_config = baseline.get("config")
                baseline_config = (
                    dict(raw_baseline_config)
                    if isinstance(raw_baseline_config, dict) and raw_baseline_config
                    else None
                )
        except ValueError:
            baseline_data = None

    classification = classify_offset(
        data,
        point,
        scores,
        cfg,
        baseline_data=baseline_data,
        baseline_config=baseline_config,
    )

    scheme = cfg["grouping_scheme"]
    max_repeatability = float(cfg.get("max_repeatability", 0.55))
    max_ci_width = float(cfg.get("max_ci_width", 0.60))
    low_confidence = bool(validation.low_confidence)
    low_reasons: list[str] = []
    if interval.valid_replicates < min(n_bootstrap, int(cfg.get("min_ci_count", 200))):
        low_confidence = True
        low_reasons.append("insufficient_valid_bootstrap_replicates")
    if interval.width > max_ci_width:
        low_confidence = True
        low_reasons.append("interval_too_wide")
    if not math.isfinite(point.proportion) or not math.isfinite(interval.low) or not math.isfinite(interval.high):
        return _rejected_result(
            batch_id,
            cfg,
            ["non_finite_estimate"],
            validation.warnings,
            validation=validation,
        )

    offset_detected = classification.offset_type != "none"
    if offset_detected:
        decision = "retest"
        decision_reason = f"{OFFSET_LABELS[classification.offset_type]} detected"
    elif point.proportion > max_repeatability:
        decision = "retest"
        decision_reason = "repeatability proportion exceeds the configured release limit"
    elif low_confidence:
        decision = "retest"
        decision_reason = "low-confidence interval or structural warning"
    else:
        decision = "release"
        decision_reason = "canonical estimate is within the release limit and no offset source was detected"

    all_cells = [f"{op}|{part}" for op, part in data.cells]
    output = {
        "kernel_version": KERNEL_VERSION,
        "batch_id": batch_id,
        "status": "ok",
        "decision": decision,
        "decision_reason": decision_reason,
        "low_confidence": low_confidence,
        "estimate": point.proportion,
        "ci": {
            "low": interval.low,
            "high": interval.high,
            "width": interval.width,
            "alpha": alpha,
            "method": interval.method,
            "valid_replicates": interval.valid_replicates,
            "requested_replicates": interval.requested_replicates,
            "bootstrap_mean": interval.bootstrap_mean,
            "bootstrap_std": (
                interval.bootstrap_std
                if math.isfinite(interval.bootstrap_std)
                else None
            ),
        },
        "grouping_scheme": scheme,
        "resample_scheme": cfg["resample_scheme"],
        "validation": _validation_dict(validation),
        "fit": _fit_dict(point),
        "strata": {
            "scheme": scheme,
            "n_strata": len(_scheme_strata(data, scheme)),
            "strata": _scheme_strata(data, scheme),
            "affected": list(classification.affected_strata),
            "all_cells": all_cells,
        },
        "offset": _classification_dict(classification),
        "evidence": {
            "type": classification.offset_type,
            "label": OFFSET_LABELS.get(
                classification.offset_type, classification.offset_type
            ),
            "trigger": classification.trigger,
            "affected_operators": list(classification.affected_operators),
            "affected_parts": list(classification.affected_parts),
            "affected_cells": list(classification.affected_cells),
            "affected_strata": list(classification.affected_strata),
            "signals": classification.signals,
            "remediation": classification.remediation,
        },
        "weight_diagnostics": weighted_mean_and_scale(data),
        "warnings": sorted(set(validation.warnings + point.warnings + low_reasons + classification.warnings)),
        "release_basis": {
            "eligible": decision == "release",
            "reason": decision_reason,
            "estimate_limit": max_repeatability,
            "ci_width_limit": max_ci_width,
        },
    }
    return output


def diagnose_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Diagnose a JSON payload containing one batch or a list of batches."""

    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    if "batches" in payload and isinstance(payload["batches"], list):
        results = [
            diagnose_payload(batch) for batch in payload["batches"]
        ]
        return {"kernel_version": KERNEL_VERSION, "batches": results}

    records = payload.get("records", [])
    config = payload.get("config", {})
    batch_id = payload.get("batch_id", "")
    baseline = payload.get("baseline")
    return diagnose_batch(records, config=config, batch_id=batch_id, baseline=baseline)
