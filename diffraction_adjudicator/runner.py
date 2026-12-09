"""AMP microbatch/window inference with exact attribution and cache ledger."""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Iterable

import torch

from .cache import WindowTensorCache
from .config import BATCH_REL_TOL, SCORE_ABS_TOL, RunConfig
from .delivery import load_or_make_delivery_plan, resolve_delivery
from .io_utils import stable_fingerprint, write_json, write_jsonl
from .metrics import measure


torch.set_num_threads(1)
try:
    torch.use_deterministic_algorithms(True)
except Exception:
    pass


def _reduce_dtype(name: str) -> torch.dtype:
    return torch.float16 if name == "float16" else torch.bfloat16


def _build_microbatch_tensors(
    samples: list[dict[str, Any]],
    padded_width: int,
    candidate_slots: int,
) -> dict[str, torch.Tensor]:
    n = len(samples)
    intensity = torch.zeros(n, padded_width, dtype=torch.float32)
    valid_mask = torch.zeros(n, padded_width, dtype=torch.bool)
    positions = torch.zeros(n, candidate_slots, dtype=torch.int64)
    reflections = torch.zeros(n, candidate_slots, dtype=torch.int64)
    ranks = torch.zeros(n, candidate_slots, dtype=torch.int64)
    weights = torch.zeros(n, candidate_slots, dtype=torch.float32)
    candidate_mask = torch.zeros(n, candidate_slots, dtype=torch.bool)
    for row, sample in enumerate(samples):
        valid_length = int(sample["valid_length"])
        intensity[row, :valid_length] = torch.tensor(
            sample["intensities"], dtype=torch.float32
        )
        valid_mask[row, :valid_length] = True
        for column, candidate in enumerate(sample["candidates"]):
            positions[row, column] = int(candidate["position"])
            reflections[row, column] = int(candidate["reflection_index"])
            ranks[row, column] = int(candidate["rank"])
            weights[row, column] = float(candidate["weight"])
            candidate_mask[row, column] = True
    return {
        "intensity": intensity,
        "valid_mask": valid_mask,
        "positions": positions,
        "reflections": reflections,
        "ranks": ranks,
        "weights": weights,
        "candidate_mask": candidate_mask,
    }


def _relative_error(actual: float, expected: float) -> float:
    if expected == 0.0:
        return 0.0 if actual == 0.0 else math.inf
    return abs(actual - expected) / abs(expected)


def _batch_groups(
    dataset: dict[str, Any],
    accepted: list[dict[str, Any]],
) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    samples_by_id = {
        str(sample["sample_id"]): sample for sample in dataset["samples"]
    }
    ordered_by_batch: dict[str, list[dict[str, Any]]] = {
        str(batch["batch_id"]): [] for batch in dataset["batches"]
    }
    for accepted_sample in accepted:
        ordered_by_batch[str(accepted_sample["batch_id"])].append(
            samples_by_id[str(accepted_sample["sample_id"])]
        )
    return [
        (batch, ordered_by_batch[str(batch["batch_id"])])
        for batch in dataset["batches"]
    ]


def _new_aggregate() -> dict[str, Any]:
    return {
        "sample_count": 0,
        "valid_intensity_position_count": 0,
        "candidate_position_count": 0,
        "candidate_reflection_totals": {},
        "total_candidate_intensity": 0.0,
    }


def _merge_aggregate(target: dict[str, Any], source: dict[str, Any]) -> None:
    target["sample_count"] += int(source["sample_count"])
    target["valid_intensity_position_count"] += int(
        source["valid_intensity_position_count"]
    )
    target["candidate_position_count"] += int(source["candidate_position_count"])
    target["total_candidate_intensity"] += float(source["total_candidate_intensity"])
    target_totals = target["candidate_reflection_totals"]
    for reflection_id, value in source["candidate_reflection_totals"].items():
        target_totals[reflection_id] = target_totals.get(reflection_id, 0.0) + float(value)


