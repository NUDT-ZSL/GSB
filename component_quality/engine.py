from __future__ import annotations

import concurrent.futures
import math
import multiprocessing
import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .ledger import PreparedLedger, sanitize_record
from .model import infer_one, params_from_model_state
from .shards import ReconstructedArchive, ReconstructedGroup


VERDICT_BY_GRADE = {0: "rejected", 1: "manual_review", 2: "accepted"}


@dataclass(frozen=True)
class InferenceConfig:
    processes: int = 2
    micro_batch: int = 8
    accum_window: int = 256
    parallel_backend: str = "process"
    score_tolerance: float = 1e-5
    grade_agreement_min: float = 0.995
    shard_tolerance: float = 1e-6
    runtime_limit_seconds: float = 150.0
    memory_limit_mib: float = 640.0

    @classmethod
    def from_mapping(cls, payload: dict[str, Any]) -> "InferenceConfig":
        values = dict(payload)
        processes = values.pop("processes", values.pop("process_count", cls.processes))
        if isinstance(processes, (list, tuple)):
            if len(processes) != 1:
                raise ValueError("a run configuration must select exactly one process count")
            processes = processes[0]
        micro = values.pop("micro_batch", values.pop("micro_batches", cls.micro_batch))
        if isinstance(micro, (list, tuple)):
            if len(micro) != 1:
                raise ValueError("a run configuration must select one microbatch size")
            micro = micro[0]
        window = values.pop(
            "accum_window", values.pop("accum_windows", cls.accum_window)
        )
        if isinstance(window, (list, tuple)):
            if len(window) != 1:
                raise ValueError("a run configuration must select one accumulation window")
            window = window[0]
        return cls(
            processes=int(processes),
            micro_batch=int(micro),
            accum_window=int(window),
            parallel_backend=str(
                values.pop("parallel_backend", values.pop("backend", cls.parallel_backend))
            ),
            score_tolerance=float(values.pop("score_tolerance", cls.score_tolerance)),
            grade_agreement_min=float(
                values.pop("grade_agreement_min", cls.grade_agreement_min)
            ),
            shard_tolerance=float(values.pop("shard_tolerance", cls.shard_tolerance)),
            runtime_limit_seconds=float(
                values.pop("runtime_limit_seconds", cls.runtime_limit_seconds)
            ),
            memory_limit_mib=float(values.pop("memory_limit_mib", cls.memory_limit_mib)),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "processes": self.processes,
            "micro_batch": self.micro_batch,
            "accum_window": self.accum_window,
            "parallel_backend": self.parallel_backend,
            "score_tolerance": self.score_tolerance,
            "grade_agreement_min": self.grade_agreement_min,
            "shard_tolerance": self.shard_tolerance,
            "runtime_limit_seconds": self.runtime_limit_seconds,
            "memory_limit_mib": self.memory_limit_mib,
        }

    def validate(self) -> None:
        if self.processes < 1:
            raise ValueError("processes must be >= 1")
        if self.micro_batch < 1:
            raise ValueError("micro_batch must be >= 1")
        if self.accum_window < 1:
            raise ValueError("accum_window must be >= 1")
        if self.parallel_backend not in {"process", "thread", "serial"}:
            raise ValueError("parallel_backend must be process, thread or serial")


def _position_payload(ledger: PreparedLedger, component_id: str) -> Any:
    return ledger.entries[component_id].position


def _base_result(
    ledger: PreparedLedger,
    component_id: str,
    *,
    status: str,
    decision: str,
    reason: str,
    edge_flags: list[str] | None = None,
) -> dict[str, Any]:
    entry = ledger.entries[component_id]
    reports = ledger.records.get(component_id, [])
    record = ledger.canonical.get(component_id)
    return {
        "component_id": component_id,
        "position": entry.position,
        "position_key": entry.key,
        "ledger_order": int(entry.order),
        "status": status,
        "decision": decision,
        "reason": reason,
        "grade": None,
        "accepted_record": bool(record.accepted) if record is not None else False,
        "report_count": len(reports),
        "valid_position_count": 0,
        "total_position_count": int(record.length) if record is not None else 0,
        "padding_position_count": int(record.length) if record is not None else 0,
        "valid_ratio": 0.0,
        "padding_ratio": 1.0 if record is not None and record.length else 0.0,
        "weighted_measurement": None,
        "weighted_abs_measurement": None,
        "weighted_score": None,
        "weighted_contribution_sum": None,
        "weighted_score_sum": None,
        "grade_margin": None,
        "edge_flags": list(edge_flags or []),
    }


