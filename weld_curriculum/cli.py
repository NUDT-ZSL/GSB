from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from .config import DEFAULT_CONFIG, PipelineConfig, round_config_from_dict
from .errors import BusinessError
from .records import validate_sample_rows
from .reference import run_reference_check
from .pipeline import run_pipeline, _write_json


def _load_round_config(path: Path | None) -> PipelineConfig:
    if path is None:
        return DEFAULT_CONFIG
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise BusinessError(
            "E_ROUND_CONFIG_INVALID",
            "round_config",
            "round configuration file cannot be parsed",
            details={"path": str(path), "reason": str(exc)},
        ) from exc
    rounds = round_config_from_dict(payload)
    difficulty = DEFAULT_CONFIG.difficulty
    if "difficulty" in payload and isinstance(payload["difficulty"], dict):
        difficulty_payload = payload["difficulty"]
        difficulty = replace(
            difficulty,
            loss_weight=float(difficulty_payload.get("loss_weight", difficulty.loss_weight)),
            confidence_weight=float(
                difficulty_payload.get(
                    "confidence_weight", difficulty.confidence_weight
                )
            ),
            bucket_ratios=tuple(
                float(value)
                for value in difficulty_payload.get(
                    "bucket_ratios", difficulty.bucket_ratios
                )
            ),
        )
    return PipelineConfig(rounds=rounds, difficulty=difficulty)


def _load_sample_csv(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def _run_command(args: argparse.Namespace) -> int:
    config = _load_round_config(Path(args.round_config) if args.round_config else None)
    if args.seed is not None:
        config = replace(config, rounds=replace(config.rounds, seed=args.seed))
    if args.samples is not None:
        config = replace(
            config, rounds=replace(config.rounds, sample_count=args.samples)
        )
    config.validate()
    sample_rows = _load_sample_csv(Path(args.samples_csv)) if args.samples_csv else None
    summary = run_pipeline(
        Path(args.out_dir),
        config=config,
        sample_rows=sample_rows,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if summary["status"] == "PASS" else 1


def _verify_command(args: argparse.Namespace) -> int:
    report = run_reference_check(Path(args.out_dir))
    _write_json(Path(args.out_dir) / "reference_check.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


def _validate_command(args: argparse.Namespace) -> int:
    config = _load_round_config(Path(args.round_config) if args.round_config else None)
    config.validate()
    rows = _load_sample_csv(Path(args.samples_csv))
    report = validate_sample_rows(rows)
    payload = {
        "config": {
            "seed": config.rounds.seed,
            "sample_count": config.rounds.sample_count,
            "total_rounds": config.rounds.total_rounds,
        },
        **report.to_dict(),
    }
    _write_json(Path(args.out_dir) / "validation_report.json", payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    if not report.valid_samples:
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weld-curriculum",
        description=(
            "Reproducible difficulty-aware curriculum training for weld "
            "defect screening"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run", help="generate samples, train curriculum and control, verify results"
    )
    run_parser.add_argument("--out-dir", default="artifacts")
    run_parser.add_argument("--seed", type=int)
    run_parser.add_argument("--samples", type=int)
    run_parser.add_argument("--samples-csv")
    run_parser.add_argument("--round-config")
    run_parser.set_defaults(func=_run_command)

    verify_parser = subparsers.add_parser(
        "verify", help="run the independent reference calculator and training loop"
    )
    verify_parser.add_argument("--out-dir", default="artifacts")
    verify_parser.set_defaults(func=_verify_command)

    validate_parser = subparsers.add_parser(
        "validate", help="validate sample and round configuration inputs"
    )
    validate_parser.add_argument("--samples-csv", required=True)
    validate_parser.add_argument("--round-config")
    validate_parser.add_argument("--out-dir", default="artifacts")
    validate_parser.set_defaults(func=_validate_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        args = parser.parse_args(["run"] + list(argv or []))
    try:
        return int(args.func(args))
    except BusinessError as issue:
        print(json.dumps(issue.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
