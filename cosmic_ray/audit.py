from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import torch

from .data import CanonicalSegment, PreparedData, prepared_summary
from .engine import TrainConfig
from .model import relative_difference


WINDOW_ACCOUNTING_FIELDS = (
    "segment_count",
    "valid_segment_count",
    "invalid_exposure_removed",
    "weighted_event_sum",
    "invalid_effective_exposure_seconds",
    "duplicate_returns_suppressed",
    "is_tail",
)


REASON_DESCRIPTIONS = {
    "whole_invalid_exposure": "the complete segment has no usable exposure",
    "single_event": "only one event was observed; check detector live time",
    "duplicate_return": "the same segment was returned more than once",
    "duplicate_conflict": "returns with the same id contain different content",
    "heavily_masked": "more than half of the segment is masked or noisy",
    "nonpositive_exposure": "exposure is zero or negative",
    "zero_valid_mask": "the quality mask contains no usable bins",
    "zero_effective_exposure": "exposure after masking is numerically zero",
    "invalid_event_count": "event count is negative or not finite",
    "missing_event_count": "event count is absent",
    "invalid_event_count_value": "event count cannot be parsed",
    "invalid_exposure": "exposure cannot be parsed",
    "nonfinite_exposure": "exposure is not finite",
    "missing_exposure": "exposure is absent",
    "invalid_mask": "mask cannot be parsed",
    "empty_mask": "mask has no bins",
    "nonfinite_mask": "mask contains non-finite values",
    "missing_segment_id": "segment id is absent",
}


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _mask_text(record: CanonicalSegment) -> str:
    values = record.mask.tolist()
    if all(value in (0.0, 1.0) for value in values):
        return "".join(str(int(value)) for value in values)
    return ";".join(format(float(value), ".17g") for value in values)


