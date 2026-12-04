"""Command-line interface for generation, scheduling, resume and acceptance."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import DEFAULT_SEED
from .acceptance import run_acceptance
from .app import resume_with_sqlite, run_with_sqlite
from .config import ACCEPTANCE_DIR, DATA_ROOT, DEFAULT_DATA_DIR, DEFAULT_DB_PATH
from .generator import materialize_dataset
from .normalization import load_bundle, load_json
from .report import write_json


def _add_common_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", type=Path, default=DEFAULT_DATA_DIR, help="Generated dataset directory")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="SQLite accounting database")
    parser.add_argument("--out-dir", type=Path, default=Path("outputs") / "default", help="Report output directory")
    parser.add_argument("--run-id", type=str, default=None, help="Stable run identifier")
    parser.add_argument("--max-rounds", type=int, default=None, help="Stop after N committed rounds")
    fault = parser.add_mutually_exclusive_group()
    fault.add_argument("--kill-after-round", type=int, default=None, help="SIGKILL after committing round N")
    fault.add_argument("--crash-before-round", type=int, default=None, help="Exit before committing logical round t")


def _bundle_with_seed(input_dir: Path, seed: int) -> dict[str, Any]:
    bundle = load_bundle(input_dir)
    config_path = Path(input_dir) / "generator_config.json"
    if config_path.exists():
        config = load_json(config_path)
        bundle["seed"] = int(config.get("seed", seed))
    else:
        bundle["seed"] = seed
    return bundle


def cmd_generate(args: argparse.Namespace) -> int:
    paths = materialize_dataset(args.output, args.seed)
    print(json.dumps({"generated": True, "seed": args.seed, "paths": {k: str(v) for k, v in paths.items()}}, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    bundle = _bundle_with_seed(args.input, args.seed)
    run_id = args.run_id or f"run-{Path(args.input).name}"
    fault = None
    if args.kill_after_round is not None:
        fault = ("kill_after_round", args.kill_after_round)
    if args.crash_before_round is not None:
        fault = ("crash_before_commit", args.crash_before_round)

    outcome = run_with_sqlite(
        bundle,
        args.db,
        run_id=run_id,
        out_dir=args.out_dir,
        max_rounds=args.max_rounds,
        fault=fault,
    )
    result = outcome["result"]
    print(
        json.dumps(
            {
                "run_id": run_id,
                "db": outcome["db_path"],
                "finished": result["meta"]["all_completed"],
                "committed_rounds": result["meta"]["committed_rounds"],
                "summary": result["summary"],
                "outputs": outcome["output_paths"],
                "table_counts": outcome["table_counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    outcome = resume_with_sqlite(args.db, out_dir=args.out_dir, max_rounds=args.max_rounds)
    result = outcome["result"]
    print(
        json.dumps(
            {
                "run_id": outcome["run_id"],
                "db": outcome["db_path"],
                "finished": result["meta"]["all_completed"],
                "committed_rounds": result["meta"]["committed_rounds"],
                "summary": result["summary"],
                "outputs": outcome["output_paths"],
                "table_counts": outcome["table_counts"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    report = run_acceptance(args.workdir, args.seed)
    print(
        json.dumps(
            {
                "ok": report["ok"],
                "total_checks": report["total_checks"],
                "passed_checks": report["passed_checks"],
                "failed_checks": report["failed_checks"],
                "report": str(Path(args.workdir) / "acceptance_report.json"),
                "markdown": str(Path(args.workdir) / "acceptance_report.md"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["ok"] else 1


def cmd_all(args: argparse.Namespace) -> int:
    materialize_dataset(DATA_ROOT, args.seed)
    bundle = _bundle_with_seed(DEFAULT_DATA_DIR, args.seed)
    outcome = run_with_sqlite(
        bundle,
        DEFAULT_DB_PATH,
        run_id="run-default",
        out_dir=Path("outputs") / "default",
    )
    print(f"Default run finished: {outcome['result']['summary']}")
    report = run_acceptance(ACCEPTANCE_DIR, args.seed)
    pointer = {
        "status": "PASS" if report["ok"] else "FAIL",
        "seed": args.seed,
        "default_run_summary": outcome["result"]["summary"],
        "acceptance": {
            "ok": report["ok"],
            "total_checks": report["total_checks"],
            "passed_checks": report["passed_checks"],
            "failed_checks": report["failed_checks"],
            "report_json": str(ACCEPTANCE_DIR / "acceptance_report.json"),
            "report_markdown": str(ACCEPTANCE_DIR / "acceptance_report.md"),
        },
        "paths": {
            "generated_manifest": str(DATA_ROOT / "manifest.json"),
            "default_database": str(DEFAULT_DB_PATH),
            "default_result": "outputs/default/result.json",
            "default_report": "outputs/default/schedule_report.md",
            "unit_tests": "python3 -m unittest discover -s tests -v",
        },
    }
    write_json(Path("artifacts") / "result.json", pointer)
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gpu-dispatch",
        description="Local deterministic GPU detection-request scheduling kernel",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Fixed generator seed")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Materialize fixed-seed samples")
    generate.add_argument("--output", type=Path, default=DATA_ROOT, help="Data root directory")
    generate.set_defaults(func=cmd_generate)

    run = subparsers.add_parser("run", help="Generate-independent dataset run with SQLite accounting")
    _add_common_run_arguments(run)
    run.set_defaults(func=cmd_run)

    resume = subparsers.add_parser("resume", help="Resume the latest committed SQLite run")
    resume.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    resume.add_argument("--out-dir", type=Path, default=Path("outputs") / "resumed")
    resume.add_argument("--max-rounds", type=int, default=None)
    resume.set_defaults(func=cmd_resume)

    acceptance = subparsers.add_parser("acceptance", help="Run anchored and resume acceptance checks")
    acceptance.add_argument("--workdir", type=Path, default=ACCEPTANCE_DIR)
    acceptance.set_defaults(func=cmd_acceptance)

    all_command = subparsers.add_parser("all", help="Generate, run default sample and execute acceptance")
    all_command.set_defaults(func=cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
