from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .dataset import load_dataset, validate_dataset
from .errors import SteleCacheError
from .generator import PROFILES, generate_all, generate_dataset
from .io_utils import write_json
from .pipeline import (
    VALIDATION_FILE,
    run_pipeline,
    write_validation_failure,
)
from .verify import verify_dataset_output


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _parse_profiles(value: str) -> tuple[str, ...]:
    profiles = tuple(item.strip() for item in value.split(",") if item.strip())
    for profile in profiles:
        if profile not in PROFILES:
            raise argparse.ArgumentTypeError(f"Unknown profile {profile!r}; expected {PROFILES}")
    return profiles or PROFILES


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="Deterministic calligraphy stele shard cache, prefetch, eviction and accounting component.",
    )
    parser.add_argument("--version", action="version", version=f"stele-cache {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate deterministic sample datasets and truth")
    generate.add_argument("--output-dir", "-o", default="samples", help="Root directory for profile datasets")
    generate.add_argument("--seed", type=int, default=20261207, help="Fixed deterministic seed")
    generate.add_argument(
        "--profiles",
        type=_parse_profiles,
        default=PROFILES,
        help="Comma-separated profiles: hot_zone,long_tail",
    )

    run = subparsers.add_parser("run", help="Run validation, scheduling, simulation and write snapshots/accounts")
    run.add_argument("--input", "-i", required=True, help="Generated dataset directory")
    run.add_argument("--output", "-o", required=True, help="Output directory")

    validate = subparsers.add_parser("validate", help="Validate a dataset and write validation_report.json")
    validate.add_argument("--input", "-i", required=True)
    validate.add_argument("--output", "-o", default=None, help="Directory for validation_report.json")

    verify = subparsers.add_parser("verify", help="Check decisions/evictions against embedded truth and replay")
    verify.add_argument("--input", "-i", required=True)
    verify.add_argument("--output", "-o", required=True)
    verify.add_argument("--no-replay", action="store_true", help="Skip byte-identical replay checks")

    demo = subparsers.add_parser("demo", help="Generate hot/long-tail samples, run and verify both")
    demo.add_argument("--workdir", default=".", help="Working root containing samples/ and outputs/")
    demo.add_argument("--samples-dir", default="samples")
    demo.add_argument("--outputs-dir", default="outputs")
    demo.add_argument("--seed", type=int, default=20261207)

    return parser


def _command_generate(args: argparse.Namespace) -> int:
    outcomes = generate_all(args.output_dir, seed=args.seed, profiles=args.profiles)
    _print_json(
        {
            "status": "generated",
            "seed": args.seed,
            "datasets": [
                {
                    "profile": outcome.profile,
                    "output_dir": str(outcome.output_dir),
                    "shard_count": outcome.shard_count,
                    "request_count": outcome.request_count,
                    "hit_rate_with_embedded_truth": outcome.hit_rate,
                    "eviction_count": len(outcome.eviction_order),
                }
                for outcome in outcomes
            ],
        }
    )
    return 0


