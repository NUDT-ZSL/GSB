from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from . import CONFIDENCE_TOLERANCE, P99_CONFIDENCE_TOLERANCE, P99_MIN_SHARD_COUNT
from .utils import ensure_dir, write_json

ACCOUNT_FIELDS = [
    "account_rank",
    "sample_id",
    "barcode",
    "input_route_label",
    "delivery_order",
    "aspect_ratio",
    "aspect_bucket",
    "shard_id",
    "intra_shard_index",
    "reference_label",
    "measured_label",
    "label_match",
    "reference_confidence",
    "measured_confidence",
    "absolute_confidence_error",
    "relative_confidence_error",
    "within_confidence_tolerance",
    "ownership_match",
    "violation_reasons",
]

OWNERSHIP_FIELDS = [
    "sample_id",
    "barcode",
    "input_route_label",
    "delivery_order",
    "shard_id",
    "intra_shard_index",
    "output_sample_id",
    "output_barcode",
    "measured_label",
    "ownership_match",
]


def load_reference(reference_dir: str | Path) -> dict[str, dict[str, Any]]:
    reference_dir = Path(reference_dir)
    result: dict[str, dict[str, Any]] = {}
    with (reference_dir / "reference.jsonl").open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                record = json.loads(line)
                result[record["sample_id"]] = record
    if not result:
        raise FileNotFoundError(f"empty reference output in {reference_dir}")
    return result


def load_result_records(run_dir: str | Path) -> dict[str, dict[str, Any]]:
    run_dir = Path(run_dir)
    result: dict[str, dict[str, Any]] = {}
    with (run_dir / "sample_results.jsonl").open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                record = json.loads(line)
                result[record["sample_id"]] = record
    return result


