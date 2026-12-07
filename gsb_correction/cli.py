"""Command-line interface for the correction service."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from .decoding import verify_manual_acceptance
from .generator import DEFAULT_PAGE_COUNT, DEFAULT_SEED, generate_sample, write_json
from .residency import ResidencyError, build_residency_plan
from .service import CorrectionService, InjectedFailure
from .store import StateStore


def _emit(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _read_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def command_generate(args: argparse.Namespace) -> int:
    result = generate_sample(
        seed=args.seed, out_dir=args.out_dir, page_count=args.pages
    )
    _emit({"status": "ok", **result})
    return 0


def command_residency(args: argparse.Namespace) -> int:
    models = _read_json(args.models)
    _emit({"status": "ok", "residency": build_residency_plan(models)})
    return 0


def command_run(args: argparse.Namespace) -> int:
    batch = _read_json(args.batch)
    models = _read_json(args.models)
    db_path = Path(args.db)
    service = CorrectionService(batch, models, db_path)
    try:
        try:
            report = service.run(fault_after_records=args.fault_after_records)
        except InjectedFailure as exc:
            partial_report = service.build_report()
            if args.report:
                write_json(Path(args.report), partial_report)
            _emit(
                {
                    "status": "interrupted",
                    "exit_code": 75,
                    "failure": {
                        "page_order": exc.page_order,
                        "position": exc.position,
                        "records_committed": exc.records_committed,
                    },
                    "progress": partial_report["progress"],
                    "report_path": (
                        str(Path(args.report).resolve()) if args.report else None
                    ),
                }
            )
            return 75
        if args.report:
            write_json(Path(args.report), report)
            _emit(
                {
                    "status": "ok",
                    "complete": report["complete"],
                    "report_path": str(Path(args.report).resolve()),
                    "progress": report["progress"],
                    "truth_check": report["truth_check"],
                    "page_sequence_check": report["page_sequence_check"],
                }
            )
        else:
            _emit(report)
        return 0
    finally:
        service.close()


def command_status(args: argparse.Namespace) -> int:
    store = StateStore(args.db)
    try:
        batch_ids = store.list_batch_ids()
        if not batch_ids:
            raise ValueError("state database contains no batches")
        batch_id = args.batch_id or batch_ids[-1]
        meta = store.get_meta(batch_id)
        progress = store.get_progress(batch_id)
        _emit(
            {
                "status": "ok",
                "batch_id": batch_id,
                "volume_id": meta["volume_id"],
                "current_pair": {
                    "draft_version": meta["current_draft_version"],
                    "target_version": meta["current_target_version"],
                },
                "progress": progress,
                "switch_ledger": store.switch_ledger(batch_id),
            }
        )
        return 0
    finally:
        store.close()


def command_check_acceptance(args: argparse.Namespace) -> int:
    result = verify_manual_acceptance(args.threshold)
    _emit({"status": "ok" if result["passed"] else "failed", **result})
    return 0 if result["passed"] else 1


def command_verify(args: argparse.Namespace) -> int:
    batch = _read_json(args.batch)
    models = _read_json(args.models)
    manual = verify_manual_acceptance(
        float(models.get("acceptance_threshold", 0.08))
    )
    with tempfile.TemporaryDirectory(prefix="gsb-verify-") as temp_dir:
        root = Path(temp_dir)
        with CorrectionService(batch, models, root / "first.sqlite3") as first:
            first_report = first.run()
        with CorrectionService(batch, models, root / "first.sqlite3") as repeated:
            repeated_report = repeated.run()
        with CorrectionService(batch, models, root / "fresh.sqlite3") as fresh:
            fresh_report = fresh.run()

    truth_keys = (
        "page_order_match",
        "status_match",
        "corrected_text_match",
        "processed_pages_match",
        "unprocessed_pages_match",
        "aborted_pages_match",
        "skipped_pages_match",
    )
    truth_ok = all(bool(first_report["truth_check"].get(key)) for key in truth_keys)
    sequence_ok = bool(
        first_report["page_sequence_check"]["page_order_contiguous"]
        and first_report["page_sequence_check"]["no_cross_version_mixing"]
    )
    repeat_identical = _canonical(first_report) == _canonical(repeated_report)
    fresh_identical = _canonical(first_report) == _canonical(fresh_report)
    passed = bool(manual["passed"] and truth_ok and sequence_ok and repeat_identical and fresh_identical)
    summary = {
        "status": "ok" if passed else "failed",
        "passed": passed,
        "manual_acceptance": manual,
        "truth_check": first_report["truth_check"],
        "page_sequence_check": first_report["page_sequence_check"],
        "switch_ledger": first_report["switch_ledger"],
        "version_segments": first_report["version_segments"],
        "repeat_run_identical": repeat_identical,
        "fresh_run_identical": fresh_identical,
        "progress": first_report["progress"],
    }
    _emit(summary)
    return 0 if passed else 1


def command_demo(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    generated = generate_sample(
        seed=args.seed, out_dir=out_dir, page_count=args.pages
    )
    batch = _read_json(generated["batch_path"])
    models = _read_json(generated["models_path"])
    report_path = out_dir / "report.json"
    db_path = out_dir / "state.sqlite3"
    with CorrectionService(batch, models, db_path) as service:
        report = service.run()
    write_json(report_path, report)
    _emit(
        {
            "status": "ok",
            "batch_path": generated["batch_path"],
            "models_path": generated["models_path"],
            "db_path": str(db_path.resolve()),
            "report_path": str(report_path.resolve()),
            "complete": report["complete"],
            "progress": report["progress"],
            "truth_check": report["truth_check"],
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gsb-correction",
        description="Deterministic page-wise speculative text correction service",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a fixed-seed batch and models")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--pages", type=int, default=DEFAULT_PAGE_COUNT)
    generate.add_argument("--out-dir", default="samples")
    generate.set_defaults(func=command_generate)

    residency = subparsers.add_parser("residency", help="enumerate resident version pairs")
    residency.add_argument("--models", required=True)
    residency.set_defaults(func=command_residency)

    run = subparsers.add_parser("run", help="run or resume correction")
    run.add_argument("--batch", required=True)
    run.add_argument("--models", required=True)
    run.add_argument("--db", required=True)
    run.add_argument("--report")
    run.add_argument(
        "--fault-after-records",
        type=int,
        default=0,
        help="test hook: commit N records, then stop for restart verification",
    )
    run.set_defaults(func=command_run)

    status = subparsers.add_parser("status", help="read persisted progress and resident versions")
    status.add_argument("--db", required=True)
    status.add_argument("--batch-id")
    status.set_defaults(func=command_status)

    acceptance = subparsers.add_parser(
        "check-acceptance", help="check hand-built exact/near/far positions"
    )
    acceptance.add_argument("--threshold", type=float, default=0.08)
    acceptance.set_defaults(func=command_check_acceptance)

    verify = subparsers.add_parser(
        "verify", help="verify truth, page fences, and fixed-seed replay"
    )
    verify.add_argument("--batch", required=True)
    verify.add_argument("--models", required=True)
    verify.set_defaults(func=command_verify)

    demo = subparsers.add_parser("demo", help="generate, run, and write a report")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--pages", type=int, default=DEFAULT_PAGE_COUNT)
    demo.add_argument("--out-dir", default="demo")
    demo.set_defaults(func=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    func: Callable[[argparse.Namespace], int] = args.func
    try:
        return func(args)
    except (ResidencyError, ValueError, KeyError, FileNotFoundError) as exc:
        print(
            json.dumps(
                {"status": "error", "error_type": type(exc).__name__, "message": str(exc)},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2
    except sqlite3.Error as exc:
        print(
            json.dumps(
                {"status": "error", "error_type": "sqlite3.Error", "message": str(exc)},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

