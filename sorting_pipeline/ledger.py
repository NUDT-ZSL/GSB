from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .config import class_order
from .io_utils import read_jsonl, write_json, write_jsonl


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _probability_map(row: dict[str, Any], prefix: str, labels: list[str]) -> dict[str, float]:
    values = [float(row[f"{prefix}_{label}"]) for label in labels]
    total = sum(values)
    if total <= 1e-15:
        values = [1.0 / len(labels)] * len(labels)
        total = 1.0
    return {label: float(value / total) for label, value in zip(labels, values)}


def write_ledger(
    config: dict[str, Any],
    output_dir: Path,
    probability_rows: list[dict[str, Any]],
    divergence_rows: list[dict[str, Any]],
    calibration_rows: list[dict[str, Any]],
    decision_rows: list[dict[str, Any]],
    batch_rows: list[dict[str, Any]],
    thresholds: dict[str, Any],
) -> dict[str, Any]:
    labels = class_order(config)
    divergence_by_id = {row["component_id"]: row for row in divergence_rows}
    calibration_by_id = {row["component_id"]: row for row in calibration_rows}
    decision_by_id = {row["component_id"]: row for row in decision_rows}

    records: list[dict[str, Any]] = []
    for probability_row in probability_rows:
        component_id = probability_row["component_id"]
        divergence_row = divergence_by_id[component_id]
        calibration_row = calibration_by_id[component_id]
        decision_row = decision_by_id[component_id]
        records.append(
            {
                "ledger_type": "component",
                "component_id": component_id,
                "source_batch": probability_row["source_batch"],
                "split_role": probability_row["split_role"],
                "material_code": int(probability_row["material_code"]),
                "true_label": probability_row["true_label"],
                "case_type": probability_row["case_type"],
                "boundary_flag": bool(probability_row["boundary_flag"]),
                "probabilities": {
                    "logistic_regression": _probability_map(probability_row, "p_lr", labels),
                    "gradient_boosting": _probability_map(probability_row, "p_gbt", labels),
                    "random_forest": _probability_map(probability_row, "p_rf", labels),
                    "ensemble_before": _probability_map(probability_row, "p_ensemble", labels),
                    "ensemble_after": _probability_map(calibration_row, "p_after", labels),
                },
                "predictions": {
                    "logistic_regression": probability_row["pred_lr"],
                    "gradient_boosting": probability_row["pred_gbt"],
                    "random_forest": probability_row["pred_rf"],
                    "ensemble_before": probability_row["pred_ensemble"],
                    "ensemble_after": calibration_row["pred_after"],
                },
                "divergence": {
                    "max_prob_spread": float(divergence_row["max_prob_spread"]),
                    "label_disagreement_count": int(divergence_row["label_disagreement_count"]),
                    "divergence_score": float(divergence_row["divergence_score"]),
                },
                "interval": {
                    "prob_before": float(calibration_row["prob_before"]),
                    "prob_after": float(calibration_row["prob_after"]),
                    "lower_bound": float(calibration_row["lower_bound"]),
                    "upper_bound": float(calibration_row["upper_bound"]),
                    "width": float(calibration_row["interval_width"]),
                    "conformal_q": float(calibration_row["conformal_q"]),
                    "target_coverage": float(calibration_row["target_coverage"]),
                },
                "rejection": {
                    "is_trusted": bool(decision_row["is_trusted"]),
                    "requires_manual_review": bool(decision_row["requires_manual_review"]),
                    "condition_codes": [
                        code
                        for code in decision_row["rejection_condition_codes"].split("|")
                        if code
                    ],
                    "true_misclassification": bool(decision_row["true_misclassification"]),
                    "misclassification_intercepted": bool(
                        decision_row["misclassification_intercepted"]
                    ),
                    "false_rejection": bool(decision_row["false_rejection"]),
                },
                "threshold_snapshot": thresholds,
            }
        )

    ledger_path = output_dir / "ledger.jsonl"
    write_jsonl(ledger_path, records)
    batch_ledger_path = output_dir / "ledger_batch_summary.json"
    write_json(batch_ledger_path, {"ledger_type": "batch_summary", "batches": batch_rows})
    manifest = {
        "ledger_path": str(ledger_path),
        "batch_ledger_path": str(batch_ledger_path),
        "component_record_count": len(records),
        "ledger_sha256": _sha256(ledger_path),
        "batch_summary_sha256": _sha256(batch_ledger_path),
        "query_examples": [
            "python scripts/query_ledger.py --component-id C-B018-07",
            "python scripts/query_ledger.py --batch B018",
        ],
    }
    write_json(output_dir / "ledger_manifest.json", manifest)
    return manifest


def query_ledger(
    ledger_path: Path,
    component_id: str | None = None,
    batch_id: str | None = None,
    only_rejected: bool = False,
) -> list[dict[str, Any]]:
    records = read_jsonl(ledger_path)
    if component_id:
        records = [row for row in records if row.get("component_id") == component_id]
    if batch_id:
        records = [row for row in records if row.get("source_batch") == batch_id]
    if only_rejected:
        records = [row for row in records if row.get("rejection", {}).get("requires_manual_review")]
    return records


def read_batch_summary(ledger_batch_path: Path) -> list[dict[str, Any]]:
    with ledger_batch_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    return list(payload["batches"])