def _public_aggregate(aggregate: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_count": int(aggregate["sample_count"]),
        "valid_intensity_position_count": int(
            aggregate["valid_intensity_position_count"]
        ),
        "candidate_position_count": int(aggregate["candidate_position_count"]),
        "candidate_reflection_totals": dict(
            sorted(aggregate["candidate_reflection_totals"].items())
        ),
        "total_candidate_intensity": float(aggregate["total_candidate_intensity"]),
    }


def _batch_metric(
    aggregate: dict[str, Any],
    truth: dict[str, Any],
    *,
    max_sample_abs_deviation: float,
) -> dict[str, Any]:
    actual_totals = aggregate["candidate_reflection_totals"]
    truth_totals = truth["candidate_reflection_totals"]
    reflection_relative_errors = {
        key: _relative_error(float(actual_totals.get(key, 0.0)), float(value))
        for key, value in truth_totals.items()
    }
    for key, value in actual_totals.items():
        if key not in truth_totals:
            reflection_relative_errors[key] = math.inf
    total_relative_error = _relative_error(
        float(aggregate["total_candidate_intensity"]),
        float(truth["total_candidate_intensity"]),
    )
    sample_count_match = (
        int(aggregate["sample_count"]) == int(truth["sample_count"])
    )
    valid_position_match = (
        int(aggregate["valid_intensity_position_count"])
        == int(truth["valid_intensity_position_count"])
    )
    candidate_position_match = (
        int(aggregate["candidate_position_count"])
        == int(truth["candidate_position_count"])
    )
    max_reflection_relative_error = max(
        [0.0] + list(reflection_relative_errors.values())
    )
    empty = int(truth["sample_count"]) == 0
    aggregate_nonempty = (
        int(aggregate["candidate_position_count"]) > 0 if not empty else True
    )
    passed = (
        sample_count_match
        and valid_position_match
        and candidate_position_match
        and aggregate_nonempty
        and max_reflection_relative_error <= BATCH_REL_TOL
        and total_relative_error <= BATCH_REL_TOL
        and max_sample_abs_deviation <= SCORE_ABS_TOL
        and math.isfinite(max_reflection_relative_error)
        and math.isfinite(total_relative_error)
    )
    return {
        "sample_count_match": sample_count_match,
        "valid_position_count_match": valid_position_match,
        "candidate_position_count_match": candidate_position_match,
        "max_reflection_relative_error": float(max_reflection_relative_error),
        "total_relative_error": float(total_relative_error),
        "reflection_relative_errors": reflection_relative_errors,
        "max_sample_abs_deviation": float(max_sample_abs_deviation),
        "aggregate_nonempty": bool(aggregate_nonempty),
        "empty_batch": bool(empty),
        "passed": bool(passed),
    }


