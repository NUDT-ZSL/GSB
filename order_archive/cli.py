"""Command-line interface for sample generation and the archive kernel."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from typing import Any

from .generator import generate_dataset
from .kernel import ArchiveKernel
from .selftest import run_self_test


KNOWN_COMMANDS = {"run", "verify", "inspect", "self-test", "generate", "init"}


def _add_common_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default="sample_data", help="generated input directory")
    parser.add_argument("--state-dir", default="state", help="SQLite state and checkpoint directory")
    parser.add_argument("--archive-dir", default="archive", help="archive collection directory")
    parser.add_argument("--reports-dir", default="reports", help="human-readable report directory")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="order-archive-kernel",
        description=(
            "Deterministic local kernel for online order-table page relocation, "
            "forwarding redirects, commit-order replay, and resumable checkpoints."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="initialize or resume archive execution")
    _add_common_paths(run_parser)
    run_parser.add_argument(
        "--resume",
        action="store_true",
        help="resume from checkpoint when present (also the default behavior)",
    )
    run_parser.add_argument(
        "--fresh",
        action="store_true",
        help="delete the selected state/archive/reports paths before starting",
    )
    run_parser.add_argument(
        "--stop-after-batch",
        type=int,
        default=None,
        help="stop cleanly after this batch and leave a resumable checkpoint",
    )
    run_parser.add_argument(
        "--fault-inject",
        choices=["bounds", "chain", "checkpoint"],
        default=None,
        help="inject a validation failure for diagnostics testing",
    )
    run_parser.add_argument(
        "--fault-batch",
        type=int,
        default=None,
        help="batch at which to inject the fault (default: 2)",
    )

    verify_parser = subparsers.add_parser("verify", help="reread and verify an existing state")
    _add_common_paths(verify_parser)

    inspect_parser = subparsers.add_parser("inspect", help="read committed state without advancing")
    _add_common_paths(inspect_parser)

    init_parser = subparsers.add_parser(
        "init",
        help="initialize the baseline reports and batch-zero checkpoint",
    )
    _add_common_paths(init_parser)
    init_parser.add_argument(
        "--fresh",
        action="store_true",
        help="delete the selected state/archive/reports paths before initializing",
    )

    self_test_parser = subparsers.add_parser(
        "self-test",
        help="run fixed-seed, interrupted-resume, archive, and fault acceptance checks",
    )
    self_test_parser.add_argument("--seed", type=int, default=20261130)
    self_test_parser.add_argument("--work-dir", default=None)
    self_test_parser.add_argument("--report-path", default=None)

    generate_parser = subparsers.add_parser("generate", help="generate fixed-seed sample files")
    generate_parser.add_argument("--out-dir", default="sample_data")
    generate_parser.add_argument("--seed", type=int, default=20261130)
    generate_parser.add_argument("--cutoff-batch", type=int, default=6)
    generate_parser.add_argument("--total-batches", type=int, default=12)
    generate_parser.add_argument("--force", action="store_true")
    return parser


def _safe_remove_path(path: str) -> None:
    absolute = os.path.abspath(path)
    # Refuse to delete the current repository root or a parent of it.
    cwd = os.path.abspath(os.getcwd())
    if absolute == cwd or cwd.startswith(absolute + os.sep):
        raise ValueError(f"refusing to delete unsafe path: {absolute}")
    if os.path.exists(absolute):
        shutil.rmtree(absolute)


def _print_json(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] in {"-h", "--help"}:
        pass
    elif not raw_args or (raw_args[0] not in KNOWN_COMMANDS and not raw_args[0].startswith("-")):
        raw_args.insert(0, "run")
    elif raw_args and raw_args[0].startswith("-"):
        raw_args.insert(0, "run")
    parser = _build_parser()
    args = parser.parse_args(raw_args)
    command = args.command or "run"

    if command == "generate":
        manifest = generate_dataset(
            args.out_dir,
            seed=args.seed,
            total_batches=args.total_batches,
            cutoff_batch=args.cutoff_batch,
            force=args.force,
        )
        _print_json(
            {
                "status": "generated",
                "out_dir": os.path.abspath(args.out_dir),
                "seed": manifest["seed"],
                "counts": manifest["counts"],
                "input_digest": manifest["input_digest"],
                "file_hashes": manifest["file_hashes"],
            }
        )
        return 0

    if command == "self-test":
        report = run_self_test(
            seed=args.seed,
            work_dir=args.work_dir,
            report_path=args.report_path,
        )
        _print_json(
            {
                "status": "ok" if report["ok"] else "failed",
                "summary": report["summary"],
                "failed_checks": report["failed_checks"],
                "report_path": report["report_path"],
                "work_dir": report["work_dir"],
            }
        )
        return 0 if report["ok"] else 1

    auto_generated = False
    if (
        command in {"run", "init"}
        and not os.path.exists(os.path.join(args.data_dir, "manifest.json"))
    ):
        generate_dataset(args.data_dir, seed=20261130, force=False)
        auto_generated = True

    if getattr(args, "fresh", False) and command in {"run", "init"}:
        _safe_remove_path(args.state_dir)
        _safe_remove_path(args.archive_dir)
        _safe_remove_path(args.reports_dir)

    kernel = ArchiveKernel(
        args.data_dir,
        args.state_dir,
        args.archive_dir,
        args.reports_dir,
    )
    try:
        if command == "init":
            created = kernel.initialize()
            checkpoint = kernel.read_checkpoint()
            _print_json(
                {
                    "status": "initialized" if created else "already_initialized",
                    "auto_generated_input": auto_generated,
                    "checkpoint_path": kernel.checkpoint_path,
                    "baseline_report": os.path.join(kernel.reports_dir, "baseline_layout.json"),
                    "plan_report": os.path.join(kernel.reports_dir, "plan.json"),
                    "checkpoint": {
                        "last_completed_batch": checkpoint["last_completed_batch"],
                        "next_pending_page_no": checkpoint["next_pending_page_no"],
                        "last_replayed_seq": checkpoint["last_replayed_seq"],
                        "checkpoint_digest": checkpoint["checkpoint_digest"],
                    },
                }
            )
            return 0
        if command == "inspect":
            result = kernel.inspect()
            _print_json(result)
            return 0
        if command == "verify":
            kernel.initialize()
            result = kernel.verify(write_reports=True)
            _print_json(
                {
                    "ok": result["ok"],
                    "plan_complete": result["plan_complete"],
                    "checkpoint": result["checkpoint"],
                    "comparison": {
                        key: value
                        for key, value in result["comparison"].items()
                        if key not in {"differences", "payment_differences"}
                    },
                    "archive": result["archive"],
                    "accounting": {
                        key: value
                        for key, value in result["accounting"].items()
                        if key != "batches"
                    },
                    "replay": result["replay"],
                    "final_layout": result["final_layout"],
                    "reports_dir": kernel.reports_dir,
                }
            )
            return 0 if result["ok"] else 1

        summary = kernel.run(
            stop_after_batch=args.stop_after_batch,
            fault_inject=args.fault_inject,
            fault_batch=args.fault_batch,
        )
        compact = {
            "status": summary["status"],
            "newly_initialized": summary["newly_initialized"],
            "auto_generated_input": auto_generated,
            "checkpoint": summary["checkpoint"],
            "counts": summary["counts"],
            "error": summary.get("error"),
            "verification": (
                {
                    "ok": summary["verification"]["ok"],
                    "unexplained_difference_count": summary["verification"]["comparison"][
                        "unexplained_difference_count"
                    ],
                    "archive_findable": summary["verification"]["archive"][
                        "all_archived_findable"
                    ],
                    "actual_reclaim_pages": summary["verification"]["accounting"][
                        "actual_reclaim_pages"
                    ],
                    "replay": summary["verification"]["replay"],
                    "final_layout": summary["verification"]["final_layout"],
                }
                if summary.get("verification")
                else None
            ),
            "reports_dir": kernel.reports_dir,
            "checkpoint_path": kernel.checkpoint_path,
        }
        _print_json(compact)
        if summary["status"] == "failed":
            return 2
        if summary["status"] == "verification_failed":
            return 1
        return 0
    finally:
        kernel.close()
