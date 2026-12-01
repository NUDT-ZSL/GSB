"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import BusinessError, ReportValidationError
from .pipeline import run_pipeline
from .reporting import validate_output_directory


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run deterministic SFT training with integer block-quantized "
            "optimizer moments and validate compression levels."
        )
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=PROJECT_ROOT / "config" / "experiment.json",
        help="experiment JSON configuration",
    )
    parser.add_argument(
        "--samples",
        "--samples-dir",
        dest="samples",
        type=Path,
        default=None,
        help="sample root containing train/ and validation/, or a train directory",
    )
    parser.add_argument(
        "--train-dir",
        type=Path,
        default=None,
        help="override the training sample directory",
    )
    parser.add_argument(
        "--validation-dir",
        "--validation-samples",
        dest="validation_dir",
        type=Path,
        default=None,
        help="override the validation sample directory",
    )
    parser.add_argument(
        "--output",
        "--output-dir",
        dest="output",
        type=Path,
        default=PROJECT_ROOT / "results",
        help="result directory",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="only validate an existing result directory",
    )
    parser.add_argument(
        "--no-validate",
        action="store_true",
        help="skip post-write artifact validation (not recommended)",
    )
    return parser


def _resolve_sample_paths(
    samples: Path | None,
    train_dir: Path | None,
    validation_dir: Path | None,
) -> tuple[Path | None, Path | None]:
    resolved_train = train_dir
    resolved_validation = validation_dir
    if samples is not None:
        if resolved_train is None:
            resolved_train = samples / "train" if (samples / "train").is_dir() else samples
        if resolved_validation is None:
            candidate = samples / "validation"
            resolved_validation = candidate if candidate.is_dir() else None
    return resolved_train, resolved_validation


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.validate_only:
        try:
            check = validate_output_directory(args.output)
        except ReportValidationError as exc:
            print(f"E_REPORT {exc.message}")
            for problem in exc.details.get("problems", []):
                print(f"  {problem}")
            return 1
        print(
            "report OK: "
            f"{len(check['validated_files'])} files, "
            f"{check['ledger_rows']} ledger rows, "
            f"{check['comparison_rows']} comparison rows"
        )
        return 0

    train_override, validation_override = _resolve_sample_paths(
        args.samples, args.train_dir, args.validation_dir
    )
    try:
        result = run_pipeline(
            config_path=args.config,
            output_dir=args.output,
            train_dir=train_override,
            validation_dir=validation_override,
            validate=not args.no_validate,
        )
    except ReportValidationError as exc:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "errors.json").write_text(
            json.dumps(
                {
                    "code": "E_REPORT",
                    "message": exc.message,
                    "details": exc.details,
                },
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"E_REPORT {exc.message}")
        for problem in exc.details.get("problems", []):
            print(f"  {problem}")
        return 1
    except BusinessError as exc:
        print(f"{exc.code} {exc.message}")
        if exc.details:
            details = exc.details
            if "rejected" in details:
                print(f"  rejected={len(details['rejected'])}")
        return 2 if exc.code in {"E_CONFIG", "E_LEVEL"} else 1

    validation = result.sample_validation
    if validation["code"] == "E_SAMPLE":
        print(
            "E_SAMPLE "
            f"rejected={len(validation['rejected'])} "
            f"report={result.output_dir / 'sample_validation.json'}"
        )
    for item in result.report["business_codes"]:
        if item != "E_SAMPLE":
            print(item)
    recommendation = result.report["summary"]["recommended_level_id"]
    print(
        "run complete: "
        f"rounds={result.report['summary']['training_rounds']} "
        f"levels={result.report['summary']['measured_levels']} "
        f"recommended={recommendation or 'none'}"
    )
    comparison = result.report["summary"]["loss_curve_within_tolerance"]
    print(f"validation_curve_within_tolerance={str(comparison).lower()}")
    print(f"results={result.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
