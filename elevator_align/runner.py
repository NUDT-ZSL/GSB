from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import defaultdict
from typing import Any

import numpy as np

from .checkpoints import resume_from_checkpoints, run_checkpoint_phase
from .config import DatasetSpec, SequenceProfile, get_profile
from .data import ElevatorDataset, generate_dataset, write_dataset_artifacts
from .model import quantile_thresholds
from .parallel import run_data_parallel, run_single_process_reference
from .stats import (
    _threshold_key,
    attribution_errors,
    build_batch_records,
    build_score_records,
    compare_batch_records,
    compare_score_vectors,
    compare_threshold_lists,
    device_score_summary,
    device_threshold_lists,
    records_by_sample_id,
)


def _write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _write_jsonl(path: str, rows: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _condense_run_report(run_report: dict[str, Any], run_dir: str) -> dict[str, Any]:
    threshold_summary = {
        "threshold_count": run_report["threshold_sensitivity"]["threshold_count"],
        "max_list_difference_device_count": run_report["threshold_sensitivity"][
            "max_list_difference_device_count"
        ],
        "entries": [
            {
                "threshold": entry["threshold"],
                "reference_high_risk_device_count": entry[
                    "reference_high_risk_device_count"
                ],
                "candidate_high_risk_device_count": entry[
                    "candidate_high_risk_device_count"
                ],
                "list_difference_device_count": entry[
                    "list_difference_device_count"
                ],
            }
            for entry in run_report["threshold_sensitivity"]["entries"]
        ],
    }
    return {
        "kind": run_report["kind"],
        "batch_size": run_report.get("batch_size"),
        "world_size": run_report.get("world_size"),
        "shard_order": run_report.get("shard_order"),
        "default_threshold": run_report.get("default_threshold"),
        "candidate_thresholds": run_report.get("candidate_thresholds"),
        "elapsed_seconds": run_report.get("elapsed_seconds"),
        "reference_elapsed_seconds": run_report.get("reference_elapsed_seconds"),
        "timing_repeats": run_report.get("timing_repeats"),
        "parallel_timing": run_report.get("parallel_timing"),
        "reference_timing": run_report.get("reference_timing"),
        "speed_ratio": run_report.get("speed_ratio"),
        "speed_limit": run_report.get("speed_limit"),
        "peak_process_rss_bytes": run_report.get("peak_process_rss_bytes"),
        "reference_peak_process_rss_bytes": run_report.get(
            "reference_peak_process_rss_bytes"
        ),
        "memory_measurement": run_report.get("memory_measurement"),
        "memory_ratio": run_report.get("memory_ratio"),
        "memory_limit": run_report.get("memory_limit"),
        "worker_peak_rss_bytes": run_report.get("worker_peak_rss_bytes"),
        "coordinator_peak_rss_bytes": run_report.get("coordinator_peak_rss_bytes"),
        "status": run_report.get("status"),
        "alignment_status": run_report.get("alignment_status"),
        "performance_status": run_report.get("performance_status"),
        "score_alignment": run_report["score_alignment"],
        "batch_alignment": run_report["batch_alignment"],
        "device_attribution": run_report["device_attribution"],
        "threshold_sensitivity": threshold_summary,
        "artifact_hashes": run_report.get("artifact_hashes"),
        "artifact_directory": run_dir,
    }


def _unique_thresholds(values: list[float]) -> list[float]:
    unique: list[float] = []
    for value in values:
        if not unique or abs(value - unique[-1]) > 1e-15:
            unique.append(float(value))
    return unique


def _select_median_timing(results: list[Any], label: str) -> tuple[Any, dict[str, Any]]:
    if not results:
        raise ValueError("at least one timing result is required")
    ordered = sorted(range(len(results)), key=lambda index: results[index].elapsed_seconds)
    selected = ordered[len(ordered) // 2] if len(ordered) % 2 else ordered[len(ordered) // 2 - 1]
    metadata = {
        "repeats": len(results),
        "selection_policy": "median_wall_time",
        "elapsed_seconds_samples": [float(item.elapsed_seconds) for item in results],
        "selected_repeat_index": int(selected),
        "selected_label": label,
    }
    if len(results) > 1:
        first = np.asarray(results[0].scores, dtype=np.float64)
        for index, item in enumerate(results[1:], start=1):
            if not np.array_equal(first, np.asarray(item.scores, dtype=np.float64)):
                raise RuntimeError(
                    f"{label} timing repeat {index} produced non-identical scores"
                )
    return results[selected], metadata


def _deep_equal(left: Any, right: Any) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return set(left) == set(right) and all(
            _deep_equal(left[key], right[key]) for key in left
        )
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(
            _deep_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, (int, float, np.integer, np.floating)) and isinstance(
        right, (int, float, np.integer, np.floating)
    ):
        return float(left) == float(right)
    return left == right


def _device_batch_index(batch_records: list[dict[str, Any]]) -> dict[str, list[int]]:
    result: dict[str, list[int]] = defaultdict(list)
    for record in batch_records:
        batch_index = int(record["stats"]["batch_index"])
        for device_id in sorted(set(record["device_ids"])):
            result[str(device_id)].append(batch_index)
    return {device_id: sorted(indices) for device_id, indices in sorted(result.items())}


def _write_run_artifacts(
    directory: str,
    dataset: ElevatorDataset,
    scores: np.ndarray,
    batch_records: list[dict[str, Any]],
    audit_records: list[dict[str, Any]],
    threshold_lists: dict[str, list[dict[str, Any]]],
    threshold_comparison: dict[str, Any],
    score_comparison: dict[str, Any],
    batch_comparison: dict[str, Any],
    attribution: dict[str, Any],
    run_report: dict[str, Any],
) -> None:
    os.makedirs(directory, exist_ok=True)
    score_records = build_score_records(
        dataset, scores, int(run_report.get("batch_size", 128))
    )
    _write_jsonl(os.path.join(directory, "device_scores.jsonl"), score_records)
    _write_jsonl(
        os.path.join(directory, "device_risk_scores.jsonl"),
        device_score_summary(dataset, scores),
    )
    _write_jsonl(os.path.join(directory, "batch_audit.jsonl"), audit_records)
    _write_json(
        os.path.join(directory, "threshold_lists.json"),
        threshold_lists,
    )
    _write_json(
        os.path.join(directory, "threshold_sensitivity.json"),
        threshold_comparison,
    )
    _write_json(
        os.path.join(directory, "device_batch_index.json"),
        _device_batch_index(batch_records),
    )
    run_report["artifact_hashes"] = {
        "device_scores_sha256": _sha256_file(
            os.path.join(directory, "device_scores.jsonl")
        ),
        "device_risk_scores_sha256": _sha256_file(
            os.path.join(directory, "device_risk_scores.jsonl")
        ),
        "batch_audit_sha256": _sha256_file(
            os.path.join(directory, "batch_audit.jsonl")
        ),
        "threshold_lists_sha256": _sha256_file(
            os.path.join(directory, "threshold_lists.json")
        ),
    }
    _write_json(
        os.path.join(directory, "run.json"),
        {
            **run_report,
            "score_alignment": score_comparison,
            "batch_alignment": batch_comparison,
            "device_attribution": attribution,
            "threshold_sensitivity": threshold_comparison,
        },
    )


def _run_reference_artifacts(
    directory: str,
    dataset: ElevatorDataset,
    scores: np.ndarray,
    batch_records: list[dict[str, Any]],
    batch_size: int,
    threshold: float,
    candidate_thresholds: list[float],
    elapsed_seconds: float,
    rss_bytes: int,
) -> None:
    audit_records, batch_summary = compare_batch_records(
        batch_records,
        batch_records,
        dataset,
        scores,
        scores,
    )
    score_records = build_score_records(dataset, scores, batch_size)
    attribution = attribution_errors(dataset, score_records)
    threshold_lists = device_threshold_lists(dataset, scores, candidate_thresholds)
    threshold_comparison = compare_threshold_lists(
        threshold_lists, threshold_lists, candidate_thresholds
    )
    run_report = {
        "kind": "single_process_full_reference",
        "sample_count": dataset.sample_count,
        "batch_size": batch_size,
        "default_threshold": threshold,
        "candidate_thresholds": candidate_thresholds,
        "elapsed_seconds": elapsed_seconds,
        "process_peak_rss_bytes": rss_bytes,
        "memory_measurement": "max_single_process_ru_maxrss",
        "score_alignment": {
            "sample_count": dataset.sample_count,
            "matching_sample_count": dataset.sample_count,
            "matching_sample_ratio": 1.0,
            "deviation_sample_count": 0,
        },
        "batch_alignment": batch_summary,
        "device_attribution": attribution,
    }
    exact_score_comparison = run_report["score_alignment"]
    _write_run_artifacts(
        directory,
        dataset,
        scores,
        batch_records,
        audit_records,
        threshold_lists,
        threshold_comparison,
        exact_score_comparison,
        batch_summary,
        attribution,
        run_report,
    )


def _alignment_status(
    score_comparison: dict[str, Any],
    batch_comparison: dict[str, Any],
    attribution: dict[str, Any],
    threshold_comparison: dict[str, Any],
) -> bool:
    return bool(
        score_comparison["matching_sample_ratio"] >= 0.995
        and batch_comparison["out_of_tolerance_batch_count"] == 0
        and attribution["misassigned_sample_count"] == 0
        and attribution["duplicate_sample_count"] == 0
        and attribution["missing_sample_count"] == 0
        and threshold_comparison["max_list_difference_device_count"] <= 2
    )


def _order_reproducibility(
    dataset: ElevatorDataset,
    runs: dict[tuple[int, str], dict[str, Any]],
    world_sizes: list[int],
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    all_exact = True
    for world_size in world_sizes:
        asc = runs[(world_size, "asc")]
        desc = runs[(world_size, "desc")]
        asc_map = records_by_sample_id(asc["score_records"])
        desc_map = records_by_sample_id(desc["score_records"])
        common_sample_ids = set(asc_map) & set(desc_map)
        differing_sample_ids = {
            sample_id
            for sample_id in common_sample_ids
            if float(asc_map[sample_id]["risk_score"])
            != float(desc_map[sample_id]["risk_score"])
        }
        score_difference_count = len(differing_sample_ids) + (
            len(set(asc_map) ^ set(desc_map))
        )
        asc_batch = {
            int(record["stats"]["batch_index"]): record
            for record in asc["batch_records"]
        }
        desc_batch = {
            int(record["stats"]["batch_index"]): record
            for record in desc["batch_records"]
        }
        batch_exact = set(asc_batch) == set(desc_batch) and all(
            _deep_equal(asc_batch[index], desc_batch[index]) for index in asc_batch
        )
        batch_statistics_exact = batch_exact and all(
            _deep_equal(
                asc_batch[index]["stats"], desc_batch[index]["stats"]
            )
            for index in asc_batch
        )
        identity_exact = all(
            (
                asc_map[sample_id]["device_id"],
                asc_map[sample_id]["site_id"],
                asc_map[sample_id]["alert_level"],
            )
            == (
                desc_map[sample_id]["device_id"],
                desc_map[sample_id]["site_id"],
                desc_map[sample_id]["alert_level"],
            )
            for sample_id in common_sample_ids
        )
        entry = {
            "world_size": world_size,
            "score_difference_sample_count": score_difference_count,
            "batch_statistics_fieldwise_identical": batch_statistics_exact,
            "batch_audit_fieldwise_identical": batch_exact,
            "sample_identity_and_attribution_identical": identity_exact,
            "exact": (
                score_difference_count == 0
                and batch_exact
                and batch_statistics_exact
                and identity_exact
                and common_sample_ids == set(asc_map) == set(desc_map)
            ),
        }
        all_exact = all_exact and entry["exact"]
        entries.append(entry)
    return {"all_exact": all_exact, "entries": entries}


def _threshold_non_growth(
    runs: dict[tuple[int, str], dict[str, Any]],
    world_sizes: list[int],
    orders: list[str],
    thresholds: list[float],
) -> dict[str, Any]:
    result: dict[str, Any] = {"all_non_growing": True, "orders": {}}
    for order in orders:
        order_entries: dict[str, Any] = {}
        for threshold in thresholds:
            key = _threshold_key(threshold)
            series = [
                runs[(world_size, order)]["threshold_comparison_entries"][key]
                for world_size in world_sizes
            ]
            differences = [
                int(entry["list_difference_device_count"]) for entry in series
            ]
            non_growing = all(
                differences[index] <= differences[index - 1]
                for index in range(1, len(differences))
            )
            order_entries[key] = {
                "world_sizes": list(world_sizes),
                "difference_device_counts": differences,
                "non_growing": non_growing,
            }
            result["all_non_growing"] = result["all_non_growing"] and non_growing
        result["orders"][order] = order_entries
    return result


def _interruption_evidence(
    dataset: ElevatorDataset,
    reference_scores: np.ndarray,
    reference_batch_records: list[dict[str, Any]],
    reference_threshold_lists: dict[str, list[dict[str, Any]]],
    directory: str,
    batch_size: int,
    world_size: int,
    candidate_thresholds: list[float],
    threshold: float,
) -> dict[str, Any]:
    checkpoint_dir = os.path.join(directory, "checkpoints")
    if os.path.isdir(checkpoint_dir):
        shutil.rmtree(checkpoint_dir)
    os.makedirs(checkpoint_dir, exist_ok=True)

    interrupted = run_checkpoint_phase(
        dataset,
        checkpoint_dir,
        batch_size,
        world_size,
        "asc",
        kill_rank=1 % world_size,
        kill_after_commits=2,
    )
    resumed = resume_from_checkpoints(
        dataset,
        checkpoint_dir,
        batch_size,
        world_size,
        "desc",
    )
    candidate_batch_records = build_batch_records(
        dataset, resumed.scores, threshold, batch_size
    )
    score_comparison = compare_score_vectors(dataset, reference_scores, resumed.scores)
    audit_records, batch_comparison = compare_batch_records(
        reference_batch_records,
        candidate_batch_records,
        dataset,
        reference_scores,
        resumed.scores,
    )
    score_records = build_score_records(dataset, resumed.scores, batch_size)
    attribution = attribution_errors(dataset, score_records)
    threshold_lists = device_threshold_lists(dataset, resumed.scores, candidate_thresholds)
    threshold_comparison = compare_threshold_lists(
        reference_threshold_lists, threshold_lists, candidate_thresholds
    )
    status = _alignment_status(
        score_comparison, batch_comparison, attribution, threshold_comparison
    )

    resume_dir = os.path.join(directory, "resume_demo")
    _write_json(os.path.join(resume_dir, "interrupted_phase.json"), interrupted)
    _write_json(os.path.join(resume_dir, "resume_report.json"), resumed.resume_report)
    _write_run_artifacts(
        resume_dir,
        dataset,
        resumed.scores,
        candidate_batch_records,
        audit_records,
        threshold_lists,
        threshold_comparison,
        score_comparison,
        batch_comparison,
        attribution,
        {
            "kind": "interrupted_and_resumed",
            "batch_size": batch_size,
            "world_size": world_size,
            "interrupted_phase": interrupted,
            "resume_report": resumed.resume_report,
            "alignment_status": status,
        },
    )
    return {
        "status": "pass" if status else "fail",
        "interrupted_worker_observed": interrupted["any_worker_terminated"],
        "completed_batches_preserved": interrupted["batch_count_committed_after"],
        "completed_batches_after_resume": len(resumed.completed_batch_ids),
        "completed_batches_accounted_once": resumed.resume_report[
            "completed_batches_accounted_once"
        ],
        "duplicate_batch_count": resumed.resume_report["duplicate_batch_count"],
        "score_alignment": score_comparison,
        "batch_alignment": batch_comparison,
        "device_attribution": attribution,
        "threshold_sensitivity": {
            "max_list_difference_device_count": threshold_comparison[
                "max_list_difference_device_count"
            ]
        },
        "resume_report": resumed.resume_report,
    }


def run_profile_verification(
    profile: SequenceProfile,
    spec: DatasetSpec,
    output_dir: str,
    world_sizes: list[int],
    orders: list[str],
    batch_size: int,
    threshold_quantiles: list[float],
    interrupt_world_size: int = 4,
    timing_repeats: int = 3,
) -> dict[str, Any]:
    world_sizes = sorted(int(value) for value in world_sizes)
    orders = sorted(set(orders))
    if len(world_sizes) < 3:
        raise ValueError("at least three process counts are required")
    if len(set(world_sizes)) != len(world_sizes):
        raise ValueError("process counts must be unique")
    if "asc" not in orders or "desc" not in orders:
        raise ValueError("both 'asc' and 'desc' in-shard orders are required")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if timing_repeats <= 0:
        raise ValueError("timing_repeats must be positive")

    os.makedirs(output_dir, exist_ok=True)
    dataset = generate_dataset(profile, spec)
    dataset_summary = write_dataset_artifacts(dataset, output_dir)

    reference_results = [
        run_single_process_reference(dataset) for _ in range(timing_repeats)
    ]
    reference, reference_timing = _select_median_timing(
        reference_results, "single_process_reference"
    )
    candidate_thresholds = _unique_thresholds(
        quantile_thresholds(reference.scores, threshold_quantiles)
    )
    threshold = float(
        quantile_thresholds(reference.scores, [max(0.01, min(0.99, 0.90))])[0]
    )
    reference_batch_records = build_batch_records(
        dataset, reference.scores, threshold, batch_size
    )
    reference_threshold_lists = device_threshold_lists(
        dataset, reference.scores, candidate_thresholds
    )
    _run_reference_artifacts(
        os.path.join(output_dir, "reference"),
        dataset,
        reference.scores,
        reference_batch_records,
        batch_size,
        threshold,
        candidate_thresholds,
        reference.elapsed_seconds,
        reference.process_peak_rss_bytes,
    )
    reference_score_records = build_score_records(dataset, reference.scores, batch_size)
    reference_attribution = attribution_errors(dataset, reference_score_records)

    runs: dict[tuple[int, str], dict[str, Any]] = {}
    run_reports: list[dict[str, Any]] = []
    for world_size in world_sizes:
        for order in orders:
            result_results = [
                run_data_parallel(dataset, world_size, order)
                for _ in range(timing_repeats)
            ]
            result, parallel_timing = _select_median_timing(
                result_results, f"world_{world_size}_{order}"
            )
            score_records = build_score_records(dataset, result.scores, batch_size)
            attribution = attribution_errors(dataset, score_records)
            score_comparison = compare_score_vectors(
                dataset, reference.scores, result.scores
            )
            candidate_batch_records = build_batch_records(
                dataset, result.scores, threshold, batch_size
            )
            audit_records, batch_comparison = compare_batch_records(
                reference_batch_records,
                candidate_batch_records,
                dataset,
                reference.scores,
                result.scores,
            )
            threshold_lists = device_threshold_lists(
                dataset, result.scores, candidate_thresholds
            )
            threshold_comparison = compare_threshold_lists(
                reference_threshold_lists, threshold_lists, candidate_thresholds
            )
            threshold_entries = {
                _threshold_key(entry["threshold"]): entry
                for entry in threshold_comparison["entries"]
            }
            alignment_status = _alignment_status(
                score_comparison, batch_comparison, attribution, threshold_comparison
            )
            speed_ratio = result.elapsed_seconds / reference.elapsed_seconds
            memory_ratio = (
                result.peak_process_rss_bytes / reference.process_peak_rss_bytes
            )
            performance_status = speed_ratio <= 0.75 and memory_ratio <= 2.5
            status = alignment_status and performance_status
            run_dir = os.path.join(output_dir, "runs", f"world-{world_size}__{order}")
            run_report = {
                "kind": "multiprocess_data_parallel",
                "batch_size": batch_size,
                "world_size": world_size,
                "shard_order": order,
                "default_threshold": threshold,
                "candidate_thresholds": candidate_thresholds,
                "elapsed_seconds": result.elapsed_seconds,
                "reference_elapsed_seconds": reference.elapsed_seconds,
                "timing_repeats": timing_repeats,
                "parallel_timing": parallel_timing,
                "reference_timing": reference_timing,
                "speed_ratio": speed_ratio,
                "speed_limit": 0.75,
                "peak_process_rss_bytes": result.peak_process_rss_bytes,
                "reference_peak_process_rss_bytes": reference.process_peak_rss_bytes,
                "memory_measurement": "max_single_process_ru_maxrss",
                "memory_ratio": memory_ratio,
                "memory_limit": 2.5,
                "worker_peak_rss_bytes": result.worker_peak_rss_bytes,
                "coordinator_peak_rss_bytes": result.coordinator_peak_rss_bytes,
                "status": "pass" if status else "fail",
                "alignment_status": "pass" if alignment_status else "fail",
                "performance_status": "pass" if performance_status else "fail",
            }
            run_report.update(
                {
                    "score_alignment": score_comparison,
                    "batch_alignment": batch_comparison,
                    "device_attribution": attribution,
                    "threshold_sensitivity": threshold_comparison,
                }
            )
            _write_run_artifacts(
                run_dir,
                dataset,
                result.scores,
                candidate_batch_records,
                audit_records,
                threshold_lists,
                threshold_comparison,
                score_comparison,
                batch_comparison,
                attribution,
                run_report,
            )
            runs[(world_size, order)] = {
                "scores": result.scores,
                "batch_records": candidate_batch_records,
                "score_records": score_records,
                "threshold_comparison_entries": threshold_entries,
                "report": run_report,
                "alignment_status": alignment_status,
                "performance_status": performance_status,
            }
            run_reports.append(_condense_run_report(run_report, run_dir))

    reproducibility = _order_reproducibility(dataset, runs, world_sizes)
    threshold_non_growth = _threshold_non_growth(
        runs, world_sizes, ["asc", "desc"], candidate_thresholds
    )
    interruption = _interruption_evidence(
        dataset,
        reference.scores,
        reference_batch_records,
        reference_threshold_lists,
        output_dir,
        batch_size,
        interrupt_world_size,
        candidate_thresholds,
        threshold,
    )

    all_alignment = all(run["alignment_status"] for run in runs.values())
    all_performance = all(run["performance_status"] for run in runs.values())
    passed = bool(
        all_alignment
        and all_performance
        and reproducibility["all_exact"]
        and threshold_non_growth["all_non_growing"]
        and interruption["status"] == "pass"
        and reference_attribution["misassigned_sample_count"] == 0
    )
    profile_summary = {
        "profile": profile.as_dict(),
        "dataset": dataset_summary,
        "reference": {
            "elapsed_seconds": reference.elapsed_seconds,
            "process_peak_rss_bytes": reference.process_peak_rss_bytes,
            "timing": reference_timing,
            "batch_count": len(reference_batch_records),
            "default_threshold": threshold,
            "candidate_thresholds": candidate_thresholds,
            "device_attribution": reference_attribution,
        },
        "runs": run_reports,
        "acceptance": {
            "all_combinations_aligned": all_alignment,
            "all_combinations_within_performance_limits": all_performance,
            "opposite_shard_order_exact": reproducibility,
            "threshold_list_difference_non_growing": threshold_non_growth,
            "interruption_recovery": interruption,
        },
        "passed": passed,
        "status": "pass" if passed else "fail",
        "output_dir": output_dir,
    }
    _write_json(os.path.join(output_dir, "profile_summary.json"), profile_summary)
    return profile_summary


def run_full_verification(
    output_dir: str,
    *,
    profile_names: list[str] | None = None,
    spec: DatasetSpec | None = None,
    world_sizes: list[int] | None = None,
    orders: list[str] | None = None,
    batch_size: int = 128,
    threshold_quantiles: list[float] | None = None,
    interrupt_world_size: int = 4,
    timing_repeats: int = 3,
) -> dict[str, Any]:
    profile_names = profile_names or ["baseline", "stress"]
    spec = spec or DatasetSpec()
    world_sizes = sorted(world_sizes or [2, 4, 8])
    orders = sorted(orders or ["asc", "desc"])
    threshold_quantiles = threshold_quantiles or [
        0.50,
        0.60,
        0.70,
        0.80,
        0.85,
        0.90,
        0.95,
    ]
    profiles = [get_profile(name) for name in profile_names]
    os.makedirs(output_dir, exist_ok=True)

    profile_summaries = {}
    for profile in profiles:
        profile_summaries[profile.name] = run_profile_verification(
            profile,
            spec,
            os.path.join(output_dir, "profiles", profile.name),
            world_sizes,
            orders,
            batch_size,
            threshold_quantiles,
            interrupt_world_size,
            timing_repeats,
        )

    passed = all(item["passed"] for item in profile_summaries.values())
    summary = {
        "schema_version": "1.0",
        "kind": "elevator_risk_alignment_verification",
        "passed": passed,
        "status": "pass" if passed else "fail",
        "dataset_spec": spec.as_dict(),
        "world_sizes": world_sizes,
        "shard_orders": orders,
        "batch_size": batch_size,
        "threshold_quantiles": threshold_quantiles,
        "timing_repeats": timing_repeats,
        "profiles": {
            name: {
                "status": item["status"],
                "passed": item["passed"],
                "dataset_sha256": item["dataset"]["metadata_sha256"],
                "run_count": len(item["runs"]),
                "output_dir": item["output_dir"],
            }
            for name, item in profile_summaries.items()
        },
    }
    _write_json(os.path.join(output_dir, "summary.json"), summary)
    _write_acceptance_markdown(output_dir, summary, profile_summaries)
    manifest = {
        "summary_sha256": _sha256_file(os.path.join(output_dir, "summary.json")),
        "acceptance_sha256": _sha256_file(
            os.path.join(output_dir, "acceptance.md")
        ),
    }
    _write_json(os.path.join(output_dir, "manifest.json"), manifest)
    return {
        "summary": summary,
        "profiles": profile_summaries,
    }


def _write_acceptance_markdown(
    output_dir: str,
    summary: dict[str, Any],
    profiles: dict[str, dict[str, Any]],
) -> None:
    lines = [
        "# 电梯风险排序多进程对齐核验",
        "",
        f"- 总体状态：**{summary['status']}**",
        f"- 进程数：{', '.join(str(value) for value in summary['world_sizes'])}",
        f"- 片内顺序：{', '.join(summary['shard_orders'])}",
        f"- 全局批大小：{summary['batch_size']}",
        f"- 计时复测：每配置 {summary.get('timing_repeats', 1)} 次，取墙钟中位数",
        "",
        "## 分场景结果",
        "",
    ]
    for name, item in profiles.items():
        ds = item["dataset"]
        lines.extend(
            [
                f"### {name}",
                f"- 状态：**{item['status']}**",
                f"- 样本数 / 设备数：{ds['sample_count']} / {ds['device_count']}",
                f"- 补齐比例：配置 {ds['configured_padding_ratio']:.0%}，实测 {ds['actual_padding_ratio']:.4%}",
                f"- 长度比：{ds['configured_length_ratio']}，观测 {ds['observed_length_ratio']}",
                f"- 参考训练耗时：{item['reference']['elapsed_seconds']:.4f}s",
                "",
                "| 进程数 | 片内顺序 | 匹配率 | 分类归属错误 | 越界批 | 高危清单最大差异 | 耗时比 | 内存比 | 状态 |",
                "|---:|:---:|---:|---:|---:|---:|---:|---:|:---:|",
            ]
        )
        for run in item["runs"]:
            lines.append(
                "| {world} | {order} | {ratio:.6%} | {errors} | {bad_batches} | "
                "{threshold_diff} | {speed:.3f} | {memory:.3f} | {status} |".format(
                    world=run["world_size"],
                    order=run["shard_order"],
                    ratio=run["score_alignment"]["matching_sample_ratio"],
                    errors=run["device_attribution"]["misassigned_sample_count"],
                    bad_batches=run["batch_alignment"]["out_of_tolerance_batch_count"],
                    threshold_diff=run["threshold_sensitivity"][
                        "max_list_difference_device_count"
                    ],
                    speed=run["speed_ratio"],
                    memory=run["memory_ratio"],
                    status=run["status"],
                )
            )
        interruption = item["acceptance"]["interruption_recovery"]
        lines.extend(
            [
                "",
                f"- 中断恢复：{interruption['status']}，中断时已保留 "
                f"{interruption['completed_batches_preserved']} 批，恢复后完成 "
                f"{interruption['completed_batches_after_resume']} 批，重复批 "
                f"{interruption['duplicate_batch_count']}。",
                f"- 相反片内顺序逐样本差异："
                f"{sum(entry['score_difference_sample_count'] for entry in item['acceptance']['opposite_shard_order_exact']['entries'])}。",
                "",
            ]
        )
    lines.extend(
        [
            "## 证据入口",
            "",
            "- `summary.json`：机器可读总账。",
            "- `profiles/<场景>/reference/`：单进程全量真值、逐批统计、阈值敏感度。",
            "- `profiles/<场景>/runs/<进程数>__<顺序>/`：逐样本打分、逐批偏差、高危清单与归属。",
            "- `profiles/<场景>/resume_demo/`：终止与重启账目。",
            "",
        ]
    )
    path = os.path.join(output_dir, "acceptance.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))