def _decision_for(
    grade: int,
    *,
    accepted_record: bool,
    valid_count: int,
    inconsistent_duplicates: bool,
) -> tuple[str, str]:
    if valid_count == 0:
        return "manual_review", "all_positions_invalid"
    if not accepted_record:
        return "manual_review", "record_not_adopted"
    if inconsistent_duplicates:
        return "manual_review", "inconsistent_duplicate_reports"
    return VERDICT_BY_GRADE.get(grade, "manual_review"), "model_grade"


def _infer_trusted_component(
    ledger: PreparedLedger,
    component_id: str,
    params: dict[str, np.ndarray],
    inconsistent_ids: set[str],
) -> dict[str, Any]:
    record = ledger.canonical.get(component_id)
    if record is None:
        return _base_result(
            ledger,
            component_id,
            status="missing_record",
            decision="manual_review",
            reason="no_component_record",
            edge_flags=["missing_record"],
        )

    sequence, mask, valid_count, input_flags = sanitize_record(record)
    try:
        inference = infer_one(sequence, mask, params)
    except Exception as exc:  # noqa: BLE001 - explicit per-component review state
        result = _base_result(
            ledger,
            component_id,
            status="inference_error",
            decision="manual_review",
            reason=f"inference_error:{type(exc).__name__}",
            edge_flags=input_flags + ["inference_error"],
        )
        result["error"] = str(exc)
        return result

    edge_flags = list(input_flags)
    if record.length and inference["padding_ratio"] > 0.6:
        edge_flags.append("high_padding")
    decision, reason = _decision_for(
        int(inference["grade"]),
        accepted_record=record.accepted,
        valid_count=int(inference["valid_position_count"]),
        inconsistent_duplicates=component_id in inconsistent_ids,
    )
    result = _base_result(
        ledger,
        component_id,
        status="trusted",
        decision=decision,
        reason=reason,
        edge_flags=edge_flags,
    )
    scores = np.asarray(inference["weighted_score"], dtype=np.float64)
    if scores.size >= 2:
        ordered = np.sort(scores)
        margin = float(ordered[-1] - ordered[-2])
    else:
        margin = 0.0
    result.update(
        {
            "grade": int(inference["grade"]),
            "valid_position_count": int(inference["valid_position_count"]),
            "total_position_count": int(inference["total_position_count"]),
            "padding_position_count": int(inference["padding_position_count"]),
            "valid_ratio": float(inference["valid_ratio"]),
            "padding_ratio": float(inference["padding_ratio"]),
            "weighted_measurement": float(inference["weighted_measurement"]),
            "weighted_abs_measurement": float(inference["weighted_abs_measurement"]),
            "weighted_score": [float(value) for value in inference["weighted_score"]],
            "weighted_contribution_sum": [
                float(value) for value in inference["weighted_contribution_sum"]
            ],
            "weighted_score_sum": float(inference["weighted_score_sum"]),
            "grade_margin": margin,
        }
    )
    return result


def _untrusted_component(
    ledger: PreparedLedger,
    component_id: str,
    group: ReconstructedGroup | None,
    reason: str,
) -> dict[str, Any]:
    result = _base_result(
        ledger,
        component_id,
        status="untrusted",
        decision="manual_review",
        reason=reason,
        edge_flags=["untrusted_shard_scope"],
    )
    if group is not None:
        result["archive_group"] = group.group_id
        result["archive_batch_ids"] = list(group.batch_ids)
    return result


