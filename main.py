#!/usr/bin/env python3
"""Command-line entry point for the deterministic edge scheduling kernel."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from edge_scheduler.engine import Engine
from edge_scheduler.report import build_report
from edge_scheduler.scenario import DEFAULT_HORIZON, DEFAULT_SEED, generate_scenario
from edge_scheduler.validation import validate_jobs

CHECKPOINT_FORMAT = "edge-scheduler-checkpoint-v1"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(
            payload,
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        handle.write("\n")
    os.replace(temporary, path)


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise TypeError("state file root must be a JSON object")
    return payload


def _make_checkpoint(adaptive: Engine, baseline: Engine) -> dict[str, Any]:
    if abs(adaptive.time - baseline.time) > 1e-9:
        raise RuntimeError("adaptive and baseline clocks diverged")
    return {
        "format": CHECKPOINT_FORMAT,
        "checkpoint_time": adaptive.time,
        "scenario": adaptive.scenario,
        "adaptive": adaptive.to_state(),
        "baseline": baseline.to_state(),
    }


def _load_engines(path: Path) -> tuple[Engine, Engine, dict[str, Any]]:
    checkpoint = _read_json(path)
    if checkpoint.get("format") != CHECKPOINT_FORMAT:
        raise ValueError("unsupported checkpoint format")
    adaptive_state = checkpoint.get("adaptive", {})
    baseline_state = checkpoint.get("baseline", {})
    if adaptive_state.get("scenario") != baseline_state.get("scenario"):
        raise ValueError("checkpoint engines refer to different scenarios")
    adaptive = Engine.from_state(adaptive_state)
    baseline = Engine.from_state(baseline_state)
    if adaptive.scenario != checkpoint.get("scenario"):
        raise ValueError("checkpoint scenario copy is inconsistent")
    return adaptive, baseline, checkpoint


def _new_engines(
    seed: int,
    horizon: int,
) -> tuple[Engine, Engine, dict[str, Any]]:
    scenario = generate_scenario(seed=seed, horizon_ticks=horizon)
    validation = validate_jobs(scenario["jobs"], scenario["nodes"])
    adaptive = Engine(scenario, policy="adaptive", validation=validation)
    baseline = Engine(scenario, policy="round_robin", validation=validation)
    return adaptive, baseline, scenario


def _compare_resume(
    canonical: Engine,
    resumed: Engine,
) -> dict[str, Any]:
    finish_mismatches = []
    left = canonical.job_finishes()
    right = resumed.job_finishes()
    for job_id in sorted(set(left) | set(right)):
        if left.get(job_id) != right.get(job_id):
            finish_mismatches.append(
                {
                    "job_id": job_id,
                    "uninterrupted": left.get(job_id),
                    "resumed": right.get(job_id),
                }
            )
    trace_mismatches = []
    max_trace = max(len(canonical.allocation_trace), len(resumed.allocation_trace))
    for index in range(max_trace):
        left_trace = (
            canonical.allocation_trace[index]
            if index < len(canonical.allocation_trace)
            else None
        )
        right_trace = (
            resumed.allocation_trace[index]
            if index < len(resumed.allocation_trace)
            else None
        )
        if left_trace != right_trace:
            trace_mismatches.append(
                {
                    "trace_index": index,
                    "tick": (
                        left_trace.get("tick") if isinstance(left_trace, dict) else None
                    ),
                }
            )
    return {
        "same_job_finishes": not finish_mismatches,
        "same_allocation_trace": not trace_mismatches,
        "finish_mismatches": finish_mismatches,
        "allocation_trace_mismatches": trace_mismatches,
        "same_reschedule_trace": (
            canonical.reschedule_events == resumed.reschedule_events
        ),
        "same_diagnostics": canonical.diagnostics == resumed.diagnostics,
    }


def _run_resume_verification(
    seed: int,
    horizon: int,
    checkpoint_tick: int,
    canonical_adaptive: Engine,
    canonical_baseline: Engine,
) -> dict[str, Any]:
    verification_adaptive, verification_baseline, _ = _new_engines(seed, horizon)
    verification_adaptive.run_until(checkpoint_tick)
    verification_baseline.run_until(checkpoint_tick)
    resumed_adaptive = Engine.from_state(verification_adaptive.to_state())
    resumed_baseline = Engine.from_state(verification_baseline.to_state())
    resumed_adaptive.run_until(horizon)
    resumed_baseline.run_until(horizon)
    adaptive_comparison = _compare_resume(canonical_adaptive, resumed_adaptive)
    baseline_comparison = _compare_resume(canonical_baseline, resumed_baseline)
    passed = all(
        comparison[key]
        for comparison in (adaptive_comparison, baseline_comparison)
        for key in (
            "same_job_finishes",
            "same_allocation_trace",
            "same_reschedule_trace",
            "same_diagnostics",
        )
    )
    return {
        "checkpoint_time": checkpoint_tick,
        "verification_passed": passed,
        "adaptive": adaptive_comparison,
        "baseline": baseline_comparison,
    }


def _summary(report: dict[str, Any], state_path: Path, report_path: Path) -> str:
    validation = report["validation"]
    runtime = report["runtime"]["adaptive"]
    summary = report["comparison"]["summary"]
    lines = [
        (
            f"valid={validation['valid_job_count']} "
            f"invalid={validation['invalid_job_count']} "
            f"reschedules={len(runtime['reschedule_events'])} "
            f"diagnostics={len(runtime['diagnostics'])}"
        ),
        (
            f"adaptive completed={summary['adaptive_completed_jobs']}/"
            f"{summary['jobs_compared']} deadline_met="
            f"{summary['adaptive_deadline_met_jobs']}; "
            f"round_robin completed={summary['baseline_completed_jobs']}/"
            f"{summary['jobs_compared']} deadline_met="
            f"{summary['baseline_deadline_met_jobs']}"
        ),
        (
            f"tail adaptive={summary['adaptive_tail_length_ticks']} "
            f"baseline={summary['baseline_tail_length_ticks']} "
            f"reduction={summary['tail_length_reduction_ticks']} ticks; "
            f"manual_review={summary['manual_review_job_count']}"
        ),
        f"state={state_path}",
        f"report={report_path}",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Generate a fixed-seed edge query stream, run explainable adaptive "
            "scheduling, compare against static round-robin, and persist state."
        )
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"fixed scenario seed (default: {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--ticks",
        "--horizon-ticks",
        dest="ticks",
        type=int,
        default=None,
        help=f"logical simulation horizon (default: {DEFAULT_HORIZON})",
    )
    parser.add_argument(
        "--stop-at",
        type=float,
        default=None,
        help="save a resumable checkpoint at this logical tick instead of finishing",
    )
    parser.add_argument(
        "--resume",
        type=Path,
        default=None,
        help="resume both adaptive and baseline engines from a state file",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts"),
        help="artifact directory (default: artifacts)",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="checkpoint path (default: <output-dir>/state.json)",
    )
    parser.add_argument(
        "--report-file",
        type=Path,
        default=None,
        help="report path (default: <output-dir>/scheduling_report.json)",
    )
    parser.add_argument(
        "--verify-resume",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="verify checkpoint continuation against the uninterrupted run",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the human-readable terminal summary",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    output_dir: Path = args.output_dir
    state_path: Path = args.state_file or output_dir / "state.json"
    report_path: Path = args.report_file or output_dir / "scheduling_report.json"

    try:
        resumed_from_checkpoint = args.resume is not None
        if resumed_from_checkpoint:
            adaptive, baseline, _checkpoint = _load_engines(args.resume)
            horizon = int(adaptive.horizon)
            if args.ticks is not None and int(args.ticks) != horizon:
                raise ValueError(
                    "--ticks cannot change the horizon of a resumed checkpoint"
                )
            if adaptive.time > horizon + 1e-9:
                raise ValueError("checkpoint time exceeds horizon")
        else:
            horizon = DEFAULT_HORIZON if args.ticks is None else int(args.ticks)
            adaptive, baseline, _ = _new_engines(args.seed, horizon)

        target = horizon if args.stop_at is None else float(args.stop_at)
        if target < adaptive.time - 1e-9:
            raise ValueError("--stop-at cannot be earlier than the current time")
        if target > horizon + 1e-9:
            raise ValueError("--stop-at cannot exceed the horizon")

        adaptive.run_until(target)
        baseline.run_until(target)
        state_payload = _make_checkpoint(adaptive, baseline)
        _write_json(state_path, state_payload)

        verification = None
        if (
            args.verify_resume
            and not resumed_from_checkpoint
            and target >= horizon - 1e-9
            and horizon >= 2
        ):
            verification = _run_resume_verification(
                args.seed,
                horizon,
                max(0, horizon // 3),
                adaptive,
                baseline,
            )
            _write_json(output_dir / "resume_verification.json", verification)

        report = build_report(
            adaptive,
            baseline,
            checkpoint_time=adaptive.time,
        )
        _write_json(report_path, report)

        if not args.quiet:
            print(_summary(report, state_path, report_path))
            if verification is not None:
                print(
                    "resume_verification="
                    + ("passed" if verification["verification_passed"] else "FAILED")
                )
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
