from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

import numpy as np

from .generator import PartSample
from .inference import InferenceResult


def _jsonable(value):
    if isinstance(value, dict):
        return {str(key): _jsonable(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (np.floating,)):
        value = float(value)
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def _write_json(path: Path, payload: dict) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(_jsonable(payload), handle, ensure_ascii=False, indent=2, sort_keys=False)


def write_audit(
    result: InferenceResult,
    out_root: str | Path,
    *,
    samples: list[PartSample] | None = None,
    extra: dict | None = None,
) -> dict[str, str]:
    """Persist a self-contained trace for one arrangement of one sample set."""

    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}_{result.config.digest()}_{uuid.uuid4().hex[:6]}"
    run_dir = out_root / run_id
    run_dir.mkdir(parents=True, exist_ok=False)

    sample_manifest = []
    if samples is not None:
        sample_manifest = [
            {
                "serial": sample.serial,
                "occurrence": sample.occurrence,
                "n_tiles": sample.n_tiles,
                "label": sample.label,
                "fingerprint": sample.fingerprint,
                "extremes": sample.extremes,
            }
            for sample in samples
        ]

    payload = {
        "schema_version": "aero-defect-audit/1.0",
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "config": result.config.to_dict(),
        "config_digest": result.config.digest(),
        "summary": result.summary,
        "batches": [batch.to_dict() for batch in result.batches],
        "samples": sample_manifest,
        "fallback": {
            "enabled": result.config.fallback != "none",
            "round_marked": result.summary["fallback_round"],
            "count": result.summary["fallback_count"],
            "serials": result.summary["fallback_serials"],
        },
        "extra": extra or {},
    }
    run_json = run_dir / "run.json"
    _write_json(run_json, payload)

    score_csv = run_dir / "per_part_scores.csv"
    score_fields = [
        "run_id",
        "serial",
        "occurrence",
        "label",
        "order_rank",
        "batch_id",
        "position_in_batch",
        "micro_batch_size",
        "order",
        "shuffle_seed",
        "pad_fill",
        "n_tiles",
        "padding_tiles",
        "score",
        "reference_score",
        "abs_diff",
        "within_tolerance",
        "fallback",
        "fallback_stage",
        "duplicate_adjusted",
        "serial_content_conflict",
        "extremes",
        "tile_mask",
        "expected_tile_mask",
    ]
    with score_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=score_fields)
        writer.writeheader()
        for rec in result.records:
            writer.writerow(
                {
                    "run_id": run_id,
                    "serial": rec.serial,
                    "occurrence": rec.occurrence,
                    "label": rec.label,
                    "order_rank": rec.order_rank,
                    "batch_id": rec.batch_id,
                    "position_in_batch": rec.position_in_batch,
                    "micro_batch_size": result.config.micro_batch_size,
                    "order": result.config.order,
                    "shuffle_seed": (
                        result.config.shuffle_seed if result.config.order == "shuffle" else ""
                    ),
                    "pad_fill": result.config.pad_fill,
                    "n_tiles": rec.n_tiles,
                    "padding_tiles": rec.padding_tiles,
                    "score": repr(rec.score),
                    "reference_score": repr(rec.reference_score),
                    "abs_diff": repr(rec.abs_diff),
                    "within_tolerance": rec.within_tolerance,
                    "fallback": rec.fallback,
                    "fallback_stage": rec.fallback_stage,
                    "duplicate_adjusted": rec.duplicate_adjusted,
                    "serial_content_conflict": rec.serial_content_conflict,
                    "extremes": rec.extremes,
                    "tile_mask": rec.tile_mask,
                    "expected_tile_mask": rec.expected_tile_mask,
                }
            )

    serial_json = run_dir / "scores_by_serial.json"
    serial_records: dict[str, list[dict]] = {}
    for rec in result.records:
        serial_records.setdefault(rec.serial, []).append(
            {
                "occurrence": rec.occurrence,
                "fingerprint": rec.fingerprint,
                "label": rec.label,
                "batch_id": rec.batch_id,
                "position_in_batch": rec.position_in_batch,
                "order_rank": rec.order_rank,
                "micro_batch_size": result.config.micro_batch_size,
                "order": result.config.order,
                "shuffle_seed": (
                    result.config.shuffle_seed if result.config.order == "shuffle" else None
                ),
                "pad_fill": result.config.pad_fill,
                "n_tiles": rec.n_tiles,
                "padding_tiles": rec.padding_tiles,
                "score": rec.score,
                "reference_score": rec.reference_score,
                "abs_diff": rec.abs_diff,
                "within_tolerance": rec.within_tolerance,
                "fallback": rec.fallback,
                "fallback_stage": rec.fallback_stage,
                "duplicate_adjusted": rec.duplicate_adjusted,
                "serial_content_conflict": rec.serial_content_conflict,
            }
        )
    _write_json(serial_json, serial_records)

    tile_csv = run_dir / "tile_masks.csv"
    tile_fields = [
        "run_id",
        "serial",
        "occurrence",
        "batch_id",
        "tile_index",
        "is_padding",
        "included_in_score",
        "expected_mask_bit",
        "actual_mask_bit",
        "tile_logit_raw",
        "score_from_valid_only",
    ]
    with tile_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=tile_fields)
        writer.writeheader()
        for rec in result.records:
            for tile_idx, (mask_bit, expected_bit, included, logit) in enumerate(
                zip(
                    rec.tile_mask,
                    rec.expected_tile_mask,
                    rec.tile_included_in_score,
                    rec.tile_logits_raw,
                )
            ):
                writer.writerow(
                    {
                        "run_id": run_id,
                        "serial": rec.serial,
                        "occurrence": rec.occurrence,
                        "batch_id": rec.batch_id,
                        "tile_index": tile_idx,
                        "is_padding": mask_bit == "0",
                        "included_in_score": included,
                        "expected_mask_bit": expected_bit,
                        "actual_mask_bit": mask_bit,
                        "tile_logit_raw": "" if mask_bit == "0" else repr(logit),
                        "score_from_valid_only": rec.output_from_valid_only,
                    }
                )

    batch_jsonl = run_dir / "batches.jsonl"
    with batch_jsonl.open("w", encoding="utf-8") as handle:
        for batch in result.batches:
            handle.write(json.dumps(_jsonable(batch.to_dict()), ensure_ascii=False) + "\n")

    return {
        "run_dir": str(run_dir),
        "run_json": str(run_json),
        "scores_by_serial_json": str(serial_json),
        "per_part_scores_csv": str(score_csv),
        "tile_masks_csv": str(tile_csv),
        "batches_jsonl": str(batch_jsonl),
    }

