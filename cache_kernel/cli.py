"""Command-line interface for the deterministic cache adjudication kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .acceptance import AcceptanceFailure, run_acceptance
from .generator import DEFAULT_SEED, generate_dataset
from .kernel import adjudicate_bundle
from .ledger import query_skipped_test, query_target_history, save_run
from .util import read_json


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _default_dataset(seed: int) -> Path:
    return Path("data") / f"seed-{seed}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m cache_kernel.cli",
        description="Deterministic source-impact, cache-key and test-skip adjudication kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate fixed-seed sample inputs")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--output", default=None, help="output directory (default: data/seed-<seed>)")

    adjudicate = subparsers.add_parser("adjudicate", help="adjudicate one scenario input.json")
    adjudicate.add_argument("--input", required=True)
    adjudicate.add_argument("--runs-root", default="runs")
    adjudicate.add_argument("--ledger-root", default="ledger")
    adjudicate.add_argument("--save", action=argparse.BooleanOptionalAction, default=True)

    verify = subparsers.add_parser("verify", help="run generator-truth and independent-key acceptance")
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.add_argument("--data-root", default="data")
    verify.add_argument("--runs-root", default="runs")
    verify.add_argument("--ledger-root", default="ledger")

    demo = subparsers.add_parser("demo", help="generate default seed, adjudicate all scenarios and verify")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--data-root", default="data")
    demo.add_argument("--runs-root", default="runs")
    demo.add_argument("--ledger-root", default="ledger")

    target_query = subparsers.add_parser("ledger-target", help="query cross-commit target history")
    target_query.add_argument("--ledger-root", default="ledger")
    target_query.add_argument("--seed", type=int, required=True)
    target_query.add_argument("--target", required=True)

    test_query = subparsers.add_parser("ledger-test", help="query skipped-test evidence")
    test_query.add_argument("--ledger-root", default="ledger")
    test_query.add_argument("--test-id", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        output = Path(args.output) if args.output else _default_dataset(args.seed)
        manifest = generate_dataset(output, args.seed)
        _print_json({
            "ok": True,
            "manifest": str(output / "manifest.json"),
            "scenario_count": manifest["scenario_count"],
            "scenarios": [item["scenario_id"] for item in manifest["scenarios"]],
        })
        return 0

    if args.command == "adjudicate":
        bundle = read_json(args.input)
        report = adjudicate_bundle(bundle)
        saved_paths = save_run(
            report, runs_root=args.runs_root, ledger_root=args.ledger_root
        ) if args.save else None
        _print_json({
            "ok": True,
            "run_key": report["run_key"],
            "scenario_id": report["scenario_id"],
            "account": report["account"],
            "saved_paths": {key: str(path) for key, path in saved_paths.items()} if saved_paths else None,
            "review": str(saved_paths["review"]) if saved_paths else None,
            "decision": str(saved_paths["decision"]) if saved_paths else None,
        })
        return 0

    if args.command == "verify":
        dataset_dir = Path(args.data_root) / f"seed-{args.seed}"
        if not (dataset_dir / "manifest.json").exists():
            print(f"dataset not found: {dataset_dir}; run generate first", file=sys.stderr)
            return 2
        try:
            acceptance = run_acceptance(
                dataset_dir, runs_root=args.runs_root, ledger_root=args.ledger_root
            )
        except AcceptanceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        _print_json({
            "ok": True,
            "acceptance_report": str(dataset_dir / "acceptance-report.json"),
            "scenarios": acceptance["scenarios"],
        })
        return 0

    if args.command == "demo":
        dataset_dir = Path(args.data_root) / f"seed-{args.seed}"
        generate_dataset(dataset_dir, args.seed)
        try:
            acceptance = run_acceptance(
                dataset_dir, runs_root=args.runs_root, ledger_root=args.ledger_root
            )
        except AcceptanceFailure as exc:
            print(str(exc), file=sys.stderr)
            return 1
        _print_json({
            "ok": True,
            "dataset": str(dataset_dir),
            "acceptance_report": str(dataset_dir / "acceptance-report.json"),
            "scenarios": acceptance["scenarios"],
        })
        return 0

    if args.command == "ledger-target":
        history = query_target_history(args.ledger_root, args.seed, args.target)
        if history is None:
            print(
                f"no target history for seed={args.seed} target={args.target}",
                file=sys.stderr,
            )
            return 1
        _print_json(history)
        return 0

    if args.command == "ledger-test":
        entries = query_skipped_test(args.ledger_root, args.test_id)
        if not entries:
            print(f"no skipped-test ledger entries for {args.test_id}", file=sys.stderr)
            return 1
        _print_json({"test_id": args.test_id, "entries": entries})
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
