"""End-to-end pipeline orchestration for CLI and automated checks."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analyzer import AnalysisOptions, analyze_dataset, write_analysis_outputs
from .io_utils import parse_cli_datetime, utc_stamp, write_json
from .loader import load_inputs
from .persistence import ReviewStore
from .truth import check_truth


def build_summary(
    result: dict[str, Any],
    truth_check: dict[str, Any] | None,
    persistence_info: dict[str, Any] | None,
    output_dir: str | Path,
) -> dict[str, Any]:
    decision_table = [
        {
            "release_id": decision["release_id"],
            "batch_id": decision["batch_id"],
            "batch_seq": decision.get("batch_seq"),
            "decision": decision["decision"],
            "decision_label_zh": decision["decision_label_zh"],
            "decision_code": decision["decision_code"],
            "gate_status": decision["gate_status"],
            "alert_ids": decision["evidence"]["alert_ids"],
            "established_chain_ids": decision["evidence"]["established_chain_ids"],
            "probe_failure_sequences": decision["evidence"]["probe_failure_sequences"],
        }
        for decision in result["batch_decisions"]
    ]
    first_gate_diff = result["consistency"].get("first_gate_failure_alert_difference")
    return {
        "service_id": result["service_id"],
        "output_dir": str(Path(output_dir)),
        "counts": result["counts"],
        "decision_table": decision_table,
        "consistency_summary": result["consistency"]["summary"],
        "first_gate_failure_difference": (
            {
                "batch_seq": first_gate_diff.get("batch_seq"),
                "batch_id": first_gate_diff.get("batch_id"),
                "release_pair": first_gate_diff.get("release_pair"),
                "difference_sources": first_gate_diff.get("difference_sources"),
            }
            if first_gate_diff else None
        ),
        "truth_check_passed": truth_check["passed"] if truth_check else None,
        "truth_check_total": truth_check["total_checks"] if truth_check else None,
        "truth_check_passed_count": truth_check["passed_checks"] if truth_check else None,
        "persistence": {
            "store_root": persistence_info["store_root"] if persistence_info else None,
            "run_dir": persistence_info["run_dir"] if persistence_info else None,
            "batch_versions": len(persistence_info["batch_versions"]) if persistence_info else 0,
        }
        if persistence_info else None,
    }


def run_pipeline(
    input_dir: str | Path = "data/sample",
    output_dir: str | Path = "output/latest",
    store_dir: str | Path | None = "review_store",
    *,
    batch_events_path: str | Path | None = None,
    alerts_path: str | Path | None = None,
    mapping_path: str | Path | None = None,
    grace_seconds: float = 30.0,
    causal_window_seconds: float = 120.0,
    service_id: str | None = None,
    release_filter: tuple[str, ...] = (),
    run_id: str | None = None,
    submitted_at: str | datetime | None = None,
    persist: bool = True,
    check_embedded_truth: bool = True,
) -> dict[str, Any]:
    loaded = load_inputs(
        input_dir,
        batch_events_path=batch_events_path,
        alerts_path=alerts_path,
        mapping_path=mapping_path,
    )
    options = AnalysisOptions(
        grace_seconds=grace_seconds,
        causal_window_seconds=causal_window_seconds,
        service_id=service_id,
        release_filter=tuple(release_filter),
    )
    result = analyze_dataset(loaded, options)
    output_path = Path(output_dir)
    output_paths = write_analysis_outputs(result, output_path)

    truth_check = None
    if check_embedded_truth and loaded.truth:
        truth_check = check_truth(result, loaded.truth)
        write_json(output_path / "truth_check.json", truth_check)

    persistence_info = None
    if persist and store_dir:
        if isinstance(submitted_at, datetime):
            submitted_dt = submitted_at
        else:
            submitted_dt = parse_cli_datetime(submitted_at) or datetime.now(timezone.utc)
        effective_run_id = run_id or f"run-{utc_stamp(submitted_dt)}-{os.getpid()}"
        store = ReviewStore(Path(store_dir), result["service_id"])
        persistence_info = store.persist_analysis(
            result,
            run_id=effective_run_id,
            submitted_at=submitted_dt,
            input_paths=loaded.paths,
        )
        write_json(output_path / "persistence.json", persistence_info)

    summary = build_summary(result, truth_check, persistence_info, output_path)
    write_json(output_path / "analysis_summary.json", summary)
    return {
        "loaded": loaded,
        "result": result,
        "truth_check": truth_check,
        "persistence": persistence_info,
        "output_paths": output_paths,
        "summary": summary,
    }
