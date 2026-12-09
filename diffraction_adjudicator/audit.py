"""Independent read-back audit of persisted run ledgers."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .config import BATCH_REL_TOL, SCORE_ABS_TOL
from .delivery import load_or_make_delivery_plan, resolve_delivery
from .io_utils import read_json, read_jsonl


def _rel(actual: float, expected: float) -> float:
    if expected == 0.0:
        return 0.0 if actual == 0.0 else math.inf
    return abs(actual - expected) / abs(expected)


def _check(
    checks: list[dict[str, Any]],
    check_id: str,
    passed: bool,
    detail: str,
    **metrics: Any,
) -> None:
    checks.append(
        {
            "check_id": check_id,
            "passed": bool(passed),
            "detail": detail,
            **metrics,
        }
    )


def audit_run(run_dir: str | Path, dataset: dict[str, Any]) -> dict[str, Any]:
    run_dir = Path(run_dir)
    summary = read_json(run_dir / "run_summary.json")
    sample_records = read_jsonl(run_dir / "sample_results.jsonl")
    window_records = read_jsonl(run_dir / "window_summary.jsonl")
    cache_events = read_jsonl(run_dir / "cache_events.jsonl")
    batch_records = read_json(run_dir / "batch_summary.json")
    delivery_records = read_jsonl(run_dir / "delivery_resolution.jsonl")
    checks: list[dict[str, Any]] = []

    config = summary["config"]
    plan = load_or_make_delivery_plan(
        dataset["root"],
        dataset["samples"],
        seed=int(config["delivery_seed"]),
    )
    resolved = resolve_delivery(dataset["samples"], plan)
    corpus = {
        str(sample["sample_id"]): sample for sample in dataset["samples"]
    }
    batch_ids = {str(batch["batch_id"]) for batch in dataset["batches"]}
    truth = dataset["batch_truth"]["batches"]

    # Delivery and one-time attribution.
    accepted_ids = {item["sample_id"] for item in resolved.accepted}
    processed_counts: dict[str, int] = {}
    wrong_batch = 0
    for record in sample_records:
        sample_id = str(record["sample_id"])
        processed_counts[sample_id] = processed_counts.get(sample_id, 0) + 1
        if sample_id in corpus and str(record["batch_id"]) != corpus[sample_id]["batch_id"]:
            wrong_batch += 1
    missing = sorted(set(corpus) - set(processed_counts))
    extra = sorted(set(processed_counts) - set(corpus))
    duplicate = [key for key, count in processed_counts.items() if count != 1]
    accepted_status_count = sum(
        1 for record in delivery_records if record["status"] == "accepted"
    )
    duplicate_ignored = sum(
        1 for record in delivery_records if record["status"] == "duplicate_ignored"
    )
    _check(
        checks,
        "one_time_attribution",
        not missing and not extra and not duplicate and wrong_batch == 0
        and accepted_status_count == len(accepted_ids)
        and duplicate_ignored == resolved.duplicate_count,
        "每条样本恰好处理一次并归属原观测批",
        processed_sample_count=len(processed_counts),
        corpus_sample_count=len(corpus),
        duplicate_processed_count=len(duplicate),
        missing_sample_count=len(missing),
        extra_sample_count=len(extra),
        wrong_batch_count=wrong_batch,
        delivery_duplicate_ignored_count=duplicate_ignored,
    )

    # Reconstruct the expected microbatch/window assignment from the input
    # delivery snapshot and split configuration.
    accepted_order_by_batch: dict[str, list[dict[str, Any]]] = {
        str(batch["batch_id"]): [] for batch in dataset["batches"]
    }
    for item in resolved.accepted:
        accepted_order_by_batch[str(item["batch_id"])].append(item)
    expected_assignment: dict[str, dict[str, Any]] = {}
    global_microbatch = 0
    global_window = 0
    microbatch_size = int(config["microbatch_size"])
    window_microbatches = int(config["window_microbatches"])
    for batch in dataset["batches"]:
        batch_id = str(batch["batch_id"])
        ordered = accepted_order_by_batch[batch_id]
        microbatches = [
            ordered[index:index + microbatch_size]
            for index in range(0, len(ordered), microbatch_size)
        ]
        windows = [
            microbatches[index:index + window_microbatches]
            for index in range(0, len(microbatches), window_microbatches)
        ]
        for window in windows:
            window_id = f"W{global_window:06d}"
            window_index = global_window
            global_window += 1
            for window_microbatch_index, microbatch in enumerate(window):
                if not microbatch:
                    continue
                microbatch_id = f"M{global_microbatch:06d}"
                microbatch_index = global_microbatch
                global_microbatch += 1
                for item in microbatch:
                    expected_assignment[str(item["sample_id"])] = {
                        "batch_id": batch_id,
                        "microbatch_id": microbatch_id,
                        "window_id": window_id,
                        "window_index": window_index,
                        "microbatch_index": microbatch_index,
                        "window_microbatch_index": window_microbatch_index,
                        "accepted_delivery_index": int(
                            item["accepted_delivery_index"]
                        ),
                    }
    assignment_mismatch = 0
    for record in sample_records:
        expected = expected_assignment.get(str(record["sample_id"]))
        if expected is None:
            assignment_mismatch += 1
            continue
        for field, value in expected.items():
            if field in record and record[field] != value:
                assignment_mismatch += 1
    _check(
        checks,
        "microbatch_window_assignment",
        assignment_mismatch == 0,
        "逐样本微批次与累积窗口归属可按投递快照独立复算",
        assignment_mismatch_count=assignment_mismatch,
        expected_assignment_count=len(expected_assignment),
    )

    # Candidate-level score equivalence and first out-of-band location.
    first_violation = None
    max_deviation = 0.0
    nan_or_inf = 0
    candidate_count = 0
    for record in sample_records:
        for candidate in record["candidate_reflections"]:
            amp = float(candidate["amp_intensity"])
            ref = float(candidate["reference_intensity"])
            if not math.isfinite(amp) or not math.isfinite(ref):
                nan_or_inf += 1
            deviation = abs(amp - ref)
            candidate_count += 1
            max_deviation = max(max_deviation, deviation)
            if deviation > SCORE_ABS_TOL and first_violation is None:
                first_violation = {
                    "sample_id": record["sample_id"],
                    "batch_id": record["batch_id"],
                    "microbatch_id": record["microbatch_id"],
                    "window_id": record["window_id"],
                    "reflection_id": candidate["reflection_id"],
                    "reference_intensity": ref,
                    "amp_intensity": amp,
                    "abs_deviation": deviation,
                }
    _check(
        checks,
        "amp_reference_equivalence",
        max_deviation <= SCORE_ABS_TOL
        and first_violation is None
        and nan_or_inf == 0,
        "逐候选反射强度与全精度顺序参考等价",
        candidate_count=candidate_count,
        max_abs_deviation=max_deviation,
        tolerance=SCORE_ABS_TOL,
        first_violation=first_violation,
        nan_or_inf_count=nan_or_inf,
    )

    # Cache validity is reconstructed from the persisted window membership.
    window_samples = {
        str(record["window_id"]): set(str(item) for item in record["sample_ids"])
        for record in window_records
    }
    window_microbatches = {
        str(record["window_id"]): set(
            str(item) for item in record["microbatch_ids"]
        )
        for record in window_records
    }
    cross_window_misuse = 0
    membership_mismatch = 0
    lifecycle_mismatch = 0
    store_indexes: dict[tuple[str, str], int] = {}
    reuse_indexes: dict[tuple[str, str], int] = {}
    drop_indexes: dict[tuple[str, str], int] = {}
    per_window_kind: dict[str, dict[str, int]] = {
        window_id: {"store": 0, "reuse": 0, "drop": 0}
        for window_id in window_samples
    }
    for event in cache_events:
        kind = str(event["kind"])
        window_id = str(event.get("window_id", ""))
        sample_id = str(event.get("sample_id", ""))
        if window_id not in window_samples or sample_id not in window_samples[window_id]:
            membership_mismatch += 1
        if kind in per_window_kind.get(window_id, {}):
            per_window_kind[window_id][kind] += 1
        if kind == "cross_window_miss":
            cross_window_misuse += 1
        if kind == "store":
            store_indexes[(window_id, sample_id)] = int(event["event_index"])
        if kind == "reuse":
            reuse_indexes[(window_id, sample_id)] = int(event["event_index"])
            if str(event.get("owner_window")) != window_id:
                cross_window_misuse += 1
            if str(event.get("embedding_sample_id")) != sample_id:
                cross_window_misuse += 1
            source_microbatch = str(event.get("source_microbatch_id", ""))
            if source_microbatch not in window_microbatches.get(window_id, set()):
                cross_window_misuse += 1
        if kind == "drop":
            drop_indexes[(window_id, sample_id)] = int(event["event_index"])
            if str(event.get("owner_window")) != window_id:
                cross_window_misuse += 1
            if not bool(event.get("was_reused")):
                lifecycle_mismatch += 1
    for window_id, sample_ids in window_samples.items():
        expected = len(sample_ids)
        actual = per_window_kind.get(window_id, {})
        if (
            actual.get("store", 0) != expected
            or actual.get("reuse", 0) != expected
            or actual.get("drop", 0) != expected
        ):
            lifecycle_mismatch += 1
        for sample_id in sample_ids:
            key = (window_id, sample_id)
            if not (
                key in store_indexes
                and key in reuse_indexes
                and key in drop_indexes
                and store_indexes[key] < reuse_indexes[key] < drop_indexes[key]
            ):
                lifecycle_mismatch += 1
    _check(
        checks,
        "cache_window_lifecycle",
        cross_window_misuse == 0
        and membership_mismatch == 0
        and lifecycle_mismatch == 0,
        "缓存张量只在本窗口样本上复用且在窗口边界全部丢弃",
        cache_event_count=len(cache_events),
        cross_window_misuse_count=cross_window_misuse,
        window_membership_mismatch_count=membership_mismatch,
        lifecycle_mismatch_count=lifecycle_mismatch,
    )

    # Batch aggregates, counts, empty-batch treatment.
    batch_by_id = {str(record["batch_id"]): record for record in batch_records}
    batch_missing = sorted(batch_ids - set(batch_by_id))
    batch_extra = sorted(set(batch_by_id) - batch_ids)
    batch_count_mismatch = 0
    nonempty_missing_result = 0
    max_relative_error = 0.0
    for batch_id, expected in truth.items():
        record = batch_by_id.get(batch_id)
        if record is None:
            continue
        if uint(record["processed_sample_count"]) != uint(expected["sample_count"]):
            batch_count_mismatch += 1
        if uint(record["valid_intensity_position_count"]) != uint(
            expected["valid_intensity_position_count"]
        ):
            batch_count_mismatch += 1
        if uint(record["candidate_position_count"]) != uint(
            expected["candidate_position_count"]
        ):
            batch_count_mismatch += 1
        if uint(expected["sample_count"]) > 0 and uint(record["processed_sample_count"]) == 0:
            nonempty_missing_result += 1
        actual_totals = record["candidate_reflection_totals"]
        for reflection_id, expected_value in expected[
            "candidate_reflection_totals"
        ].items():
            error = _rel(
                float(actual_totals.get(reflection_id, 0.0)),
                float(expected_value),
            )
            max_relative_error = max(max_relative_error, error)
        batch_relative_error = _rel(
            float(record["total_candidate_intensity"]),
            float(expected["total_candidate_intensity"]),
        )
        max_relative_error = max(max_relative_error, batch_relative_error)
        if uint(expected["sample_count"]) == 0:
            if record.get("status") != "empty_batch":
                batch_count_mismatch += 1
        elif record.get("status") != "ok":
            batch_count_mismatch += 1
    batch_pass = (
        not batch_missing
        and not batch_extra
        and batch_count_mismatch == 0
        and nonempty_missing_result == 0
        and max_relative_error <= BATCH_REL_TOL
    )
    _check(
        checks,
        "batch_aggregation",
        batch_pass,
        "观测批样本计数、有效强度位置计数与候选反射汇总均与真值一致",
        batch_count=len(batch_records),
        missing_batch_count=len(batch_missing),
        extra_batch_count=len(batch_extra),
        count_or_status_mismatch_count=batch_count_mismatch,
        nonempty_batch_without_result=batch_nonempty_count(nonempty_missing_result),
        max_relative_error=max_relative_error,
        tolerance=BATCH_REL_TOL,
    )
    overall_pass = all(check["passed"] for check in checks)
    return {
        "run_dir": str(run_dir),
        "run_id": summary.get("run_id"),
        "dataset": dataset["name"],
        "overall_pass": bool(overall_pass),
        "checks": checks,
        "max_abs_deviation": max_deviation,
        "max_batch_relative_error": max_relative_error,
        "cross_window_misuse_count": cross_window_misuse,
        "processing_sample_count": len(processed_counts),
    }


def uint(value: Any) -> int:
    return int(value)


def batch_nonempty_count(count: int) -> int:
    return int(count)


def audit_all_runs(reports_dir: str | Path, datasets: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    reports_dir = Path(reports_dir)
    results = []
    for summary_path in sorted((reports_dir / "runs").rglob("run_summary.json")):
        run_dir = summary_path.parent
        summary = read_json(summary_path)
        dataset_name = str(summary["dataset"])
        dataset = datasets.get(dataset_name)
        if dataset is None:
            results.append(
                {
                    "run_dir": str(run_dir),
                    "run_id": summary.get("run_id"),
                    "dataset": dataset_name,
                    "overall_pass": False,
                    "checks": [
                        {
                            "check_id": "dataset_available",
                            "passed": False,
                            "detail": f"未找到数据集 {dataset_name}",
                        }
                    ],
                }
            )
            continue
        results.append(audit_run(run_dir, dataset))
    return results
