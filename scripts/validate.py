#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.engine import process_run  # noqa: E402
from app.parsing import load_paths  # noqa: E402
from app.reporting import write_result_files  # noqa: E402
from app.storage import connect, create_run, init_db, segment_summaries  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end acceptance checks.")
    parser.add_argument("--requests", type=int, default=100_000)
    parser.add_argument("--replicas", type=int, default=8)
    parser.add_argument("--invalid-artifact", action="store_true")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    work = ROOT / f".validation-{os.getpid()}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    sample = work / "sample"
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "generate_sample.py"),
            "--out",
            str(sample),
            "--requests",
            str(args.requests),
            "--replicas",
            str(args.replicas),
            *(["--invalid-artifact"] if args.invalid_artifact else []),
        ],
        check=True,
    )
    inputs = load_paths({
        "replicas.json": str(sample / "replicas.json"),
        "artifacts.json": str(sample / "artifacts.json"),
        "requests.ndjson": str(sample / "requests.ndjson"),
        "events.ndjson": str(sample / "events.ndjson"),
    })
    db_path = work / "inspection.db"
    result_dir = work / "run"
    result_dir.mkdir()
    init_db(db_path)
    run_id = "validation"
    conn = connect(db_path)
    try:
        create_run(conn, run_id, len(inputs.requests), str(result_dir), inputs.warnings)
    finally:
        conn.close()
    metrics = process_run(db_path, result_dir, run_id, inputs, batch_size=2000)
    summary = write_result_files(db_path, run_id, result_dir)
    conn = connect(db_path)
    try:
        segments = segment_summaries(conn, run_id)
    finally:
        conn.close()

    assertions = {
        "all_requests_have_one_outcome": (
            metrics["duplicate_assignment_count"] == 0
            and metrics["missing_outcome_count"] == 0
        ),
        "vram_within_budget": metrics["vram_over_budget_replica_moments"] == 0,
        "activation_within_1_5s": metrics["activation_sla_all_met"],
        "no_unready_or_exited_assignment": (
            metrics["assignment_before_ready_count"] == 0
            and metrics["assignment_after_exit_count"] == 0
        ),
        "all_divergence_listed": metrics["unlisted_version_divergence_count"] == 0,
        "invalid_artifact_never_served": metrics["invalid_artifact_served_request_count"] == 0,
        "segment_flags_match_list": metrics["segment_consistency_mismatch_count"] == 0,
        "queue_deadline_contract": metrics["queue_deadline_constraint_met"],
        "memory_time_700_400_or_1024_240": (
            metrics["memory_700_time_400_met"] or metrics["memory_1024_time_240_met"]
        ),
        "segment_counts_sum_to_requests": sum(
            segment["total_fragments"] for segment in segments
        ) == len(inputs.requests),
    }
    print(json.dumps({
        "metrics": {
            key: metrics[key]
            for key in (
                "request_count", "concluded_count", "failed_count",
                "duplicate_assignment_count", "missing_outcome_count",
                "inconsistent_count", "activation_sla_met_count",
                "activation_sla_checked_count", "activation_sla_max_gap_s",
                "vram_over_budget_replica_moments", "p95_queue_wait_swap_window_s",
                "swap_window_deadline_miss_ratio", "peak_rss_mib", "end_to_end_s",
            )
        },
        "assertions": assertions,
        "result_files": summary["files"],
    }, ensure_ascii=False, indent=2))
    failed = [name for name, passed in assertions.items() if not passed]
    if failed:
        raise SystemExit("failed assertions: " + ", ".join(failed))
    if not args.keep:
        shutil.rmtree(work)


if __name__ == "__main__":
    main()