def build_account_rows(
    manifest: dict[str, Any],
    measured_by_id: dict[str, dict[str, Any]],
    reference_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    samples = sorted(
        manifest["samples"],
        key=lambda sample: (int(sample["delivery_order"]), sample["sample_id"]),
    )
    rows: list[dict[str, Any]] = []
    for rank, sample in enumerate(samples, start=1):
        sample_id = sample["sample_id"]
        measured = measured_by_id.get(sample_id)
        reference = reference_by_id.get(sample_id)
        if measured is None or reference is None:
            raise KeyError(f"missing output or reference for {sample_id}")

        reference_label = int(reference["reference_route_label"])
        measured_label = int(measured["route_label"])
        reference_confidence = float(reference["confidence"])
        measured_confidence = float(measured["confidence"])
        absolute_error = abs(measured_confidence - reference_confidence)
        relative_error = absolute_error / max(abs(reference_confidence), 1e-12)
        label_match = reference_label == measured_label
        ownership_match = (
            measured.get("sample_id") == sample_id
            and measured.get("barcode") == sample["barcode"]
        )
        within_tolerance = relative_error <= CONFIDENCE_TOLERANCE
        reasons: list[str] = []
        if not label_match:
            reasons.append("label_mismatch")
        if not within_tolerance:
            reasons.append("confidence_relative_error_exceeds_1e-4")
        if not ownership_match:
            reasons.append("ownership_mismatch")

        rows.append(
            {
                "account_rank": rank,
                "sample_id": sample_id,
                "barcode": sample["barcode"],
                "input_route_label": int(sample["route_label"]),
                "delivery_order": int(sample["delivery_order"]),
                "aspect_ratio": float(sample["aspect_ratio"]),
                "aspect_bucket": sample.get("aspect_bucket", f"{float(sample['aspect_ratio']):.2f}"),
                "shard_id": int(measured["shard_id"]),
                "intra_shard_index": int(measured["intra_shard_index"]),
                "reference_label": reference_label,
                "measured_label": measured_label,
                "label_match": bool(label_match),
                "reference_confidence": reference_confidence,
                "measured_confidence": measured_confidence,
                "absolute_confidence_error": absolute_error,
                "relative_confidence_error": relative_error,
                "within_confidence_tolerance": bool(within_tolerance),
                "ownership_match": bool(ownership_match),
                "violation_reasons": ";".join(reasons),
            }
        )
    return rows


def percentile_99(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    return float(np.percentile(values, 99, method="linear"))


def summarize_account(rows: list[dict[str, Any]], shard_count: int) -> dict[str, Any]:
    errors = np.asarray([row["relative_confidence_error"] for row in rows], dtype=np.float64)
    n = len(rows)
    label_mismatches = sum(not row["label_match"] for row in rows)
    ownership_mismatches = sum(not row["ownership_match"] for row in rows)
    confidence_outliers = sum(not row["within_confidence_tolerance"] for row in rows)
    p99 = percentile_99(errors)
    max_error = float(errors.max()) if n else 0.0
    allowed_outliers = n * 0.001 + 1e-12

    aspect_stats: dict[str, dict[str, Any]] = {}
    for bucket in sorted({row["aspect_bucket"] for row in rows}):
        bucket_rows = [row for row in rows if row["aspect_bucket"] == bucket]
        bucket_errors = np.asarray([row["relative_confidence_error"] for row in bucket_rows], dtype=np.float64)
        aspect_stats[bucket] = {
            "sample_count": len(bucket_rows),
            "max_relative_error": float(bucket_errors.max()) if bucket_errors.size else 0.0,
            "p99_relative_error": percentile_99(bucket_errors),
            "confidence_outliers": sum(not row["within_confidence_tolerance"] for row in bucket_rows),
            "p99_limit": P99_CONFIDENCE_TOLERANCE if shard_count >= 4 else None,
            "p99_pass": (
                percentile_99(bucket_errors) <= P99_CONFIDENCE_TOLERANCE
                if shard_count >= 4
                else True
            ),
        }

    first_violation = next((row for row in rows if row["violation_reasons"]), None)
    p99_required = shard_count >= P99_MIN_SHARD_COUNT
    gates = {
        "label_exact_match": label_mismatches == 0,
        "ownership_zero_mismatch": ownership_mismatches == 0,
        "confidence_tolerance": confidence_outliers <= allowed_outliers and max_error <= CONFIDENCE_TOLERANCE + 1e-15,
        "outlier_count_rate": confidence_outliers <= allowed_outliers,
        "p99_limit_for_shards_ge_4": (p99 <= P99_CONFIDENCE_TOLERANCE) if p99_required else True,
        "aspect_p99_limit": all(item["p99_pass"] for item in aspect_stats.values()),
    }
    return {
        "sample_count": n,
        "shard_count": shard_count,
        "label_mismatches": label_mismatches,
        "ownership_mismatches": ownership_mismatches,
        "confidence_outliers": confidence_outliers,
        "allowed_confidence_outliers": int(np.floor(allowed_outliers)) if allowed_outliers < 1 else n // 1000,
        "max_relative_confidence_error": max_error,
        "p99_relative_confidence_error": p99,
        "p99_required": p99_required,
        "aspect_stats": aspect_stats,
        "first_violation": None
        if first_violation is None
        else {
            "account_rank": first_violation["account_rank"],
            "sample_id": first_violation["sample_id"],
            "barcode": first_violation["barcode"],
            "shard_id": first_violation["shard_id"],
            "intra_shard_index": first_violation["intra_shard_index"],
            "reasons": first_violation["violation_reasons"].split(";"),
            "relative_confidence_error": first_violation["relative_confidence_error"],
        },
        "gates": gates,
        "pass": all(gates.values()),
    }


def write_account_outputs(run_dir: str | Path, rows: list[dict[str, Any]], summary: dict[str, Any]) -> dict[str, Path]:
    run_dir = ensure_dir(run_dir)
    account_path = run_dir / "sample_account.csv"
    with account_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ACCOUNT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    deviation_rows = [row for row in rows if row["violation_reasons"]]
    deviation_path = run_dir / "deviation_list.csv"
    with deviation_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ACCOUNT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(deviation_rows)

    ownership_path = run_dir / "ownership_map.csv"
    with ownership_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OWNERSHIP_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    "sample_id": row["sample_id"],
                    "barcode": row["barcode"],
                    "input_route_label": row["input_route_label"],
                    "delivery_order": row["delivery_order"],
                    "shard_id": row["shard_id"],
                    "intra_shard_index": row["intra_shard_index"],
                    "output_sample_id": row["sample_id"],
                    "output_barcode": row["barcode"],
                    "measured_label": row["measured_label"],
                    "ownership_match": row["ownership_match"],
                }
            )

    write_json(run_dir / "account_summary.json", summary)
    return {
        "account_csv": account_path,
        "deviation_csv": deviation_path,
        "ownership_csv": ownership_path,
        "account_summary_json": run_dir / "account_summary.json",
    }


def write_result_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    return path


def barcode_set(manifest: dict[str, Any]) -> set[str]:
    return {sample["barcode"] for sample in manifest["samples"]}


def result_barcode_set(records_by_id: dict[str, dict[str, Any]]) -> set[str]:
    return {record["barcode"] for record in records_by_id.values()}
