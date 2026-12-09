from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import FaultSpec, TrainConfig
from .corpus import generate_boundary_corpus
from .parallel import run_parallel_training
from .reference import run_reference_training
from .stream import load_corpus
from .verify import audit_processed_step_ids, compare_runs
from .io_utils import read_jsonl


def diagnose_training_faults(corpus_dir: str | Path) -> dict[str, Any]:
    config = TrainConfig(microbatch_size=1, window_microbatches=2, worker_count=2)
    reference = run_reference_training(corpus_dir, config)
    fault_specs = [
        FaultSpec(name="duplicate_shared_gradient", window_id=1, rank=1),
        FaultSpec(name="missing_shared_gradient", window_id=1, rank=1),
        FaultSpec(name="double_optimizer_commit", window_id=1),
        FaultSpec(name="missing_optimizer_commit", window_id=1),
    ]
    results: list[dict[str, Any]] = []
    for fault in fault_specs:
        parallel = run_parallel_training(corpus_dir, config, fault=fault)
        comparison = compare_runs(reference, parallel)
        event = (parallel.get("fault", {}).get("events") or [{}])[0]
        if fault.name in {"duplicate_shared_gradient", "missing_shared_gradient"}:
            location = comparison["gradients"].get("first_violation") or {}
            detected = (
                comparison["gradients"]["max_abs_gradient_diff"] is not None
                and comparison["gradients"]["max_abs_gradient_diff"] > 1e-5
                and location.get("window_id") == fault.window_id
                and location.get("step_id") == event.get("first_step_id")
                and location.get("worker_rank") == fault.rank
            )
            rule = "gradient max abs > 1e-5 and path/window/process/step location"
        elif fault.name == "double_optimizer_commit":
            drift = comparison["optimizer"].get("first_drift") or {}
            detected = fault.window_id in comparison["optimizer"]["duplicate_windows"] and drift.get("drift") == "duplicate_commit"
            rule = "window commit count > 1 and version sequence drift"
        else:
            drift = comparison["optimizer"].get("first_drift") or {}
            detected = fault.window_id in comparison["optimizer"]["missing_windows"] and drift.get("drift") == "missing_commit"
            rule = "expected window commit absent and version sequence drift"
        results.append(
            {
                "fault_class": fault.name,
                "injected_location": {
                    "window_id": fault.window_id,
                    "worker_rank": fault.rank,
                    "event": event,
                },
                "detected": bool(detected),
                "detection_rule": rule,
                "comparison_passed": comparison["passed"],
                "located_evidence": {
                    "gradient_first_violation": comparison["gradients"].get("first_violation"),
                    "optimizer_first_drift": comparison["optimizer"].get("first_drift"),
                    "account_mismatches": comparison["gradients"]["account_mismatches"][:10],
                },
            }
        )
    return {
        "schema": "spacecraft-fault-diagnosis/v1",
        "corpus_dir": str(corpus_dir),
        "config": config.as_dict(),
        "all_faults_detected": all(item["detected"] for item in results),
        "cases": results,
    }


def diagnose_attribution_faults(stress_corpus_dir: str | Path) -> dict[str, Any]:
    resolved = load_corpus(stress_corpus_dir)
    manifest = resolved["manifest"]
    step_records = {row["step_id"]: row for row in read_jsonl(Path(stress_corpus_dir) / "steps.jsonl")}

    def experiment_for_step(step_id: str) -> str:
        if step_id in step_records:
            return str(step_records[step_id].get("experiment_id", ""))
        for row in resolved["attribution"]:
            if row.get("step_id") == step_id and row.get("experiment_id"):
                return str(row["experiment_id"])
        return ""
    admitted_ids = [step["step_id"] for step in resolved["admitted"]]
    clean_audit = audit_processed_step_ids(resolved, admitted_ids)

    canceled_id = manifest["scenarios"]["canceled_step_ids"][0]
    canceled_audit = audit_processed_step_ids(resolved, admitted_ids + [canceled_id])
    canceled_root = next(
        (item for item in canceled_audit["root_causes"] if item["step_id"] == canceled_id),
        None,
    )
    canceled_detected = bool(
        not canceled_audit["passed"] and canceled_root and canceled_root["fault_class"] == "canceled_step_misincluded"
    )

    retx_id = manifest["scenarios"]["post_cancel_retransmitted_step_ids"][0]
    retx_audit = audit_processed_step_ids(resolved, admitted_ids + [retx_id])
    retx_root = next(
        (item for item in retx_audit["root_causes"] if item["step_id"] == retx_id),
        None,
    )
    retx_detected = bool(
        not retx_audit["passed"]
        and retx_root
        and retx_root["fault_class"] == "post_cancel_retransmit_duplicate"
    )

    duplicate_event_rows = [row for row in resolved["attribution"] if row["resolution"] == "duplicate_delivery_suppressed"]
    revoked_rows = [row for row in resolved["attribution"] if row["resolution"] == "canceled_delivery_revoked"]
    return {
        "schema": "spacecraft-attribution-diagnosis/v1",
        "clean_resolution_passed": clean_audit["passed"],
        "counts": resolved["counts"],
        "canceled_step_fault": {
            "step_id": canceled_id,
            "manifest_experiment": experiment_for_step(canceled_id),
            "audit": canceled_audit,
            "root_cause": canceled_root,
            "detected": canceled_detected,
        },
        "post_cancel_retransmit_duplicate_fault": {
            "step_id": retx_id,
            "manifest_experiment": next(
                group["experiment_id"]
                for group in manifest["scenarios"]["canceled_delivery_groups"]
                if retx_id in group["step_ids"]
            ),
            "audit": retx_audit,
            "root_cause": retx_root,
            "detected": retx_detected,
        },
        "credential_readback": {
            "duplicate_suppressed_events": len(duplicate_event_rows),
            "revoked_delivery_events": len(revoked_rows),
            "quota_credentials": len(resolved["quota_ledger"]),
            "cross_readable": bool(clean_audit["passed"] and resolved["quota_ledger"]),
        },
        "all_attribution_faults_detected": bool(clean_audit["passed"] and canceled_detected and retx_detected),
    }


def build_fault_corpus(root: str | Path) -> Path:
    path = Path(root)
    generate_boundary_corpus(path, "mixed_boundary_tail")
    return path
