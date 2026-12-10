from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .kernel import TrainingResult
from .schema import Record


def write_csv(path: Path, rows: Sequence[dict[str, Any]], fieldnames: Sequence[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            normalized = {}
            for key in fieldnames:
                value = row.get(key, "")
                if isinstance(value, (np.bool_, bool)):
                    value = "true" if bool(value) else "false"
                elif isinstance(value, (np.integer,)):
                    value = int(value)
                elif isinstance(value, (np.floating,)):
                    value = float(value)
                normalized[key] = value
            writer.writerow(normalized)


def write_training_outputs(
    output_dir: str | Path,
    result: TrainingResult,
    records: Sequence[Record],
    *,
    comparison: dict[str, Any] | None = None,
    timing: dict[str, float] | None = None,
    checks: dict[str, Any] | None = None,
) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    np.savez(
        out / "gradients.npz",
        embedding_weight=result.gradients["embedding.weight"],
        classifier_weight=result.gradients["classifier.weight"],
        classifier_bias=result.gradients["classifier.bias"],
    )
    np.savez(
        out / "updated_parameters.npz",
        embedding_weight=result.updated_parameters["embedding.weight"],
        classifier_weight=result.updated_parameters["classifier.weight"],
        classifier_bias=result.updated_parameters["classifier.bias"],
    )
    optimizer_arrays = dict(result.optimizer_state_arrays)
    if optimizer_arrays:
        np.savez(out / "optimizer_state.npz", **optimizer_arrays)
    np.savez(
        out / "loss_sequence.npz",
        record_ids=np.asarray([record.record_id for record in records], dtype=np.int64),
        losses=result.record_losses,
    )

    accounting_fields = [
        "record_id",
        "source_line",
        "label",
        "collection_order",
        "sample_weight",
        "declared_length",
        "index_count",
        "mask_valid_count",
        "tail_padding_length",
        "valid_contact_weight",
        "tail_padding_occupancy",
        "tail_padding_gradient_contribution",
        "window_id",
        "microbatch_id",
        "embedding_update",
        "classifier_update",
        "disposition",
        "disposition_reason",
    ]
    write_csv(out / "record_accounting.csv", result.accounting_rows, accounting_fields)

    disposition_fields = [
        "record_id",
        "source_line",
        "label",
        "collection_order",
        "valid_contact_weight",
        "tail_padding_occupancy",
        "window_id",
        "microbatch_id",
        "embedding_update",
        "classifier_update",
        "disposition",
        "disposition_reason",
    ]
    write_csv(out / "record_disposition.csv", result.accounting_rows, disposition_fields)

    window_fields = [
        "window_id",
        "record_count",
        "microbatch_count",
        "record_ids",
        "sample_weight_sum",
        "valid_contact_weight",
        "valid_contact_hits",
        "tail_padding_slots",
        "tail_padding_occupancy",
        "weighted_loss_numerator",
        "window_mean_weighted_loss",
    ]
    write_csv(out / "window_ledger.csv", result.window_rows, window_fields)

    attribution_fields = [
        "record_id",
        "source_line",
        "label",
        "contact_index",
        "occurrence_count",
        "window_id",
        "microbatch_id",
        "contribution_l2",
        "contribution_sha256",
    ]
    write_csv(out / "record_index_attribution.csv", result.attribution_rows, attribution_fields)

    loss_rows = [
        {
            "record_id": record.record_id,
            "source_line": record.line_number,
            "label": record.label,
            "record_loss": float(result.record_losses[position]),
            "weighted_loss_contribution": record.weight
            * float(result.record_losses[position])
            / sum(item.weight for item in records),
        }
        for position, record in enumerate(records)
    ]
    write_csv(out / "loss_sequence.csv", loss_rows, ["record_id", "source_line", "label", "record_loss", "weighted_loss_contribution"])

    report = {
        "kernel_format": result.summary["kernel_format"],
        "config": result.summary["config"],
        "summary": result.summary,
        "tensor_hashes": result.tensor_hashes,
        "timing": timing or {},
        "checks": checks or {},
        "comparison": comparison or {},
    }
    with (out / "run_report.json").open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)

    with (out / "tensor_hashes.json").open("w", encoding="utf-8") as handle:
        json.dump(result.tensor_hashes, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return out / "run_report.json"