def _partition_ids(
    ids: list[str],
    ledger: PreparedLedger,
    micro_batch: int,
    accum_window: int,
) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    accumulated_positions = 0
    for component_id in ids:
        record = ledger.canonical.get(component_id)
        length = int(record.length) if record is not None else 0
        if current and (
            len(current) >= micro_batch
            or accumulated_positions + length > accum_window
        ):
            batches.append(current)
            current = []
            accumulated_positions = 0
        current.append(component_id)
        accumulated_positions += length
    if current:
        batches.append(current)
    return batches


_WORKER_CONTEXT: dict[str, Any] | None = None


def _worker_infer_batch(
    task: tuple[str, list[str]],
) -> list[dict[str, Any]]:
    context = _WORKER_CONTEXT
    if context is None:
        raise RuntimeError("worker context was not initialized")
    group_id, component_ids = task
    ledger: PreparedLedger = context["ledger"]
    group_params = context["group_params"]
    inconsistent_ids: set[str] = context["inconsistent_ids"]
    params = group_params[group_id]
    return [
        _infer_trusted_component(ledger, component_id, params, inconsistent_ids)
        for component_id in component_ids
    ]


def _task_batches(
    ledger: PreparedLedger,
    trusted_ids: list[str],
    id_to_group: dict[str, ReconstructedGroup],
    config: InferenceConfig,
) -> list[tuple[str, list[str]]]:
    by_group: dict[str, list[str]] = {}
    for component_id in trusted_ids:
        group = id_to_group.get(component_id)
        if group is not None and group.trusted:
            by_group.setdefault(group.group_id, []).append(component_id)
    tasks: list[tuple[str, list[str]]] = []
    for group_id, ids in by_group.items():
        for batch in _partition_ids(
            ids, ledger, config.micro_batch, config.accum_window
        ):
            tasks.append((group_id, batch))
    return tasks


def _execute_tasks(
    ledger: PreparedLedger,
    groups_by_id: dict[str, ReconstructedGroup],
    tasks: list[tuple[str, list[str]]],
    config: InferenceConfig,
    inconsistent_ids: set[str],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    global _WORKER_CONTEXT
    params = {
        group_id: params_from_model_state(group.model_state)
        for group_id, group in groups_by_id.items()
        if group.trusted and group.model_state is not None
    }
    _WORKER_CONTEXT = {
        "ledger": ledger,
        "group_params": params,
        "inconsistent_ids": inconsistent_ids,
        "config": config,
    }
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    backend = config.parallel_backend
    worker_count = min(config.processes, max(len(tasks), 1))
    fallback_reason: str | None = None

    backend_used = "serial"
    process_attempted = False
    if backend == "process" and worker_count > 1 and len(tasks) > 1:
        process_attempted = True
        try:
            mp_context = multiprocessing.get_context("fork")
            with mp_context.Pool(processes=worker_count) as pool:
                for batch_results in pool.imap_unordered(
                    _worker_infer_batch, tasks, chunksize=1
                ):
                    results.extend(batch_results)
            backend_used = "process"
        except Exception as exc:  # noqa: BLE001 - deterministic in-process fallback
            fallback_reason = f"{type(exc).__name__}: {exc}"
            backend = "serial"
    if not process_attempted:
        if backend == "thread" and worker_count > 1 and len(tasks) > 1:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=worker_count
            ) as executor:
                for batch_results in executor.map(_worker_infer_batch, tasks):
                    results.extend(batch_results)
            backend_used = "thread"
        else:
            for task in tasks:
                results.extend(_worker_infer_batch(task))
            backend_used = "serial"

    merged: dict[str, dict[str, Any]] = {}
    duplicate_ids: list[str] = []
    for result in results:
        component_id = result["component_id"]
        if component_id in merged:
            duplicate_ids.append(component_id)
            continue
        merged[component_id] = result
    expected_ids = {
        component_id for _, component_ids in tasks for component_id in component_ids
    }
    missing_ids = expected_ids - set(merged)
    if missing_ids:
        recovery_tasks: list[tuple[str, list[str]]] = []
        for group_id, component_ids in tasks:
            remaining = [
                component_id for component_id in component_ids if component_id in missing_ids
            ]
            if remaining:
                recovery_tasks.append((group_id, remaining))
        for task in recovery_tasks:
            for result in _worker_infer_batch(task):
                component_id = result["component_id"]
                if component_id not in merged:
                    merged[component_id] = result
        backend_used = f"{backend_used}+serial_recovery"
    _WORKER_CONTEXT = None
    execution = {
        "requested_processes": config.processes,
        "workers_used": worker_count,
        "backend_requested": config.parallel_backend,
        "backend_used": backend_used,
        "task_count": len(tasks),
        "micro_batch": config.micro_batch,
        "accum_window": config.accum_window,
        "elapsed_seconds": time.perf_counter() - started,
        "fallback_reason": fallback_reason,
        "duplicate_worker_result_ids": duplicate_ids,
    }
    return merged, execution