def _command_run(args: argparse.Namespace) -> int:
    try:
        result, report = run_pipeline(args.input, args.output)
    except SteleCacheError as exc:
        failure = write_validation_failure(args.output, exc)
        print(f"ERROR {getattr(exc, 'business_code', 'E_INTERNAL')}: {exc}", file=sys.stderr)
        if hasattr(exc, "conflicts"):
            _print_json({"business_code": exc.business_code, "conflicts": exc.conflicts})
        else:
            _print_json(failure)
        return 3 if getattr(exc, "business_code", "") == "E_SHARD_REF" else 4
    print(
        json.dumps(
            {
                "status": "completed",
                "input": args.input,
                "output": args.output,
                "snapshot_revision": report["snapshot_revision"],
                "counts": report["counts"],
                "hit_rate": report["hit_rate"],
                "total_source_latency_ms": report["total_source_latency_ms"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _command_validate(args: argparse.Namespace) -> int:
    output_dir = Path(args.output) if args.output else Path(args.input) / "validation"
    try:
        dataset = load_dataset(args.input)
        report = validate_dataset(dataset)
        write_json(output_dir / VALIDATION_FILE, report)
    except SteleCacheError as exc:
        write_validation_failure(output_dir, exc)
        print(f"ERROR {getattr(exc, 'business_code', 'E_INTERNAL')}: {exc}", file=sys.stderr)
        return 3 if getattr(exc, "business_code", "") == "E_SHARD_REF" else 4
    _print_json(report)
    print(f"validation report: {output_dir / VALIDATION_FILE}")
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    report = verify_dataset_output(args.input, args.output, replay_check=not args.no_replay)
    _print_json(
        {
            "status": report["status"],
            "check_count": report["check_count"],
            "passed_check_count": report["passed_check_count"],
            "mismatch_count": report["mismatch_count"],
            "actual_hit_rate": report["actual_hit_rate"],
            "expected_hit_rate": report["expected_hit_rate"],
            "verification_report": str(Path(args.output) / "verification_report.json"),
        }
    )
    return 0 if report["status"] == "passed" else 1


def _command_demo(args: argparse.Namespace) -> int:
    workdir = Path(args.workdir).resolve()
    samples_root = Path(args.samples_dir)
    outputs_root = Path(args.outputs_dir)
    if not samples_root.is_absolute():
        samples_root = workdir / samples_root
    if not outputs_root.is_absolute():
        outputs_root = workdir / outputs_root

    outcomes = generate_all(samples_root, seed=args.seed, profiles=PROFILES)
    profile_reports: list[dict[str, object]] = []
    all_passed = True
    for outcome in outcomes:
        profile = outcome.profile
        input_dir = outcome.output_dir
        output_dir = outputs_root / profile
        result, run_report = run_pipeline(input_dir, output_dir)
        verification = verify_dataset_output(input_dir, output_dir, replay_check=True)
        profile_passed = verification["status"] == "passed"
        all_passed = all_passed and profile_passed
        profile_reports.append(
            {
                "profile": profile,
                "input_dir": str(input_dir),
                "output_dir": str(output_dir),
                "seed": args.seed,
                "shard_count": outcome.shard_count,
                "request_count": outcome.request_count,
                "hit_rate": result.accounts["summary"]["hit_rate"],
                "expected_hit_rate": outcome.hit_rate,
                "miss_count": result.accounts["summary"]["miss_count"],
                "eviction_count": len(result.evictions),
                "eviction_order": [record["evicted_shard_id"] for record in result.evictions],
                "snapshot_revision": run_report["snapshot_revision"],
                "verification_passed": profile_passed,
                "verification_mismatch_count": verification["mismatch_count"],
            }
        )

    by_profile = {item["profile"]: item for item in profile_reports}
    hot_rate = float(by_profile[HOT_ZONE_KEY]["hit_rate"]) if HOT_ZONE_KEY in by_profile else 0.0
    long_rate = float(by_profile[LONG_TAIL_KEY]["hit_rate"]) if LONG_TAIL_KEY in by_profile else 0.0
    direction_ok = hot_rate > long_rate
    demo_report = {
        "status": "passed" if all_passed and direction_ok else "failed",
        "seed": args.seed,
        "hot_zone_hit_rate": hot_rate,
        "long_tail_hit_rate": long_rate,
        "hot_is_higher_than_long_tail": direction_ok,
        "all_truth_and_replay_checks_passed": all_passed,
        "profiles": profile_reports,
    }
    write_json(outputs_root / "demo_report.json", demo_report)
    _print_json(demo_report)
    print(f"demo report: {outputs_root / 'demo_report.json'}")
    return 0 if demo_report["status"] == "passed" else 1


HOT_ZONE_KEY = "hot_zone"
LONG_TAIL_KEY = "long_tail"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _command_generate(args)
    if args.command == "run":
        return _command_run(args)
    if args.command == "validate":
        return _command_validate(args)
    if args.command == "verify":
        return _command_verify(args)
    if args.command == "demo":
        return _command_demo(args)
    parser.error(f"Unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
