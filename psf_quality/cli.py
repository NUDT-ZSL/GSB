from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import PipelineError
from .generator import DEFAULT_SEED, generate_project
from .pipeline import execute_pipeline
from .project import load_project, validation_payload
from .util import json_ready, write_json


def _override_args(args: argparse.Namespace) -> dict[str, Any]:
    return {
        key: getattr(args, key, None)
        for key in (
            "observed",
            "reference",
            "annotations",
            "kernel_params",
            "kernel_truth",
            "noise_level",
            "noise_version",
            "kernel_type",
            "kernel_version",
        )
        if getattr(args, key, None) is not None
    }


def _cmd_generate(args: argparse.Namespace) -> int:
    try:
        manifest = generate_project(
            args.out,
            seed=args.seed,
            kernel_type=args.kernel_type,
            noise_level=args.noise_level,
            bit_depth=args.bit_depth,
            inject_saturation=args.inject_saturation,
            force=args.force,
        )
    except (FileExistsError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps(
            {
                "status": "generated",
                "project": str(Path(args.out).resolve()),
                "project_id": manifest["project_id"],
                "kernel_type": manifest["kernel"]["type"],
                "noise_level": manifest["noise"]["level"],
                "bit_depth": manifest["bit_depth"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    overrides = _override_args(args)
    try:
        project = load_project(args.project, overrides=overrides)
        payload = validation_payload(project)
        exit_code = 0
    except PipelineError as exc:
        payload = {
            "valid": False,
            "status": "rejected",
            "checked": {},
            "errors": [exc.as_dict()],
            "anomalies": [],
        }
        exit_code = 2
    if args.out:
        write_json(args.out, json_ready(payload))
    print(json.dumps(json_ready(payload), ensure_ascii=False, indent=2))
    return exit_code


def _cmd_run(args: argparse.Namespace) -> int:
    report = execute_pipeline(
        args.project,
        args.out,
        overrides=_override_args(args),
        baseline_run=args.baseline_run,
    )
    return _print_run_summary(report, args.out)


def _cmd_recompute(args: argparse.Namespace) -> int:
    report = execute_pipeline(
        args.project,
        args.out,
        overrides=_override_args(args),
        baseline_run=args.baseline_run,
    )
    return _print_run_summary(report, args.out)


def _print_run_summary(report: dict[str, Any], out: str | Path) -> int:
    if report.get("status") == "rejected":
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "error": report.get("error"),
                    "report": str(Path(out) / "report.json"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    summary = report.get("summary", {})
    kernel = report.get("kernel", {})
    incremental = report.get("incremental", {})
    print(
        json.dumps(
            {
                "status": report.get("status"),
                "output": str(Path(out).resolve()),
                "summary": summary,
                "kernel": {
                    "type": kernel.get("estimation", {}).get("type"),
                    "size": kernel.get("estimation", {}).get("size"),
                    "angle_deg": kernel.get("estimation", {}).get("angle_deg"),
                    "trusted": kernel.get("trusted"),
                    "untrusted_reasons": kernel.get("untrusted_reasons"),
                    "similarity": kernel.get("truth_comparison", {}).get(
                        "similarity"
                    ),
                },
                "failed_regions": report.get("failed_regions", []),
                "indeterminate_regions": report.get("indeterminate_regions", []),
                "incremental": {
                    "enabled": incremental.get("enabled"),
                    "affected_region_ids": incremental.get("affected_region_ids"),
                    "reused_region_ids": incremental.get("reused_region_ids"),
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    path = Path(args.run) / "report.json"
    if not path.exists():
        print(f"ERROR: report not found: {path}", file=sys.stderr)
        return 2
    with open(path, "r", encoding="utf-8") as stream:
        report = json.load(stream)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .verification import run_verification

    result = run_verification(
        args.out,
        seed=args.seed,
        force=args.force,
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "passed": result["passed"],
                "checks": len(result["checks"]),
                "failed_checks": [
                    check["name"] for check in result["checks"] if not check["passed"]
                ],
                "output": str(Path(args.out).resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["passed"] else 1


def _cmd_demo(args: argparse.Namespace) -> int:
    from .verification import run_demo

    result = run_demo(
        args.out,
        seed=args.seed,
        force=args.force,
    )
    print(
        json.dumps(
            {
                "status": result["status"],
                "project": result["project"],
                "run": result["run"],
                "summary": result["summary"],
                "verification": result["verification"],
                "output": str(Path(args.out).resolve()),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result["status"] != "failed" else 1


def _add_override_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--observed", help="Override observed/blurred image path")
    parser.add_argument("--reference", help="Override reference image path")
    parser.add_argument("--annotations", help="Override region annotation path")
    parser.add_argument("--kernel-params", help="Override kernel parameter JSON path")
    parser.add_argument("--kernel-truth", help="Override analytic kernel path")
    parser.add_argument(
        "--noise-level",
        type=float,
        help="Override normalized Gaussian noise level",
    )
    parser.add_argument("--noise-version", help="Override noise version id")
    parser.add_argument(
        "--kernel-type",
        choices=("gaussian", "motion"),
        help="Override declared kernel type",
    )
    parser.add_argument("--kernel-version", help="Override kernel version id")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="psf-quality",
        description=(
            "Offline PSF estimation, regional restoration and imaging-quality "
            "acceptance for synthetic optical targets."
        ),
    )
    parser.add_argument("--version", action="version", version="psf-quality 1.0.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate a fixed-seed sample project")
    generate.add_argument("--out", required=True, help="Project output directory")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--kernel-type", choices=("gaussian", "motion"), default="gaussian"
    )
    generate.add_argument("--noise-level", type=float, default=0.02)
    generate.add_argument("--bit-depth", type=int, choices=(8, 16), default=16)
    generate.add_argument("--inject-saturation", action="store_true")
    generate.add_argument("--force", action="store_true")
    generate.set_defaults(func=_cmd_generate)

    validate = subparsers.add_parser("validate", help="Load and validate project inputs")
    validate.add_argument("--project", required=True)
    validate.add_argument("--out", help="Write validation JSON to this path")
    _add_override_arguments(validate)
    validate.set_defaults(func=_cmd_validate)

    run = subparsers.add_parser("run", help="Run estimation, restoration and acceptance")
    run.add_argument("--project", required=True)
    run.add_argument("--out", required=True)
    run.add_argument("--baseline-run", help="Reuse matching region outputs from this run")
    _add_override_arguments(run)
    run.set_defaults(func=_cmd_run)

    recompute = subparsers.add_parser(
        "recompute", help="Incrementally recompute changed regions"
    )
    recompute.add_argument("--project", required=True)
    recompute.add_argument("--baseline-run", required=True)
    recompute.add_argument("--out", required=True)
    _add_override_arguments(recompute)
    recompute.set_defaults(func=_cmd_recompute)

    report = subparsers.add_parser("report", help="Print a stored report.json")
    report.add_argument("--run", required=True)
    report.set_defaults(func=_cmd_report)

    verify = subparsers.add_parser(
        "verify", help="Generate scenarios and verify the full acceptance chain"
    )
    verify.add_argument("--out", default="artifacts/demo")
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.add_argument("--force", action="store_true")
    verify.set_defaults(func=_cmd_verify)

    demo = subparsers.add_parser(
        "demo", help="Generate the main sample, run it and write a verification report"
    )
    demo.add_argument("--out", default="artifacts/demo")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--force", action="store_true")
    demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except PipelineError as exc:
        print(json.dumps({"status": "error", "error": exc.as_dict()}, ensure_ascii=False, indent=2))
        return 2
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