def run_inference(
    dataset: dict[str, Any],
    model,
    config: RunConfig,
    output_dir: str | Path,
    *,
    delivery_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config.validate()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if delivery_plan is None:
        delivery_plan = load_or_make_delivery_plan(
            dataset["root"],
            dataset["samples"],
            seed=config.delivery_seed,
        )
    resolved = resolve_delivery(dataset["samples"], delivery_plan)
    accepted_delivery_indexes = {
        str(item["sample_id"]): int(item["accepted_delivery_index"])
        for item in resolved.accepted
    }
    reference_by_id = {
        str(record["sample_id"]): record for record in dataset["reference"]
    }
    truth_by_batch = dataset["batch_truth"]["batches"]
    groups = _batch_groups(dataset, resolved.accepted)

    cache_events: list[dict[str, Any]] = []
    sample_records: list[dict[str, Any]] = []
    window_records: list[dict[str, Any]] = []
    batch_records: list[dict[str, Any]] = []
    first_violation: dict[str, Any] | None = None
    max_abs_deviation = 0.0
    sum_abs_deviation = 0.0
    deviation_count = 0
    nan_count = 0
    inf_count = 0
    nonempty_batch_count = 0

    global_microbatch_index = 0
    global_window_index = 0
    with measure() as resource:
        for batch, ordered_samples in groups:
            batch_id = str(batch["batch_id"])
            batch_aggregate = _new_aggregate()
            batch_max_deviation = 0.0
            microbatches = [
                ordered_samples[index:index + config.microbatch_size]
                for index in range(0, len(ordered_samples), config.microbatch_size)
            ]
            windows = [
                microbatches[index:index + config.window_microbatches]
                for index in range(0, len(microbatches), config.window_microbatches)
            ]

            for window_microbatches in windows:
                window_id = f"W{global_window_index:06d}"
                window_index = global_window_index
                global_window_index += 1
                window_aggregate = _new_aggregate()
                window_sample_ids: list[str] = []
                window_microbatch_ids: list[str] = []
                window_tail_sample_ids: list[str] = []
                cache = WindowTensorCache(
                    batch_id=batch_id,
                    window_id=window_id,
                    window_index=window_index,
                    events=cache_events,
                )
                cache_dtype = _reduce_dtype(config.reduce_dtype)

                for window_microbatch_index, microbatch in enumerate(
                    window_microbatches
                ):
                    if not microbatch:
                        continue
                    microbatch_id = f"M{global_microbatch_index:06d}"
                    global_microbatch_index += 1
                    window_microbatch_ids.append(microbatch_id)
                    tensors = _build_microbatch_tensors(
                        microbatch,
                        int(dataset["padded_width"]),
                        int(dataset["candidate_slots"]),
                    )
                    with torch.inference_mode():
                        embeddings = model.encode(
                            tensors["intensity"], tensors["valid_mask"]
                        )
                        cached_embeddings: list[torch.Tensor] = []
                        for row, sample in enumerate(microbatch):
                            if config.cache_enabled:
                                cache.put(
                                    sample_id=str(sample["sample_id"]),
                                    microbatch_id=microbatch_id,
                                    tensor_name="sample_embedding",
                                    tensor=embeddings[row:row + 1].to(cache_dtype),
                                )
                                cached = cache.get(
                                    sample_id=str(sample["sample_id"]),
                                    window_id=window_id,
                                    microbatch_id=microbatch_id,
                                    candidate_count=len(sample["candidates"]),
                                )
                                if cached is None:
                                    cached = embeddings[row:row + 1]
                                cached_embeddings.append(cached.float())
                            else:
                                cached_embeddings.append(embeddings[row:row + 1])
                        score_embeddings = torch.cat(cached_embeddings, dim=0)
                        scores = model.score_candidates(
                            score_embeddings,
                            tensors["intensity"],
                            tensors["valid_mask"],
                            tensors["positions"],
                            tensors["reflections"],
                            tensors["ranks"],
                            tensors["candidate_mask"],
                            tensors["weights"],
                            amp_enabled=config.amp_enabled,
                            reduce_dtype=cache_dtype,
                        )

                    nan_count += int(torch.isnan(scores).sum().item())
                    inf_count += int(torch.isinf(scores).sum().item())
                    for row, sample in enumerate(microbatch):
                        sample_id = str(sample["sample_id"])
                        batch_id_value = str(sample["batch_id"])
                        reference = reference_by_id[sample_id]
                        candidate_records = []
                        sample_max_deviation = 0.0
                        sample_total = 0.0
                        for column, candidate in enumerate(sample["candidates"]):
                            amp_value = float(scores[row, column].item())
                            reference_value = float(
                                reference["candidate_intensities"][
                                    candidate["reflection_id"]
                                ]
                            )
                            deviation = abs(amp_value - reference_value)
                            sample_max_deviation = max(sample_max_deviation, deviation)
                            batch_max_deviation = max(batch_max_deviation, deviation)
                            max_abs_deviation = max(max_abs_deviation, deviation)
                            sum_abs_deviation += deviation
                            deviation_count += 1
                            if deviation > SCORE_ABS_TOL and first_violation is None:
                                first_violation = {
                                    "sample_id": sample_id,
                                    "batch_id": batch_id_value,
                                    "microbatch_id": microbatch_id,
                                    "window_id": window_id,
                                    "window_microbatch_index": window_microbatch_index,
                                    "reflection_id": candidate["reflection_id"],
                                    "reference_intensity": reference_value,
                                    "amp_intensity": amp_value,
                                    "abs_deviation": float(deviation),
                                    "tolerance": SCORE_ABS_TOL,
                                }
                            candidate_records.append(
                                {
                                    "reflection_id": candidate["reflection_id"],
                                    "position": int(candidate["position"]),
                                    "amp_intensity": amp_value,
                                    "reference_intensity": reference_value,
                                    "abs_deviation": float(deviation),
                                }
                            )
                            sample_total += amp_value
                            reflection_id = str(candidate["reflection_id"])
                            window_totals = window_aggregate[
                                "candidate_reflection_totals"
                            ]
                            window_totals[reflection_id] = (
                                window_totals.get(reflection_id, 0.0) + amp_value
                            )
                        valid_length = int(sample["valid_length"])
                        window_aggregate["sample_count"] += 1
                        window_aggregate["valid_intensity_position_count"] += valid_length
                        window_aggregate["candidate_position_count"] += len(
                            sample["candidates"]
                        )
                        window_aggregate["total_candidate_intensity"] += sample_total
                        window_sample_ids.append(sample_id)
                        sample_records.append(
                            {
                                "sample_id": sample_id,
                                "batch_id": batch_id_value,
                                "microbatch_id": microbatch_id,
                                "window_id": window_id,
                                "window_index": window_index,
                                "microbatch_index": global_microbatch_index - 1,
                                "window_microbatch_index": window_microbatch_index,
                                "accepted_delivery_index": accepted_delivery_indexes[
                                    sample_id
                                ],
                                "processed_count": 1,
                                "valid_length": valid_length,
                                "cache_dtype": (
                                    str(cache_dtype).replace("torch.", "")
                                    if config.cache_enabled else "disabled"
                                ),
                                "candidate_reflections": candidate_records,
                                "total_amp_intensity": float(sample_total),
                                "total_reference_intensity": float(
                                    reference["total_intensity"]
                                ),
                                "total_abs_deviation": float(
                                    abs(
                                        sample_total
                                        - float(reference["total_intensity"])
                                    )
                                ),
                                "max_abs_deviation": float(sample_max_deviation),
                            }
                        )
                if window_microbatches and window_microbatches[-1]:
                    window_tail_sample_ids = [
                        str(sample["sample_id"])
                        for sample in window_microbatches[-1]
                    ]
                cache.drop_window()
                window_record = {
                    "window_id": window_id,
                    "window_index": window_index,
                    "batch_id": batch_id,
                    "microbatch_ids": window_microbatch_ids,
                    "sample_ids": window_sample_ids,
                    "sample_count": len(window_sample_ids),
                    "valid_intensity_position_count": int(
                        window_aggregate["valid_intensity_position_count"]
                    ),
                    "candidate_position_count": int(
                        window_aggregate["candidate_position_count"]
                    ),
                    "tail_microbatch_id": (
                        window_microbatch_ids[-1] if window_microbatch_ids else None
                    ),
                    "tail_sample_ids": window_tail_sample_ids,
                    "tail_sample_count": len(window_tail_sample_ids),
                    "tail_sample_ratio": (
                        len(window_tail_sample_ids) / len(window_sample_ids)
                        if window_sample_ids else 0.0
                    ),
                    "cache_store_count": int(cache.store_count),
                    "cache_reuse_count": int(cache.reuse_count),
                    "cache_drop_count": int(cache.drop_count),
                    "cache_cross_window_attempt_count": int(
                        cache.cross_window_attempts
                    ),
                    "candidate_reflection_totals": dict(sorted(
                        window_aggregate["candidate_reflection_totals"].items()
                    )),
                    "total_candidate_intensity": float(
                        window_aggregate["total_candidate_intensity"]
                    ),
                }
                window_records.append(window_record)
                _merge_aggregate(batch_aggregate, window_aggregate)

            truth = truth_by_batch[batch_id]
            metric = _batch_metric(
                batch_aggregate,
                truth,
                max_sample_abs_deviation=batch_max_deviation,
            )
            if int(truth["sample_count"]) > 0:
                nonempty_batch_count += 1
            status = (
                "empty_batch"
                if int(truth["sample_count"]) == 0
                else ("ok" if metric["passed"] else "failed")
            )
            if status == "empty_batch":
                decision = "空观测批：明确无样本，不进入结构标定"
            elif status == "ok":
                decision = "计数、逐样本强度与批汇总均达标，可进入结构标定"
            else:
                decision = "观测批账目未达标，不进入结构标定"
            public_aggregate = _public_aggregate(batch_aggregate)
            batch_records.append(
                {
                    "batch_id": batch_id,
                    "status": status,
                    "processed_sample_count": public_aggregate["sample_count"],
                    "truth_sample_count": int(truth["sample_count"]),
                    "valid_intensity_position_count": public_aggregate[
                        "valid_intensity_position_count"
                    ],
                    "truth_valid_intensity_position_count": int(
                        truth["valid_intensity_position_count"]
                    ),
                    "candidate_position_count": public_aggregate[
                        "candidate_position_count"
                    ],
                    "truth_candidate_position_count": int(
                        truth["candidate_position_count"]
                    ),
                    "candidate_reflection_totals": public_aggregate[
                        "candidate_reflection_totals"
                    ],
                    "truth_candidate_reflection_totals": truth[
                        "candidate_reflection_totals"
                    ],
                    "total_candidate_intensity": public_aggregate[
                        "total_candidate_intensity"
                    ],
                    "truth_total_candidate_intensity": float(
                        truth["total_candidate_intensity"]
                    ),
                    "metrics": metric,
                    "eligible_for_structure_calibration": bool(status == "ok"),
                    "decision": decision,
                }
            )

    processing_elapsed = resource.elapsed_seconds
    processed_counts: dict[str, int] = {}
    for record in sample_records:
        processed_counts[record["sample_id"]] = (
            processed_counts.get(record["sample_id"], 0) + 1
        )
    duplicate_processed = sum(
        1 for count in processed_counts.values() if count > 1
    )
    corpus_ids = {str(sample["sample_id"]) for sample in dataset["samples"]}
    processed_ids = set(processed_counts)
    missing_count = len(corpus_ids - processed_ids)
    extra_count = len(processed_ids - corpus_ids)
    corpus_batch_by_id = {
        str(sample["sample_id"]): str(sample["batch_id"])
        for sample in dataset["samples"]
    }
    wrong_batch_count = sum(
        1
        for record in sample_records
        if str(record["batch_id"]) != corpus_batch_by_id[str(record["sample_id"])]
    )

    cache_kind_counts: dict[str, int] = {}
    cross_window_misuse_count = 0
    for event in cache_events:
        kind = str(event["kind"])
        cache_kind_counts[kind] = cache_kind_counts.get(kind, 0) + 1
        if kind == "reuse":
            owner = event.get("owner_window")
            if owner != event.get("window_id"):
                cross_window_misuse_count += 1
            if event.get("sample_id") != event.get("embedding_sample_id"):
                cross_window_misuse_count += 1

    mean_abs_deviation = (
        sum_abs_deviation / deviation_count if deviation_count else 0.0
    )
    attribute_pass = (
        duplicate_processed == 0
        and missing_count == 0
        and extra_count == 0
        and wrong_batch_count == 0
        and all(count == 1 for count in processed_counts.values())
    )
    score_pass = (
        max_abs_deviation <= SCORE_ABS_TOL
        and first_violation is None
        and nan_count == 0
        and inf_count == 0
    )
    batch_pass = all(record["metrics"]["passed"] for record in batch_records)
    cache_pass = (
        cross_window_misuse_count == 0
        and cache_kind_counts.get("cache_miss", 0) == 0
        and cache_kind_counts.get("cross_window_miss", 0) == 0
    )
    overall_pass = bool(attribute_pass and score_pass and batch_pass and cache_pass)
    nonempty_result_present = all(
        record["processed_sample_count"] > 0
        for record in batch_records
        if record["truth_sample_count"] > 0
    )
    summary = {
        "run_id": config.name,
        "dataset": dataset["name"],
        "input_fingerprint": {
            "corpus": (
                dataset.get("generation_manifest", {})
                .get("sha256", {})
                .get("corpus")
            ),
            "reference": (
                dataset.get("generation_manifest", {})
                .get("sha256", {})
                .get("reference")
            ),
            "model": (
                dataset.get("generation_manifest", {})
                .get("sha256", {})
                .get("model")
            ),
            "delivery_plan": stable_fingerprint(delivery_plan),
        },
        "config": {
            "name": config.name,
            "microbatch_size": config.microbatch_size,
            "window_microbatches": config.window_microbatches,
            "delivery_seed": config.delivery_seed,
            "amp_enabled": config.amp_enabled,
            "cache_enabled": config.cache_enabled,
            "reduce_dtype": config.reduce_dtype,
        },
        "delivery": {
            "entry_count": len(resolved.records),
            "accepted_count": len(resolved.accepted),
            "duplicate_ignored_count": resolved.duplicate_count,
            "missing_count": missing_count,
            "extra_count": extra_count,
            "batch_conflict_count": 0,
            "extra_delivery_sample_count": len(resolved.extra_sample_ids),
        },
        "attribution": {
            "sample_count": len(dataset["samples"]),
            "processed_sample_count": len(sample_records),
            "duplicate_processed_sample_count": duplicate_processed,
            "missing_sample_count": missing_count,
            "extra_sample_count": extra_count,
            "wrong_batch_count": wrong_batch_count,
            "passed": bool(attribute_pass),
        },
        "scores": {
            "candidate_count": deviation_count,
            "max_abs_deviation": float(max_abs_deviation),
            "mean_abs_deviation": float(mean_abs_deviation),
            "tolerance": SCORE_ABS_TOL,
            "first_violation": first_violation,
            "nan_count": int(nan_count),
            "inf_count": int(inf_count),
            "passed": bool(score_pass),
        },
        "cache": {
            "event_counts": cache_kind_counts,
            "cross_window_misuse_count": int(cross_window_misuse_count),
            "window_boundary_drop_required": True,
            "passed": bool(cache_pass),
        },
        "batches": {
            "batch_count": len(batch_records),
            "nonempty_batch_count": nonempty_batch_count,
            "empty_batch_count": len(batch_records) - nonempty_batch_count,
            "passed": bool(batch_pass),
            "max_relative_error": max(
                [0.0]
                + [
                    float(record["metrics"]["max_reflection_relative_error"])
                    for record in batch_records
                ]
            ),
            "nonempty_result_present": bool(nonempty_result_present),
        },
        "window": {
            "window_count": len(window_records),
            "max_tail_sample_ratio": max(
                [0.0] + [record["tail_sample_ratio"] for record in window_records]
            ),
        },
        "resource": {
            "elapsed_seconds": float(resource.elapsed_seconds),
            "peak_rss_bytes": int(resource.peak_rss_bytes),
            "peak_rss_mb": float(resource.peak_rss_bytes / 1024**2),
            "used_swap_bytes": int(resource.used_swap_bytes),
        },
        "overall_pass": overall_pass,
    }
    summary["processing_elapsed_seconds"] = float(processing_elapsed)

    write_jsonl(output_dir / "sample_results.jsonl", sample_records)
    write_jsonl(output_dir / "sample_deviations.jsonl", sample_records)
    write_jsonl(output_dir / "cache_events.jsonl", cache_events)
    write_jsonl(output_dir / "window_summary.jsonl", window_records)
    write_json(output_dir / "batch_summary.json", batch_records)
    write_jsonl(output_dir / "delivery_resolution.jsonl", resolved.records)
    _write_deviations_csv(output_dir / "sample_deviations.csv", sample_records)
    _write_batch_csv(output_dir / "batch_summary.csv", batch_records)
    stable_payload = {
        "sample_scores": sorted([
            {
                "sample_id": record["sample_id"],
                "batch_id": record["batch_id"],
                "candidate_reflections": [
                    {
                        "reflection_id": candidate["reflection_id"],
                        "amp_intensity": candidate["amp_intensity"],
                    }
                    for candidate in record["candidate_reflections"]
                ],
                "max_abs_deviation": record["max_abs_deviation"],
            }
            for record in sample_records
        ], key=lambda item: item["sample_id"]),
        "batch_totals": sorted([
            {
                "batch_id": record["batch_id"],
                "candidate_reflection_totals": record["candidate_reflection_totals"],
                "total_candidate_intensity": record["total_candidate_intensity"],
                "sample_count": record["processed_sample_count"],
                "valid_intensity_position_count": record[
                    "valid_intensity_position_count"
                ],
            }
            for record in batch_records
        ], key=lambda item: item["batch_id"]),
        "processing_counts": sorted(processed_counts.items()),
        "cache_event_counts": cache_kind_counts,
        "mean_abs_deviation": float(mean_abs_deviation),
        "max_abs_deviation": float(max_abs_deviation),
    }
    summary["deterministic_fingerprint"] = stable_fingerprint(stable_payload)
    write_json(output_dir / "run_summary.json", summary)
    return summary


def _write_deviations_csv(
    path: Path,
    records: Iterable[dict[str, Any]],
) -> None:
    fields = [
        "sample_id", "batch_id", "microbatch_id", "window_id",
        "reflection_id", "reference_intensity", "amp_intensity",
        "abs_deviation",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in records:
            for candidate in record["candidate_reflections"]:
                writer.writerow(
                    {
                        "sample_id": record["sample_id"],
                        "batch_id": record["batch_id"],
                        "microbatch_id": record["microbatch_id"],
                        "window_id": record["window_id"],
                        "reflection_id": candidate["reflection_id"],
                        "reference_intensity": candidate["reference_intensity"],
                        "amp_intensity": candidate["amp_intensity"],
                        "abs_deviation": candidate["abs_deviation"],
                    }
                )


def _write_batch_csv(
    path: Path,
    records: Iterable[dict[str, Any]],
) -> None:
    fields = [
        "batch_id", "status", "processed_sample_count", "truth_sample_count",
        "valid_intensity_position_count", "truth_valid_intensity_position_count",
        "candidate_position_count", "truth_candidate_position_count",
        "total_candidate_intensity", "truth_total_candidate_intensity",
        "max_reflection_relative_error", "eligible_for_structure_calibration",
        "decision",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow(
                {
                    "batch_id": record["batch_id"],
                    "status": record["status"],
                    "processed_sample_count": record["processed_sample_count"],
                    "truth_sample_count": record["truth_sample_count"],
                    "valid_intensity_position_count": record[
                        "valid_intensity_position_count"
                    ],
                    "truth_valid_intensity_position_count": record[
                        "truth_valid_intensity_position_count"
                    ],
                    "candidate_position_count": record["candidate_position_count"],
                    "truth_candidate_position_count": record[
                        "truth_candidate_position_count"
                    ],
                    "total_candidate_intensity": record[
                        "total_candidate_intensity"
                    ],
                    "truth_total_candidate_intensity": record[
                        "truth_total_candidate_intensity"
                    ],
                    "max_reflection_relative_error": record["metrics"][
                        "max_reflection_relative_error"
                    ],
                    "eligible_for_structure_calibration": record[
                        "eligible_for_structure_calibration"
                    ],
                    "decision": record["decision"],
                }
            )


def run_sequential_baseline(dataset: dict[str, Any], model) -> dict[str, Any]:
    """Full-precision one-sample-at-a-time inference baseline."""
    from .corpus import reference_sample

    with measure() as resource:
        outputs = []
        for sample in dataset["samples"]:
            outputs.append(
                reference_sample(
                    model,
                    sample,
                    int(dataset["padded_width"]),
                    int(dataset["candidate_slots"]),
                )
            )
    return {
        "sample_count": len(outputs),
        "elapsed_seconds": float(resource.elapsed_seconds),
        "peak_rss_bytes": int(resource.peak_rss_bytes),
        "total_candidate_intensity": float(
            sum(item["total_intensity"] for item in outputs)
        ),
    }
