"""Command line interface."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import load_config
from .generator import generate_dataset
from .pipeline import analyze
from .utils import project_root


def _default_paths(config_path: Path) -> tuple[Path, Path]:
    root = project_root()
    config = load_config(config_path)
    scenario = str(config.get("scenario", "default"))
    data_dir = root / "data" / "generated" / scenario
    output_dir = root / "output" / scenario
    return data_dir, output_dir


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lighting-capacity",
        description="Offline capacity-fit, headroom and scaling adjudication tool.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate deterministic local report materials"
    )
    generate_parser.add_argument(
        "--config",
        type=Path,
        default=project_root() / "config" / "default.json",
    )
    generate_parser.add_argument("--data-dir", type=Path)
    generate_parser.add_argument("--seed", type=int)

    run_parser = subparsers.add_parser(
        "run", help="run ingestion, fitting, adjudication and export"
    )
    run_parser.add_argument(
        "--config",
        type=Path,
        default=project_root() / "config" / "default.json",
    )
    run_parser.add_argument("--data-dir", type=Path)
    run_parser.add_argument("--out", type=Path)
    run_parser.add_argument("--seed", type=int)
    run_parser.add_argument("--regenerate", action="store_true")
    run_parser.add_argument(
        "--quiet", action="store_true", help="only print the run id and output directory"
    )

    audit_parser = subparsers.add_parser(
        "audit", help="print the independent audit view from an existing run"
    )
    audit_parser.add_argument("--run-dir", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit":
        audit_path = args.run_dir / "audit_view.json"
        if not audit_path.exists():
            parser.error(f"audit view not found: {audit_path}")
        print(audit_path.read_text(encoding="utf-8"))
        return 0

    config = load_config(args.config, seed=args.seed)
    default_data, default_output = _default_paths(args.config)
    data_dir = args.data_dir or default_data

    if args.command == "generate":
        manifest = generate_dataset(config, data_dir)
        print(
            json.dumps(
                {
                    "data_dir": str(data_dir),
                    "seed": manifest["seed"],
                    "scenario": manifest["scenario"],
                    "rows": manifest["row_count"],
                    "files": manifest["files"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    output_dir = args.out or default_output
    result = analyze(
        config=config,
        config_path=args.config,
        data_dir=data_dir,
        output_dir=output_dir,
        regenerate=args.regenerate,
    )
    if args.quiet:
        print(f"{result['run_id']}\n{output_dir}")
    else:
        headline = result["manifest"]["headline"]
        print(
            json.dumps(
                {
                    "run_id": result["run_id"],
                    "output_dir": str(output_dir),
                    "scenario": result["manifest"]["scenario"],
                    "suggested_replica_max": headline["recommended_replica_max"],
                    "approved_expansions": headline["approved_expansions"],
                    "withheld_dimensions": headline["withheld_dimensions"],
                    "overall_risk": headline["overall_risk"],
                    "max_abs_saturation_deviation_pct": headline[
                        "max_abs_saturation_deviation_pct"
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

