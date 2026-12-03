"""Command-line entry points for the auditory masking laboratory."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .analysis import finalize_outputs, run_candidate, write_candidate_artifacts
from .data import (
    ensure_sample_file,
    load_experiment,
    save_sample,
    write_default_experiment,
)
from .json_utils import write_json
from .masking import MaskingModelConfig
from .snapshots import verify_snapshot


DEFAULT_EXPERIMENT_PATH = Path("experiments/lab_experiment.json")
DEFAULT_OUTPUT_PATH = Path("outputs")


def _prepare_experiment(path: Path) -> dict[str, Any]:
    if not path.exists():
        write_default_experiment(path)
    return load_experiment(path)


def command_generate(args: argparse.Namespace) -> int:
    experiment_path = Path(args.experiment)
    experiment = _prepare_experiment(experiment_path)
    sample_path = Path(args.out) if args.out else Path(experiment["sample_file"])
    metadata = save_sample(sample_path, experiment)
    print(json.dumps(metadata, ensure_ascii=False, indent=2))
    return 0


def command_run(args: argparse.Namespace) -> int:
    experiment_path = Path(args.experiment)
    experiment = _prepare_experiment(experiment_path)
    root = Path.cwd()
    samples, sample_metadata = ensure_sample_file(experiment, root)
    model = MaskingModelConfig.from_dict(experiment["model"])
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    selected = experiment["candidates"]
    if args.config_id:
        selected = [
            candidate
            for candidate in selected
            if candidate["id"] in set(args.config_id)
        ]
        if not selected:
            raise SystemExit("no candidate matched --config-id")

    results: list[dict[str, Any]] = []
    for candidate in selected:
        result = run_candidate(
            experiment, candidate, samples, sample_metadata, model
        )
        config_dir = out_dir / "configs" / candidate["id"]
        snapshot = write_candidate_artifacts(result, config_dir)
        result["snapshot_version_hash"] = snapshot["version_hash"]
        results.append(result)
        print(
            f"{candidate['id']}: score={result['distortion']['perceptual_distortion_score']:.6f} "
            f"audible_ratio={result['distortion']['audible_distortion_ratio']:.6f} "
            f"bits={result['bitrate']['allocated_total_bits']} "
            f"hard_budget={result['bitrate']['hard_constraint_respected']} "
            f"reference={'PASS' if result['reference_comparison']['passed'] else 'FAIL'}",
            file=sys.stderr,
        )

    index = finalize_outputs(results, out_dir)
    summary = {
        "out_dir": str(out_dir),
        "config_count": len(results),
        "recommended_config_id": index["recommendation"]["recommended_config_id"],
        "all_reference_checks_passed": all(
            result["reference_comparison"]["passed"] for result in results
        ),
        "all_validation_checks_passed": all(
            all(check["passed"] for check in result["checks"])
            for result in results
        ),
        "all_bit_budgets_respected": all(
            result["bitrate"]["hard_constraint_respected"] for result in results
        ),
        "outputs": index["outputs"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    failed = not (
        summary["all_reference_checks_passed"]
        and summary["all_validation_checks_passed"]
        and summary["all_bit_budgets_respected"]
    )
    return 2 if failed else 0


def command_verify(args: argparse.Namespace) -> int:
    root = Path.cwd()
    experiment = None
    experiment_path = Path(args.experiment)
    if experiment_path.exists():
        experiment = load_experiment(experiment_path)
    verification = verify_snapshot(
        Path(args.snapshot),
        Path(args.sample) if args.sample else None,
        root,
        current_experiment=experiment,
    )
    output_path = (
        Path(args.out)
        if args.out
        else Path(args.snapshot).with_name("snapshot_verification.json")
    )
    write_json(output_path, verification)
    print(json.dumps(verification, ensure_ascii=False, indent=2))
    return 0 if verification.get("passed") else 2


def command_verify_all(args: argparse.Namespace) -> int:
    root = Path.cwd()
    experiment = None
    experiment_path = Path(args.experiment)
    if experiment_path.exists():
        experiment = load_experiment(experiment_path)
    out_dir = Path(args.out)
    snapshots = sorted(
        path
        for path in (out_dir / "configs").glob("*/snapshot.json")
        if path.is_file()
    )
    if not snapshots:
        raise SystemExit(f"no snapshots found under {out_dir / 'configs'}")
    verifications = []
    for snapshot in snapshots:
        result = verify_snapshot(
            snapshot,
            Path(args.sample) if args.sample else None,
            root,
            current_experiment=experiment,
        )
        result["snapshot"] = str(snapshot)
        verifications.append(result)
    summary = {
        "snapshot_count": len(verifications),
        "passed_count": sum(1 for item in verifications if item.get("passed")),
        "failed_count": sum(1 for item in verifications if not item.get("passed")),
        "verifications": verifications,
        "passed": all(item.get("passed") for item in verifications),
    }
    write_json(out_dir / "snapshot_verification_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audlab",
        description=(
            "Deterministic integer-transform and perceptual-masking analysis "
            "with independent reference checks and snapshots."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="run all candidate configurations")
    run_parser.add_argument(
        "--experiment",
        default=str(DEFAULT_EXPERIMENT_PATH),
        help=f"experiment JSON (default: {DEFAULT_EXPERIMENT_PATH})",
    )
    run_parser.add_argument(
        "--out",
        default=str(DEFAULT_OUTPUT_PATH),
        help=f"output directory (default: {DEFAULT_OUTPUT_PATH})",
    )
    run_parser.add_argument(
        "--config-id",
        action="append",
        help="run only the named candidate; may be repeated",
    )
    run_parser.set_defaults(func=command_run)

    generate_parser = subparsers.add_parser(
        "generate", help="generate the deterministic sample file"
    )
    generate_parser.add_argument(
        "--experiment", default=str(DEFAULT_EXPERIMENT_PATH)
    )
    generate_parser.add_argument("--out", help="override sample output path")
    generate_parser.set_defaults(func=command_generate)

    verify_parser = subparsers.add_parser(
        "verify", help="re-run one snapshot and compare item by item"
    )
    verify_parser.add_argument("--snapshot", required=True)
    verify_parser.add_argument("--sample", help="override sample NPZ path")
    verify_parser.add_argument(
        "--experiment",
        default=str(DEFAULT_EXPERIMENT_PATH),
        help="current experiment JSON used for version checking",
    )
    verify_parser.add_argument("--out", help="verification JSON path")
    verify_parser.set_defaults(func=command_verify)

    verify_all_parser = subparsers.add_parser(
        "verify-all", help="verify every snapshot under an output directory"
    )
    verify_all_parser.add_argument("--out", default=str(DEFAULT_OUTPUT_PATH))
    verify_all_parser.add_argument("--sample", help="override sample NPZ path")
    verify_all_parser.add_argument(
        "--experiment",
        default=str(DEFAULT_EXPERIMENT_PATH),
        help="current experiment JSON used for version checking",
    )
    verify_all_parser.set_defaults(func=command_verify_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        args = parser.parse_args(["run", *(argv or sys.argv[1:])])
    return int(args.func(args))

