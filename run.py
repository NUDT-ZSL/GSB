#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from gsb_scheduler.kernel import load_latest_snapshot
from gsb_scheduler.runner import run_kernel
from gsb_scheduler.snapshot_diff import diff_snapshots
from gsb_scheduler.util import read_json, write_json
from gsb_scheduler.views import build_views, filter_views


DEFAULT_SEED = 20261205


def _default_out(seed: int) -> str:
    return f"artifacts/seed-{seed}"


def _resolve_out(args: argparse.Namespace) -> Path:
    return Path(args.out or _default_out(args.seed))


def _print_summary(manifest: dict[str, Any], out: Path) -> None:
    print(
        json.dumps(
            {
                "output_dir": str(out),
                "seed": manifest["seed"],
                "events_processed": f"{manifest['events_processed']}/{manifest['events_total']}",
                "run_status": manifest["run_status"],
                "last_logical_time": manifest["last_logical_time"],
                "final_status_counts": manifest["final_status_counts"],
                "open_diagnostics": manifest["open_diagnostics"],
                "preemption_count": manifest["preemption_count"],
                "migration_count": manifest["migration_count"],
                "acceptance": manifest["acceptance"],
                "artifacts": manifest["outputs"],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


def command_run(args: argparse.Namespace) -> int:
    out = _resolve_out(args)
    manifest = run_kernel(
        seed=args.seed,
        out_dir=out,
        resume=args.resume,
        max_events=args.max_events,
    )
    _print_summary(manifest, out)
    return 0


def command_view(args: argparse.Namespace) -> int:
    out = _resolve_out(args)
    snapshot_path = out / "latest_snapshot.json"
    if not snapshot_path.exists():
        latest = load_latest_snapshot(out / "snapshots")
        if latest is None:
            raise SystemExit(f"no snapshot found under {out}")
        snapshot = latest
    else:
        snapshot = read_json(snapshot_path)
    views = build_views(snapshot)
    try:
        filtered = filter_views(views, job_id=args.job_id, node_id=args.node_id)
    except KeyError as error:
        raise SystemExit(str(error)) from error
    if args.json_out:
        write_json(args.json_out, filtered)
    print(json.dumps(filtered, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


def command_diff(args: argparse.Namespace) -> int:
    out = _resolve_out(args)
    if args.before and args.after:
        before_path = Path(args.before)
        after_path = Path(args.after)
    else:
        states = sorted((out / "snapshots").glob("state_*.json"))
        if len(states) < 2:
            raise SystemExit(f"need at least two snapshots under {out / 'snapshots'}")
        before_path, after_path = states[-2], states[-1]
    before = read_json(before_path)
    after = read_json(after_path)
    result = diff_snapshots(before, after)
    if args.json_out:
        write_json(args.json_out, result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


def command_verify(args: argparse.Namespace) -> int:
    out = _resolve_out(args)
    local_full_path = out / "local_vs_full.json"
    reference_path = out / "reference_verification.json"
    if not local_full_path.exists() or not reference_path.exists():
        raise SystemExit("run the kernel first so verification artifacts exist")
    local_full = read_json(local_full_path)
    reference = read_json(reference_path)
    result = {
        "seed": local_full["seed"],
        "local_vs_full_all_identical": local_full["all_identical"],
        "reference_scorer_identical": reference["identical"],
        "reference_jobs_checked": reference["jobs_checked"],
        "first_local_divergence": next(
            (
                record["first_divergence"]
                for record in local_full["verification_history"]
                if not record["identical"]
            ),
            None,
        ),
        "reference_estimate_mismatch_count": len(reference["estimate_mismatches"]),
        "reference_score_mismatch_count": len(reference["score_mismatches"]),
        "reference_ranking_mismatch_count": len(reference["ranking_mismatches"]),
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if all(
        (
            result["local_vs_full_all_identical"],
            result["reference_scorer_identical"],
        )
    ) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic shared scientific-computing scheduler kernel"
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=("run", "view", "diff", "verify"),
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", help="artifact directory")
    parser.add_argument("--resume", action="store_true", help="resume from latest snapshot")
    parser.add_argument(
        "--max-events",
        type=int,
        default=None,
        help="stop after N events (useful for interruption/resume tests)",
    )
    parser.add_argument("--job-id", help="view filter by job id")
    parser.add_argument("--node-id", help="view filter by node id")
    parser.add_argument("--before", help="before snapshot path for diff")
    parser.add_argument("--after", help="after snapshot path for diff")
    parser.add_argument("--json-out", help="write view/diff command output to a file")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return command_run(args)
    if args.command == "view":
        return command_view(args)
    if args.command == "diff":
        return command_diff(args)
    if args.command == "verify":
        return command_verify(args)
    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
