from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .model import load_project, save_project
from .pipeline import run_pipeline
from .sample import generate_project
from .verify import verify_workspace


def _json_print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    path = Path(args.out) / "project.json"
    save_project(project, path)
    _json_print(
        {
            "ok": True,
            "seed": project.seed,
            "project": str(path),
            "versions": sorted(project.versions),
            "cues_per_version": len(project.versions[project.active_version].subtitles),
            "changes": len(project.changes),
        }
    )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    project = load_project(args.project)
    report = run_pipeline(
        project, args.out, write_ground_truth=not args.no_truth
    )
    _json_print(report)
    return 0 if report.get("ok") else 1


def _cmd_verify(args: argparse.Namespace) -> int:
    report = verify_workspace(
        args.workspace,
        project_path=args.project,
        truth_path=args.truth,
        report_path=args.report,
    )
    summary = {
        "ok": report["ok"],
        "state_count": report["state_count"],
        "failed_states": [
            state["state_id"] for state in report["states"] if not state["ok"]
        ],
        "report": args.report
        or str(Path(args.workspace) / "verification_report.json"),
    }
    _json_print(summary)
    return 0 if report["ok"] else 2


def _cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.out)
    project_path = root / "project.json"
    project = generate_project(args.seed)
    save_project(project, project_path)
    run_root = root / "run"
    report = run_pipeline(project, run_root, write_ground_truth=True)
    verification = verify_workspace(run_root)
    _json_print(
        {
            "ok": report.get("ok") and verification.get("ok"),
            "seed": project.seed,
            "project": str(project_path),
            "run": str(run_root),
            "states": report.get("state_count"),
            "final_state": report.get("final_state"),
            "anomalies_final": report.get("anomaly_counts"),
            "consistency": report.get("ok"),
            "verification": verification.get("ok"),
            "diagnostics": str(run_root / "states" / str(report.get("final_state")) / "diagnostics" / "index.html"),
            "verification_report": str(run_root / "verification_report.json"),
        }
    )
    return 0 if report.get("ok") and verification.get("ok") else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m broadcast_subtitle",
        description=(
            "Deterministic multilingual broadcast subtitle bidi shaping, layout, "
            "rendering, incremental relayout and verification."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="generate the seeded sample project")
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument("--out", default="artifacts/sample")
    generate.set_defaults(func=_cmd_generate)

    run = subparsers.add_parser("run", help="run full and incremental subtitle production")
    run.add_argument("--project", required=True)
    run.add_argument("--out", default="artifacts/run")
    run.add_argument("--no-truth", action="store_true")
    run.set_defaults(func=_cmd_run)

    verify = subparsers.add_parser("verify", help="verify incremental output against truth")
    verify.add_argument("--workspace", required=True)
    verify.add_argument("--project")
    verify.add_argument("--truth")
    verify.add_argument("--report")
    verify.set_defaults(func=_cmd_verify)

    demo = subparsers.add_parser("demo", help="generate, produce, diagnose and verify")
    demo.add_argument("--seed", type=int, default=20261129)
    demo.add_argument("--out", default="artifacts/demo")
    demo.set_defaults(func=_cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        args = parser.parse_args(["demo", *(argv or [])])
    try:
        return int(args.func(args))
    except (ValueError, OSError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
