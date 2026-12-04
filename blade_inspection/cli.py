from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import GeometryError, PipelineError, SchemaError, VersionError
from .pipeline import AnalysisOptions
from .runner import run_new_snapshot, validate_only
from .sample_gen import generate_to_directory
from .snapshot import list_snapshot_versions
from .util import write_json


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blade-inspection",
        description=(
            "Deterministic blade surface inspection-stroke reconstruction, "
            "anomaly detection, verification and versioned incremental recompute."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="Generate a deterministic sample directory."
    )
    generate.add_argument("--out", required=True, help="Sample output directory.")
    generate.add_argument("--seed", type=int, default=42, help="Fixed random seed.")
    generate.add_argument(
        "--scenario",
        choices=["critical", "severe", "smooth"],
        default="critical",
        help="Fixture family.",
    )

    run = subparsers.add_parser(
        "run",
        help="Analyze a sample and persist a versioned snapshot and reports.",
    )
    run.add_argument("--sample", required=True, help="Sample directory or sample.json.")
    run.add_argument("--out", required=True, help="Output directory.")
    run.add_argument(
        "--version",
        type=int,
        default=None,
        help="Snapshot version. Defaults to 1 or the next available version.",
    )
    run.add_argument(
        "--adjust",
        default=None,
        help="JSON file with local path/deformation/width adjustments.",
    )
    run.add_argument("--max-step", type=float, default=0.12)
    run.add_argument("--curvature-tolerance", type=float, default=0.008)
    run.add_argument("--max-projection-depth", type=int, default=8)
    run.add_argument("--projection-tolerance-ratio", type=float, default=None)
    run.add_argument("--miter-limit", type=float, default=None)

    validate = subparsers.add_parser(
        "validate", help="Validate a sample and print its schema summary."
    )
    validate.add_argument("--sample", required=True)
    return parser


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _write_error_if_possible(out_dir: str | None, error: PipelineError) -> None:
    if not out_dir:
        return
    try:
        target = Path(out_dir) / "error.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json(target, {"ok": False, "error": error.as_dict()})
    except OSError:
        pass


def _exit_code(code: str) -> int:
    return {"E_SCHEMA": 2, "E_GEOM": 3, "E_VERSION": 4}.get(code, 5)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            sample = generate_to_directory(
                args.out, seed=args.seed, scenario=args.scenario
            )
            _print_json(
                {
                    "ok": True,
                    "sample_id": sample["sample_id"],
                    "seed": sample["seed"],
                    "scenario": sample["scenario"],
                    "sample_digest": sample["sample_digest"],
                    "out": str(Path(args.out).resolve()),
                }
            )
            return 0
        if args.command == "validate":
            _print_json(validate_only(args.sample))
            return 0
        if args.command == "run":
            out = Path(args.out)
            version = args.version
            if version is None:
                existing = list_snapshot_versions(out)
                version = existing[-1] + 1 if existing else 1
            options = AnalysisOptions(
                max_step=float(args.max_step),
                curvature_tolerance=float(args.curvature_tolerance),
                max_projection_depth=int(args.max_projection_depth),
                projection_tolerance_ratio=args.projection_tolerance_ratio,
                miter_limit=args.miter_limit,
            )
            result = run_new_snapshot(
                sample_path=args.sample,
                out_dir=out,
                version=int(version),
                options=options,
                adjustment_path=args.adjust,
            )
            _print_json(result)
            return 0
    except PipelineError as error:
        out_dir = getattr(args, "out", None)
        _write_error_if_possible(out_dir, error)
        _print_json({"ok": False, "error": error.as_dict()})
        return _exit_code(error.code)
    except (OSError, ValueError, TypeError, KeyError) as error:
        wrapped = GeometryError(
            f"unexpected input error: {error}",
            region="all",
            path_segment_index=0,
        )
        _write_error_if_possible(getattr(args, "out", None), wrapped)
        _print_json({"ok": False, "error": wrapped.as_dict()})
        return 5
    return 0


if __name__ == "__main__":
    sys.exit(main())