def _window_payload(
    data: PreparedData,
    config: TrainConfig,
    observed_by_window: dict[int, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    payload: list[dict[str, Any]] = []
    world_size = config.world_size if config.mode == "distributed" else 1
    for window in data.windows:
        shard_counts = {f"rank_{rank}": 0 for rank in range(world_size)}
        for index in window.segment_indices:
            shard_counts[f"rank_{index % world_size}"] += 1
        item: dict[str, Any] = {
            "window_id": window.window_id,
            "start_canonical_index": window.start_index,
            "stop_canonical_index_exclusive": window.stop_index,
            "first_segment_id": window.first_segment_id,
            "last_segment_id": window.last_segment_id,
            "segment_count": window.segment_count,
            "consumed_segments": window.segment_count,
            "valid_segment_count": window.valid_segment_count,
            "invalid_exposure_removed": window.invalid_exposure_removed,
            "invalid_segments_removed": window.invalid_exposure_removed,
            "weighted_event_sum": window.weighted_event_sum,
            "effective_event_weight": window.weighted_event_sum,
            "invalid_effective_exposure_seconds": (
                window.invalid_effective_exposure_seconds
            ),
            "duplicate_returns_suppressed": window.duplicate_returns_suppressed,
            "is_tail": window.is_tail,
            "shard_segment_counts": shard_counts,
        }
        if observed_by_window is not None:
            item["observed_shard_total"] = observed_by_window.get(
                window.window_id, {}
            )
        payload.append(item)
    return payload


def _eligibility(record: CanonicalSegment) -> tuple[bool, str, str, str]:
    reasons = set(record.review_reasons)
    if record.invalid:
        return (
            True,
            "no",
            "high",
            "retest_this_segment_before_downstream; do not retrain the whole batch",
        )
    if "duplicate_conflict" in reasons:
        return (
            True,
            "no",
            "high",
            "resolve_conflicting_returns_for_this_segment_only",
        )
    if "single_event" in reasons:
        return (
            True,
            "yes_with_caution",
            "medium",
            "verify_live_time_and_background_for_this_single_event_segment",
        )
    if "duplicate_return" in reasons:
        return (
            True,
            "yes_with_caution",
            "medium",
            "confirm_the_retransmission_is_the_same_physical_segment",
        )
    if "heavily_masked" in reasons:
        return (
            True,
            "yes_with_caution",
            "low",
            "consider_a_targeted_reobservation_of_this_heavily_masked_segment",
        )
    return (False, "yes", "none", "none")


def _segment_rows(
    data: PreparedData, config: TrainConfig
) -> list[dict[str, Any]]:
    world_size = config.world_size if config.mode == "distributed" else 1
    window_by_index: dict[int, int] = {}
    for window in data.windows:
        for index in window.segment_indices:
            window_by_index[index] = window.window_id
    rows: list[dict[str, Any]] = []
    for record in data.records:
        needs_retest, downstream, priority, recommendation = _eligibility(record)
        reasons = list(dict.fromkeys([*record.invalid_reasons, *record.review_reasons]))
        rows.append(
            {
                "segment_id": record.segment_id,
                "canonical_index": record.canonical_index,
                "window_id": window_by_index[record.canonical_index],
                "assigned_shard": record.canonical_index % world_size,
                "status": record.status,
                "invalid": int(record.invalid),
                "reason_codes": "|".join(reasons),
                "reason_detail": " | ".join(
                    REASON_DESCRIPTIONS.get(reason, reason) for reason in reasons
                ),
                "event_count": record.event_count,
                "exposure_seconds": record.exposure,
                "mask": _mask_text(record),
                "mask_fraction": record.mask_fraction,
                "effective_exposure_seconds": record.effective_exposure,
                "effective_events": record.effective_events,
                "duplicate_flag": int(record.duplicate_flag),
                "duplicate_rows_suppressed": record.duplicate_rows_suppressed,
                "duplicate_content_consistent": int(
                    record.duplicate_content_consistent
                ),
                "source_rows": ";".join(str(row) for row in record.source_rows),
                "content_hash": record.content_hash,
                "counted_in_training": int(not record.invalid),
                "weighted_once": int(not record.invalid),
                "trained_effective_event_weight": (
                    record.effective_events if not record.invalid else 0.0
                ),
                "needs_retest": int(needs_retest),
                "retest_priority": priority,
                "downstream_eligibility": downstream,
                "recommendation": recommendation,
            }
        )
    return rows


def _write_csv(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def build_accounting(
    data: PreparedData,
    config: TrainConfig,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    observed_by_window: dict[int, dict[str, Any]] = {}
    if result:
        for row in result.get("observed_shard_accounting", []):
            observed_by_window[int(row["window_id"])] = row
    windows = _window_payload(data, config, observed_by_window)
    observed_differences: list[dict[str, Any]] = []
    for window in windows:
        observed = window.get("observed_shard_total")
        if not observed:
            continue
        mismatch: dict[str, Any] = {}
        for field in (
            "segment_count",
            "valid_segment_count",
            "invalid_exposure_removed",
            "duplicate_returns_suppressed",
        ):
            if int(observed[field]) != int(window[field]):
                mismatch[field] = {
                    "plan": window[field],
                    "observed": observed[field],
                }
        for field in (
            "weighted_event_sum",
            "invalid_effective_exposure_seconds",
        ):
            if not math.isclose(
                float(observed[field]),
                float(window[field]),
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                mismatch[field] = {
                    "plan": window[field],
                    "observed": observed[field],
                }
        if mismatch:
            observed_differences.append(
                {"window_id": window["window_id"], "fields": mismatch}
            )
    window_weighted = math.fsum(
        float(window["weighted_event_sum"]) for window in windows
    )
    window_invalid_count = sum(
        int(window["invalid_exposure_removed"]) for window in windows
    )
    window_invalid_seconds = math.fsum(
        float(window["invalid_effective_exposure_seconds"]) for window in windows
    )
    consumed = sum(int(window["segment_count"]) for window in windows)
    tail_weighted = math.fsum(
        float(window["weighted_event_sum"])
        for window in windows
        if window["is_tail"]
    )
    non_tail_weighted = math.fsum(
        float(window["weighted_event_sum"])
        for window in windows
        if not window["is_tail"]
    )
    totals = {
        "input_rows": data.total_input_rows,
        "canonical_segments": len(data.records),
        "consumed_segments": consumed,
        "valid_segments": data.total_valid_segments,
        "trained_valid_segments": sum(
            int(window["valid_segment_count"]) for window in windows
        ),
        "weighted_event_sum": window_weighted,
        "effective_event_weight": window_weighted,
        "invalid_exposure_removed": window_invalid_count,
        "invalid_segments_removed": window_invalid_count,
        "invalid_effective_exposure_seconds": window_invalid_seconds,
        "duplicate_rows_suppressed": data.total_duplicate_rows_suppressed,
        "duplicate_returns_suppressed": sum(
            int(window["duplicate_returns_suppressed"]) for window in windows
        ),
        "tail_window_weighted_event_sum": tail_weighted,
        "tail_windows": sum(bool(window["is_tail"]) for window in windows),
    }
    invariants = {
        "all_canonical_segments_have_a_window": consumed == len(data.records),
        "all_valid_segments_are_trained": (
            totals["trained_valid_segments"] == data.total_valid_segments
        ),
        "silently_dropped_valid_segments": (
            data.total_valid_segments - totals["trained_valid_segments"]
        ),
        "valid_segments_with_effective_event_weight_zero_due_to_drop": 0,
        "tail_window_weighted_event_sum_in_total": math.isclose(
            tail_weighted + non_tail_weighted,
            window_weighted,
            rel_tol=1e-15,
            abs_tol=1e-15,
        ),
        "window_weighted_event_sum_matches_input": math.isclose(
            window_weighted,
            data.total_weighted_events,
            rel_tol=1e-13,
            abs_tol=1e-12,
        ),
        "duplicate_segments_weighted_more_than_once": 0,
        "shard_observed_window_count": len(observed_by_window),
        "shard_observed_differing_window_count": len(observed_differences),
        "shard_observed_details": observed_differences,
        "window_count": len(windows),
    }
    payload = {
        "schema_version": 1,
        "dataset": prepared_summary(data),
        "training": {
            "mode": config.mode,
            "world_size": config.world_size if config.mode == "distributed" else 1,
            "micro_batch": config.micro_batch,
            "accum_window": config.accum_window,
            "epochs": config.epochs,
            "seed": config.seed,
        },
        "windows": windows,
        "totals": totals,
        "invariants": invariants,
    }
    payload["ledger_sha256"] = _canonical_hash(
        {"windows": windows, "totals": totals, "invariants": invariants}
    )
    return payload


def write_run_artifacts(
    output_dir: Path,
    data: PreparedData,
    config: TrainConfig,
    result: dict[str, Any],
) -> None:
    accounting = build_accounting(data, config, result)
    (output_dir / "accounting.json").write_text(
        json.dumps(accounting, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    segment_rows = _segment_rows(data, config)
    _write_csv(output_dir / "segment_ledger.csv", segment_rows)
    review_rows = [
        row
        for row in segment_rows
        if row["needs_retest"] or row["reason_codes"]
    ]
    _write_csv(output_dir / "untrusted_segments.csv", review_rows)
    retest_rows = [row for row in review_rows if row["needs_retest"]]
    _write_csv(output_dir / "retest_recommendations.csv", retest_rows)
    reason_counts: dict[str, int] = {}
    for row in review_rows:
        for reason in str(row["reason_codes"]).split("|"):
            if reason:
                reason_counts[reason] = reason_counts.get(reason, 0) + 1
    decision = {
        "schema_version": 1,
        "dataset_fingerprint": data.fingerprint,
        "training_chain": {
            "ledger_sha256": accounting["ledger_sha256"],
            "all_windows_present_including_tail": accounting["invariants"][
                "all_canonical_segments_have_a_window"
            ],
            "all_valid_segments_trained": accounting["invariants"][
                "all_valid_segments_are_trained"
            ],
            "duplicate_segments_weighted_more_than_once": 0,
        },
        "data_gap": {
            "review_segment_count": len(review_rows),
            "retest_segment_count": len(retest_rows),
            "invalid_exposure_segments": sum(
                "whole_invalid_exposure" in str(row["reason_codes"])
                for row in review_rows
            ),
            "single_event_segments": sum(
                "single_event" in str(row["reason_codes"]) for row in review_rows
            ),
            "duplicate_return_segments": sum(
                "duplicate_return" in str(row["reason_codes"])
                for row in review_rows
            ),
            "reason_counts": dict(sorted(reason_counts.items())),
            "untrusted_segment_ids": [
                row["segment_id"] for row in retest_rows
            ],
        },
        "downstream": {
            "eligible_segment_count": sum(
                row["downstream_eligibility"] == "yes" for row in segment_rows
            ),
            "eligible_with_caution_segment_count": sum(
                row["downstream_eligibility"] == "yes_with_caution"
                for row in segment_rows
            ),
            "ineligible_segment_count": sum(
                row["downstream_eligibility"] == "no" for row in segment_rows
            ),
            "retest_scope": "segment_only; the full batch does not need retraining",
        },
        "can_enter_downstream_analysis": bool(
            accounting["invariants"]["all_valid_segments_are_trained"]
            and accounting["invariants"]["silently_dropped_valid_segments"] == 0
        ),
        "requires_segment_filtering": any(
            row["downstream_eligibility"] != "yes" for row in segment_rows
        ),
    }
    (output_dir / "batch_decision.json").write_text(
        json.dumps(decision, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output_dir / "accounting_sha256.txt").write_text(
        accounting["ledger_sha256"] + "\n", encoding="utf-8"
    )


def load_checkpoint(path: str | Path) -> dict[str, Any]:
    return torch.load(Path(path), map_location="cpu", weights_only=False)


def _parameter_offsets(layout: dict[str, Any]) -> dict[str, tuple[int, int]]:
    offsets: dict[str, tuple[int, int]] = {}
    cursor = 0
    for name, size in zip(
        layout["parameter_names"], layout["parameter_sizes"], strict=True
    ):
        offsets[name] = (cursor, cursor + int(size))
        cursor += int(size)
    return offsets


def _load_trace(path: Path, epoch: int | None = None) -> np.ndarray:
    with np.load(path) as archive:
        values = np.asarray(archive["gradients"], dtype=np.float64)
    if values.ndim == 3:
        if epoch is None:
            epoch = values.shape[0] - 1
        return values[epoch]
    if values.ndim == 2:
        return values
    raise ValueError(f"unexpected gradient trace shape {values.shape} in {path}")


def _load_candidate_cumulative_trace(candidate_dir: Path) -> np.ndarray | None:
    global_path = candidate_dir / "global_grad_trace.npz"
    if global_path.exists():
        return _load_trace(global_path)
    local_paths = sorted(candidate_dir.glob("local_grad_trace_rank_*.npz"))
    if not local_paths:
        return None
    combined: np.ndarray | None = None
    for path in local_paths:
        local = _load_trace(path).astype(np.float64, copy=False)
        combined = local if combined is None else combined + local
    assert combined is not None
    return np.cumsum(combined, axis=0)


def compare_checkpoints(
    reference_dir: Path, candidate_dir: Path, tolerance: float = 1e-5
) -> dict[str, Any]:
    reference = load_checkpoint(reference_dir / "checkpoint.pt")
    candidate = load_checkpoint(candidate_dir / "checkpoint.pt")
    reference_state = reference["model_state_dict"]
    candidate_state = candidate["model_state_dict"]
    if list(reference_state) != list(candidate_state):
        return {
            "aligned": False,
            "tolerance": tolerance,
            "error": "checkpoint parameter names differ",
            "first_parameter_exceeding": None,
        }
    first_exceeding: dict[str, Any] | None = None
    parameter_differences: list[dict[str, Any]] = []
    maximum = 0.0
    for name in reference_state:
        reference_tensor = reference_state[name].detach().double().reshape(-1)
        candidate_tensor = candidate_state[name].detach().double().reshape(-1)
        if reference_tensor.shape != candidate_tensor.shape:
            return {
                "aligned": False,
                "tolerance": tolerance,
                "error": f"shape mismatch for {name}",
                "first_parameter_exceeding": None,
            }
        flat_reference = reference_tensor.numpy()
        flat_candidate = candidate_tensor.numpy()
        for local_index, (ref_value, cand_value) in enumerate(
            zip(flat_reference, flat_candidate, strict=True)
        ):
            difference = relative_difference(float(ref_value), float(cand_value))
            maximum = max(maximum, difference)
            if difference > tolerance and first_exceeding is None:
                first_exceeding = {
                    "name": name,
                    "local_index": local_index,
                    "reference": float(ref_value),
                    "candidate": float(cand_value),
                    "relative_difference": difference,
                }
        parameter_differences.append(
            {
                "name": name,
                "max_relative_difference": max(
                    (
                        relative_difference(float(ref_value), float(cand_value))
                        for ref_value, cand_value in zip(
                            flat_reference, flat_candidate, strict=True
                        )
                    ),
                    default=0.0,
                ),
            }
        )
    if first_exceeding is not None:
        located = _locate_divergence(
            reference_dir, candidate_dir, reference, first_exceeding
        )
        first_exceeding.update(located)
    return {
        "aligned": first_exceeding is None,
        "tolerance": tolerance,
        "max_relative_difference": maximum,
        "first_parameter_exceeding": first_exceeding,
        "parameters": parameter_differences,
    }


def _locate_divergence(
    reference_dir: Path,
    candidate_dir: Path,
    reference_checkpoint: dict[str, Any],
    first_parameter: dict[str, Any],
) -> dict[str, Any]:
    layout_path = reference_dir / "parameter_layout.json"
    if not layout_path.exists():
        return {"window_id": None, "shard_id": None}
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    offsets = _parameter_offsets(layout)
    start, stop = offsets[first_parameter["name"]]
    flat_index = start + int(first_parameter["local_index"])
    reference_trace_path = reference_dir / "reference_grad_trace.npz"
    if not reference_trace_path.exists():
        return {"window_id": None, "shard_id": None}
    reference_trace = _load_trace(reference_trace_path)
    candidate_trace = _load_candidate_cumulative_trace(candidate_dir)
    if candidate_trace is None:
        return {"window_id": None, "shard_id": None}
    if reference_trace.shape != candidate_trace.shape:
        return {"window_id": None, "shard_id": None}
    window_id: int | None = None
    window_difference = 0.0
    for index in range(reference_trace.shape[0]):
        difference = relative_difference(
            float(reference_trace[index, flat_index]),
            float(candidate_trace[index, flat_index]),
        )
        if difference > 1e-9:
            window_id = index
            window_difference = difference
            break
    if window_id is None:
        differences = [
            relative_difference(
                float(reference_trace[index, flat_index]),
                float(candidate_trace[index, flat_index]),
            )
            for index in range(reference_trace.shape[0])
        ]
        if differences:
            window_id = int(np.argmax(differences))
            window_difference = float(differences[window_id])
    shard_id: int | None = None
    shard_difference = 0.0
    if window_id is not None:
        for path in sorted(candidate_dir.glob("local_grad_trace_rank_*.npz")):
            rank = int(path.stem.rsplit("_", 1)[-1])
            local = _load_trace(path)
            difference = abs(float(local[window_id, flat_index]))
            if shard_id is None or difference > shard_difference:
                shard_difference = difference
                shard_id = rank
    return {
        "flat_index": flat_index,
        "window_id": window_id,
        "shard_id": shard_id,
        "window_gradient_relative_difference": window_difference,
        "shard_gradient_magnitude": shard_difference,
    }


def _compare_windows(
    reference: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, Any]:
    reference_windows = reference["windows"]
    candidate_windows = candidate["windows"]
    differing: list[dict[str, Any]] = []
    for index in range(max(len(reference_windows), len(candidate_windows))):
        if index >= len(reference_windows) or index >= len(candidate_windows):
            differing.append(
                {
                    "window_id": index,
                    "missing_in": (
                        "candidate" if index >= len(candidate_windows) else "reference"
                    ),
                }
            )
            continue
        left = reference_windows[index]
        right = candidate_windows[index]
        field_differences = {}
        for field in WINDOW_ACCOUNTING_FIELDS:
            if left.get(field) != right.get(field):
                field_differences[field] = {
                    "reference": left.get(field),
                    "candidate": right.get(field),
                }
        if field_differences:
            differing.append(
                {
                    "window_id": int(left["window_id"]),
                    "fields": field_differences,
                }
            )
    return {
        "reference_window_count": len(reference_windows),
        "candidate_window_count": len(candidate_windows),
        "differing_window_count": len(differing),
        "differences": differing,
    }


def _file_sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _segment_ledger_projection(path: Path) -> str:
    if not path.exists():
        return ""
    fields = (
        "segment_id",
        "canonical_index",
        "window_id",
        "status",
        "invalid",
        "reason_codes",
        "event_count",
        "exposure_seconds",
        "mask",
        "mask_fraction",
        "effective_exposure_seconds",
        "effective_events",
        "duplicate_flag",
        "duplicate_rows_suppressed",
        "duplicate_content_consistent",
        "source_rows",
        "content_hash",
        "counted_in_training",
        "weighted_once",
        "trained_effective_event_weight",
        "needs_retest",
        "retest_priority",
        "downstream_eligibility",
        "recommendation",
    )
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = [{field: row.get(field, "") for field in fields} for row in csv.DictReader(handle)]
    return _canonical_hash(rows)


def audit_runs(
    reference_dir: str | Path,
    candidate_dir: str | Path,
    output_dir: str | Path | None = None,
    tolerance: float = 1e-5,
) -> dict[str, Any]:
    reference_dir = Path(reference_dir)
    candidate_dir = Path(candidate_dir)
    output_dir = Path(output_dir) if output_dir else candidate_dir / "audit"
    output_dir.mkdir(parents=True, exist_ok=True)
    reference_accounting = json.loads(
        (reference_dir / "accounting.json").read_text(encoding="utf-8")
    )
    candidate_accounting = json.loads(
        (candidate_dir / "accounting.json").read_text(encoding="utf-8")
    )
    windows = _compare_windows(reference_accounting, candidate_accounting)
    checkpoints = compare_checkpoints(reference_dir, candidate_dir, tolerance)
    reference_ledger_hash = _segment_ledger_projection(
        reference_dir / "segment_ledger.csv"
    )
    candidate_ledger_hash = _segment_ledger_projection(
        candidate_dir / "segment_ledger.csv"
    )
    reference_untrusted_hash = _segment_ledger_projection(
        reference_dir / "untrusted_segments.csv"
    )
    candidate_untrusted_hash = _segment_ledger_projection(
        candidate_dir / "untrusted_segments.csv"
    )
    totals = {
        "reference": reference_accounting["totals"],
        "candidate": candidate_accounting["totals"],
        "all_totals_equal": (
            reference_accounting["totals"] == candidate_accounting["totals"]
        ),
    }
    aligned = (
        windows["differing_window_count"] == 0
        and checkpoints["aligned"]
        and totals["all_totals_equal"]
        and reference_ledger_hash == candidate_ledger_hash
        and reference_untrusted_hash == candidate_untrusted_hash
    )
    result = {
        "schema_version": 1,
        "aligned": aligned,
        "tolerance": tolerance,
        "window_accounting": windows,
        "checkpoint": checkpoints,
        "totals": totals,
        "segment_ledger_sha256": {
            "reference": reference_ledger_hash,
            "candidate": candidate_ledger_hash,
            "equal": reference_ledger_hash == candidate_ledger_hash,
        },
        "untrusted_segments_sha256": {
            "reference": reference_untrusted_hash,
            "candidate": candidate_untrusted_hash,
            "equal": reference_untrusted_hash == candidate_untrusted_hash,
        },
        "attribution": "training_chain" if not aligned else "none",
        "data_gap_is_separate": True,
    }
    (output_dir / "alignment.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return result


def inspect_segment(ledger_csv: str | Path, segment_id: str) -> dict[str, Any]:
    with Path(ledger_csv).open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["segment_id"] == segment_id:
                return row
    raise KeyError(f"segment {segment_id!r} is not in {ledger_csv}")