def _batch_edge_summaries(
    ledger: PreparedLedger,
    archive: ReconstructedArchive,
    results: dict[str, dict[str, Any]],
    config: InferenceConfig,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    batch_rows = archive.component_batches
    if not batch_rows:
        for group in archive.groups:
            batch_rows.append(
                {
                    "batch_id": f"{group.group_id}:all",
                    "component_ids": group.component_ids,
                    "component_start": group.component_start,
                    "component_end": group.component_end,
                }
            )
    for index, batch in enumerate(batch_rows):
        raw_ids = batch.get("component_ids", [])
        if not raw_ids and "component_start" in batch and "component_end" in batch:
            raw_ids = ledger.order[
                int(batch["component_start"]) : int(batch["component_end"])
            ]
        ids = [str(item) for item in raw_ids if str(item) in results]
        if not ids:
            continue
        trusted = [results[component_id] for component_id in ids if results[component_id]["status"] == "trusted"]
        lengths = [int(result["total_position_count"]) for result in trusted]
        valid_counts = [int(result["valid_position_count"]) for result in trusted]
        total_positions = int(sum(lengths))
        total_padding = int(sum(int(result["padding_position_count"]) for result in trusted))
        flags: list[str] = []
        if len(ids) < config.micro_batch:
            flags.append("component_count_below_micro_batch")
        if trusted and all(count == 0 for count in valid_counts):
            flags.append("all_invalid")
        if trusted and any(count == 1 for count in valid_counts):
            flags.append("single_valid")
        if trusted and lengths and len(set(lengths)) == 1:
            flags.append("all_equal_lengths")
        if trusted and total_positions and total_padding / total_positions > 0.6:
            flags.append("high_padding")
        if trusted and lengths and min(lengths) <= 64:
            flags.append("contains_short_record")
        if any(results[component_id]["status"] == "untrusted" for component_id in ids):
            flags.append("contains_untrusted_scope")
        rows.append(
            {
                "batch_id": str(batch.get("batch_id", batch.get("id", f"batch-{index}"))),
                "component_start": int(batch.get("component_start", 0)),
                "component_end": int(batch.get("component_end", len(ids))),
                "component_count": len(ids),
                "component_ids": ids,
                "trusted_component_count": len(trusted),
                "total_position_count": total_positions,
                "valid_position_count": int(sum(valid_counts)),
                "padding_ratio": (
                    float(total_padding) / float(total_positions) if total_positions else 0.0
                ),
                "minimum_record_length": min(lengths) if lengths else None,
                "maximum_record_length": max(lengths) if lengths else None,
                "edge_flags": flags,
                "is_boundary_configuration": bool(flags),
            }
        )
    return rows


def _summarize(
    ledger: PreparedLedger,
    archive: ReconstructedArchive,
    results: dict[str, dict[str, Any]],
    config: InferenceConfig,
    execution: dict[str, Any],
    assignment_conflicts: list[str],
) -> dict[str, Any]:
    by_position: dict[str, dict[str, Any]] = {}
    verdict_totals = {"accepted": 0, "manual_review": 0, "rejected": 0}
    trusted_count = 0
    untrusted_count = 0
    attributed_errors: list[dict[str, Any]] = []
    for component_id in ledger.order:
        result = results.get(component_id)
        if result is None:
            continue
        position = ledger.entries[component_id].position
        if result["position_key"] != ledger.entries[component_id].key:
            attributed_errors.append(
                {
                    "component_id": component_id,
                    "expected_position": position,
                    "actual_position": result["position"],
                }
            )
        decision = str(result["decision"])
        verdict_totals[decision] += 1
        if result["status"] == "trusted":
            trusted_count += 1
        else:
            untrusted_count += 1
        key = ledger.entries[component_id].key
        row = by_position.setdefault(
            key,
            {
                "position_key": key,
                "position": position,
                "component_count": 0,
                "valid_position_count": 0,
                "weighted_measurement_sum": 0.0,
                "weighted_score_sum": 0.0,
                "accepted_count": 0,
                "manual_review_count": 0,
                "rejected_count": 0,
                "verdict_total": 0,
            },
        )
        row["component_count"] += 1
        row["valid_position_count"] += int(result["valid_position_count"] or 0)
        if result["weighted_measurement"] is not None:
            row["weighted_measurement_sum"] += float(result["weighted_measurement"])
        if result["weighted_score_sum"] is not None:
            row["weighted_score_sum"] += float(result["weighted_score_sum"])
        if decision == "accepted":
            row["accepted_count"] += 1
        elif decision == "rejected":
            row["rejected_count"] += 1
        else:
            row["manual_review_count"] += 1
        row["verdict_total"] += 1

    inconsistent_ids = {
        str(item["component_id"])
        for item in ledger.duplicate_reports
        if item.get("inconsistent_payloads")
    }
    missing_output = [
        component_id for component_id in ledger.order if component_id not in results
    ]
    output_ids = list(results)
    duplicate_output = len(output_ids) - len(set(output_ids))
    edge_batches = _batch_edge_summaries(ledger, archive, results, config)
    trusted_scope = [
        group.scope() for group in archive.groups if group.trusted
    ]
    untrusted_scope = archive.untrusted_batches()
    return {
        "schema": "component-quality-inference/v1",
        "config": config.as_dict(),
        "execution": execution,
        "ledger": {
            "unique_component_count": ledger.unique_count,
            "output_component_count": len(results),
            "duplicate_output_component_count": duplicate_output,
            "missing_output_component_count": len(missing_output),
            "duplicate_output_ids": [] if duplicate_output == 0 else ["<unreachable>"],
            "missing_output_ids": missing_output,
            "duplicate_report_count": len(ledger.duplicate_reports),
            "duplicate_reports": ledger.duplicate_reports,
            "missing_input_component_count": len(ledger.missing_components),
            "missing_input_components": ledger.missing_components,
            "unexpected_record_count": len(ledger.unexpected_records),
            "unexpected_records": ledger.unexpected_records,
            "input_issues": ledger.issues,
            "inconsistent_duplicate_ids": sorted(inconsistent_ids),
            "assignment_conflict_ids": sorted(assignment_conflicts),
            "attribution_error_count": len(attributed_errors) + len(assignment_conflicts),
            "attribution_errors": attributed_errors,
        },
        "archive": archive.as_dict(),
        "trusted_component_count": trusted_count,
        "untrusted_component_count": untrusted_count,
        "trusted_scope": trusted_scope,
        "untrusted_batches": untrusted_scope,
        "verdict_counts": verdict_totals,
        "verdict_labels_zh": {
            "accepted": "可入库",
            "manual_review": "需人工复核",
            "rejected": "拒收",
        },
        "verdict_total": sum(verdict_totals.values()),
        "verdict_total_matches_unique": sum(verdict_totals.values()) == ledger.unique_count,
        "by_position": [by_position[key] for key in sorted(by_position)],
        "position_count": len(by_position),
        "edge_batches": edge_batches,
        "boundary_configuration": any(
            batch["is_boundary_configuration"] for batch in edge_batches
        ),
        "component_results": [results[component_id] for component_id in ledger.order],
    }


def infer_components(
    ledger: PreparedLedger,
    archive: ReconstructedArchive,
    config: InferenceConfig | dict[str, Any] | None = None,
) -> dict[str, Any]:
    if config is None:
        config = InferenceConfig()
    elif isinstance(config, dict):
        config = InferenceConfig.from_mapping(config)
    config.validate()

    id_to_group: dict[str, ReconstructedGroup] = {}
    assignment_conflicts: list[str] = []
    for group in archive.groups:
        for component_id in group.component_ids:
            if component_id in id_to_group:
                assignment_conflicts.append(component_id)
                continue
            id_to_group[component_id] = group

    trusted_ids: list[str] = []
    untrusted_results: dict[str, dict[str, Any]] = {}
    for component_id in ledger.order:
        group = id_to_group.get(component_id)
        if group is None:
            untrusted_results[component_id] = _untrusted_component(
                ledger, component_id, None, "component_scope_not_in_archive"
            )
        elif component_id in assignment_conflicts:
            untrusted_results[component_id] = _untrusted_component(
                ledger, component_id, group, "component_scope_assigned_more_than_once"
            )
        elif not group.trusted:
            untrusted_results[component_id] = _untrusted_component(
                ledger, component_id, group, "shard_scope_untrusted"
            )
        else:
            trusted_ids.append(component_id)

    inconsistent_ids = {
        str(item["component_id"])
        for item in ledger.duplicate_reports
        if item.get("inconsistent_payloads")
    }
    groups_by_id = {group.group_id: group for group in archive.groups}
    tasks = _task_batches(ledger, trusted_ids, id_to_group, config)
    inferred, execution = _execute_tasks(
        ledger, groups_by_id, tasks, config, inconsistent_ids
    )
    results = dict(untrusted_results)
    for component_id in ledger.order:
        if component_id in inferred:
            results[component_id] = inferred[component_id]
    for component_id in ledger.order:
        if component_id not in results:
            results[component_id] = _untrusted_component(
                ledger, component_id, id_to_group.get(component_id), "component_not_scheduled"
            )

    summary = _summarize(
        ledger, archive, results, config, execution, assignment_conflicts
    )
    summary["inference_seconds"] = float(execution["elapsed_seconds"])
    if summary["verdict_total_matches_unique"] is False:
        raise AssertionError("verdict categories do not sum to unique ledger components")
    if summary["ledger"]["duplicate_output_component_count"] != 0:
        raise AssertionError("duplicate component identifiers were emitted")
    if summary["ledger"]["missing_output_component_count"] != 0:
        raise AssertionError("unique ledger component identifiers were omitted")
    return summary


def validate_inference_invariants(result: dict[str, Any]) -> dict[str, Any]:
    ledger = result["ledger"]
    archive = result["archive"]
    unique = ledger["unique_component_count"]
    verdicts = result["verdict_counts"]
    checks = {
        "unique_ledger_matches_output": unique == ledger["output_component_count"],
        "duplicate_output_zero": ledger["duplicate_output_component_count"] == 0,
        "missing_output_zero": ledger["missing_output_component_count"] == 0,
        "attribution_errors_zero": ledger["attribution_error_count"] == 0,
        "verdict_sum_matches_unique": sum(verdicts.values()) == unique,
        "trusted_plus_untrusted_matches_unique": (
            result["trusted_component_count"] + result["untrusted_component_count"] == unique
        ),
        "no_nonfinite_trusted_metrics": all(
            component["status"] != "trusted"
            or (
                component["weighted_measurement"] is not None
                and math.isfinite(float(component["weighted_measurement"]))
                and component["weighted_score"] is not None
                and all(math.isfinite(float(value)) for value in component["weighted_score"])
            )
            for component in result["component_results"]
        ),
        "archive_has_explicit_scope": bool(result["trusted_scope"] or result["untrusted_batches"]),
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "untrusted_scope_component_count": int(
            sum(batch["component_count"] for batch in result["untrusted_batches"])
        ),
    }


__all__ = [
    "InferenceConfig",
    "infer_components",
    "validate_inference_invariants",
]
