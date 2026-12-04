"""Command-line entry point."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .config import build_default_config, validate_config
from .generator import generate_dataset, write_dataset
from .pipeline import run_pipeline, verify_results


def _load_config(args: argparse.Namespace) -> dict[str, Any]:
    if args.config:
        with open(args.config, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    else:
        config = build_default_config(
            seed=int(args.seed),
            start_date=args.start_date,
            days=int(args.days),
        )
    validate_config(config)
    return config


def _cmd_generate(args: argparse.Namespace) -> int:
    config = _load_config(args)
    dataset = generate_dataset(config)
    path = Path(args.out)
    path.mkdir(parents=True, exist_ok=True)
    dataset_digest = write_dataset(dataset, str(path / "dataset.json"))
    config_text = json.dumps(
        config,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"
    config_bytes = config_text.encode("utf-8")
    (path / "config.json").write_bytes(config_bytes)
    manifest = {
        "schema_version": "1.0",
        "seed": config["seed"],
        "config_fingerprint": dataset["config_fingerprint"],
        "files": {
            "dataset.json": dataset_digest,
            "config.json": hashlib.sha256(config_bytes).hexdigest(),
        },
    }
    (path / "manifest.json").write_text(
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"generated {len(dataset['zones'])} zones, {dataset['days']} days; "
        f"dataset fingerprint {dataset['dataset_fingerprint']}"
    )
    print(f"output: {path.resolve()}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    config = _load_config(args)
    result = run_pipeline(config, results_dir=args.out)
    summary = result["summary"]
    print(
        "run complete: "
        f"seed={config['seed']} zones={len(config['zones'])} "
        f"days={config['days']}"
    )
    print(
        "demand accuracy (definite days)="
        f"{summary['mean_demand_accuracy_definite_days']}"
    )
    print(
        "state MAP accuracy="
        f"{summary['mean_state_map_accuracy']:.6f}; "
        "posterior coverage@0.5="
        f"{summary['mean_posterior_coverage_at_0_5']:.6f}"
    )
    print(
        "reference posterior check="
        f"{summary['reference_posterior_pass']}; "
        f"anomaly checks={summary['anomaly_checks_pass']}"
    )
    print(f"overall pass: {summary['overall_pass']}")
    print(f"output: {Path(args.out).resolve()}")
    return 0 if summary["overall_pass"] else 2


def _cmd_verify(args: argparse.Namespace) -> int:
    payload = verify_results(args.out)
    print(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    )
    return 0 if payload["all_reference_checks_pass"] else 2


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.out)
    with open(path / "run_summary.json", "r", encoding="utf-8") as handle:
        summary = json.load(handle)
    with open(path / "schedule.json", "r", encoding="utf-8") as handle:
        schedule = json.load(handle)
    with open(path / "verification.json", "r", encoding="utf-8") as handle:
        verification = json.load(handle)

    print(f"as of {schedule['as_of_date']}")
    for item in schedule["items"]:
        print(
            f"#{item['priority']} {item['zone_id']} [{item['current_level']}] "
            f"confidence={item['confidence']:.4f} "
            f"water={item['recommended_net_mm']:.2f}mm "
            f"action={item['action']}"
        )
    print(
        "mean demand accuracy: "
        f"{summary['mean_demand_accuracy_definite_days']}"
    )
    print(
        "anomaly checks: "
        + ", ".join(
            f"{item['zone_id']}:{item['type']}={item['passed']}"
            for item in verification["anomaly_checks"]
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="irrigation",
        description=(
            "Deterministic irrigation observations, HMM root-zone state "
            "estimation, and scheduling recommendations"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def common(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument(
            "--config",
            help="path to a JSON scenario config (otherwise a built-in scenario)",
        )
        subparser.add_argument("--seed", type=int, default=20240601)
        subparser.add_argument("--start-date", default="2024-04-01")
        subparser.add_argument("--days", type=int, default=120)
        subparser.add_argument("--out", default="results")

    generate_parser = subparsers.add_parser(
        "generate", help="generate only the deterministic observation dataset"
    )
    common(generate_parser)
    generate_parser.set_defaults(func=_cmd_generate)

    run_parser = subparsers.add_parser(
        "run",
        help="run generation, preprocessing, HMM, decision, verification, and scheduling",
    )
    common(run_parser)
    run_parser.set_defaults(func=_cmd_run)

    verify_parser = subparsers.add_parser(
        "verify", help="re-run independent reference checks on persisted results"
    )
    verify_parser.add_argument("--out", default="results")
    verify_parser.set_defaults(func=_cmd_verify)

    report_parser = subparsers.add_parser(
        "report", help="print the current scheduling recommendation"
    )
    report_parser.add_argument("--out", default="results")
    report_parser.set_defaults(func=_cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
