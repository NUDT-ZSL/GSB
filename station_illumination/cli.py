from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .generator import SCALE_PRESETS, write_project_bundle
from .pipeline import run_audit


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="station-illumination",
        description="Deterministic station area-light illuminance, soft-shadow and cache audit.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic project files")
    generate.add_argument("--seed", type=int, default=20261206)
    generate.add_argument("--scale", choices=sorted(SCALE_PRESETS), default="medium")
    generate.add_argument("--outdir", type=Path, default=Path("artifacts"))

    run = subparsers.add_parser("run", help="run illuminance audit and local-update example")
    run.add_argument("--project", type=Path, default=Path("artifacts/station_project.json"))
    run.add_argument(
        "--references",
        type=Path,
        default=Path("artifacts/analytic_reference_samples.json"),
    )
    run.add_argument("--outdir", type=Path, default=Path("artifacts/audit"))
    run.add_argument("--light-id", default=None)
    run.add_argument("--adjust-z", type=float, default=None)
    run.add_argument("--adjust-y", type=float, default=None)
    run.add_argument("--adjust-x", type=float, default=None)

    demo = subparsers.add_parser("demo", help="generate project then run the audit")
    demo.add_argument("--seed", type=int, default=20261206)
    demo.add_argument("--scale", choices=sorted(SCALE_PRESETS), default="medium")
    demo.add_argument("--outdir", type=Path, default=Path("artifacts"))
    demo.add_argument("--light-id", default=None)
    demo.add_argument("--adjust-z", type=float, default=None)
    demo.add_argument("--adjust-y", type=float, default=None)
    demo.add_argument("--adjust-x", type=float, default=None)
    return parser


def _adjustment(args: argparse.Namespace) -> dict[str, Any] | None:
    values: dict[str, Any] = {}
    if args.light_id is not None:
        values["light_id"] = args.light_id
    if args.adjust_z is not None:
        values["delta_z_m"] = args.adjust_z
    if args.adjust_y is not None:
        values["delta_y_m"] = args.adjust_y
    if args.adjust_x is not None:
        values["delta_x_m"] = args.adjust_x
    return values or None


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "generate":
        bundle = write_project_bundle(args.outdir, args.seed, args.scale)
        print(
            json.dumps(
                {
                    "project": bundle["project_path"],
                    "references": bundle["reference_path"],
                    "manifest": bundle["manifest_path"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "demo":
        bundle = write_project_bundle(args.outdir, args.seed, args.scale)
        audit_dir = args.outdir / "audit"
        result = run_audit(
            bundle["project_path"],
            bundle["reference_path"],
            audit_dir,
            _adjustment(args),
        )
        print(
            json.dumps(
                {
                    "audit_summary": str(audit_dir / "audit_summary.json"),
                    "overall_pass": result["summary"]["overall_pass"],
                    "conclusion": result["summary"]["conclusion"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    result = run_audit(
        args.project,
        args.references,
        args.outdir,
        _adjustment(args),
    )
    print(
        json.dumps(
            {
                "audit_summary": str(args.outdir / "audit_summary.json"),
                "overall_pass": result["summary"]["overall_pass"],
                "conclusion": result["summary"]["conclusion"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0
