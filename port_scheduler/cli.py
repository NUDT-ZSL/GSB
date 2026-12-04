from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .checker import check_run
from .engine import run_scenario
from .generator import (
    SUPPORTED_PROFILES,
    build_scenario,
    generate_samples,
)
from .util import load_json, write_json, write_jsonl


def _add_generation_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument(
        "--profile",
        choices=SUPPORTED_PROFILES,
        default="hard_block",
    )
    parser.add_argument("--domains", type=int)
    parser.add_argument("--nodes-per-domain", type=int)
    parser.add_argument("--capacity", type=int)
    parser.add_argument("--rollout-count", type=int)
    parser.add_argument("--skew-level", type=int, default=1)


def _persist_run(out_dir: Path, raw_scenario: dict[str, Any], result: dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / "scenario.json", raw_scenario)
    write_json(out_dir / "run.json", result)
    write_json(out_dir / "normalized.json", result["normalized"])
    write_json(out_dir / "validation.json", result["validation"])
    write_json(out_dir / "snapshots.json", result["snapshots"])
    write_jsonl(out_dir / "snapshots.jsonl", result["snapshots"])
    write_json(out_dir / "decisions.json", result["decisions"])
    write_json(out_dir / "bindings.json", result["bindings"])
    write_json(
        out_dir / "ledger.json",
        [
            {
                "step": snapshot["step"],
                "t": snapshot["t"],
                "groups": snapshot["groups"],
                "skewChanges": snapshot["skewChanges"],
            }
            for snapshot in result["snapshots"]
        ],
    )
    write_json(out_dir / "attribution.json", result["attribution"])
    write_json(
        out_dir / "label_issues.json",
        result["summary"].get("labelIssues", []),
    )
    write_json(
        out_dir / "rebalance.json",
        result["rebalanceSuggestions"],
    )
    write_json(out_dir / "summary.json", result["summary"])
    write_json(
        out_dir / "manifest.json",
        {
            "schemaVersion": 1,
            "files": [
                "scenario.json",
                "run.json",
                "normalized.json",
                "validation.json",
                "snapshots.json",
                "snapshots.jsonl",
                "decisions.json",
                "bindings.json",
                "ledger.json",
                "attribution.json",
                "label_issues.json",
                "rebalance.json",
                "summary.json",
            ],
        },
    )


def _print_validation_errors(errors: list[dict[str, Any]]) -> None:
    for error in errors:
        print(
            f"validation error: {error.get('path')}: "
            f"{error.get('message')} [{error.get('code')}]",
            file=sys.stderr,
        )


def _command_run(args: argparse.Namespace) -> int:
    if args.scenario:
        scenario_path = Path(args.scenario)
        try:
            raw = load_json(scenario_path)
        except Exception as exc:
            print(f"cannot read scenario {scenario_path}: {exc}", file=sys.stderr)
            return 2
    else:
        try:
            raw = build_scenario(
                seed=args.seed,
                profile=args.profile,
                domains=args.domains,
                nodes_per_domain=args.nodes_per_domain,
                capacity=args.capacity,
                rollout_count=args.rollout_count,
                skew_level=args.skew_level,
            )
        except ValueError as exc:
            print(f"generator error: {exc}", file=sys.stderr)
            return 2
    if not isinstance(raw, dict):
        print("scenario root must be a JSON object", file=sys.stderr)
        return 2
    result = run_scenario(raw)
    out_dir = Path(args.out)
    _persist_run(out_dir, raw, result)
    validation_errors = result["validation"]["errors"]
    if validation_errors:
        _print_validation_errors(validation_errors)
    summary = result["summary"]
    print(
        f"run: wrote {len(result['snapshots'])} snapshot(s), "
        f"{len(result['decisions'])} decision(s), "
        f"{len(result['bindings'])} final binding(s) to {out_dir}"
    )
    if summary["pendingPods"]:
        print(
            f"run: {len(summary['pendingPods'])} pod(s) remain pending; "
            f"branches={','.join(summary['branchFindings']) or 'none'}"
        )
    return 2 if validation_errors else 0


def _command_check(args: argparse.Namespace) -> int:
    try:
        code, differences = check_run(args.scenario, args.run_dir)
    except Exception as exc:
        print(f"checker input error: {exc}", file=sys.stderr)
        return 2
    if code == 0:
        print("checker: OK (bindings, counts, and rejected domains match)")
        return 0
    print(f"checker: {len(differences)} difference(s) found", file=sys.stderr)
    for row in differences[:80]:
        print(f"- {row}", file=sys.stderr)
    if len(differences) > 80:
        print(
            f"- ... {len(differences) - 80} more difference(s) omitted",
            file=sys.stderr,
        )
    return code


def _command_generate(args: argparse.Namespace) -> int:
    try:
        generated = generate_samples(
            out_dir=args.out_dir,
            seed=args.seed,
            profiles=args.profiles,
            domains=args.domains,
            nodes_per_domain=args.nodes_per_domain,
            capacity=args.capacity,
            rollout_count=args.rollout_count,
            skew_level=args.skew_level,
        )
    except ValueError as exc:
        print(f"generator error: {exc}", file=sys.stderr)
        return 2
    for item in generated:
        print(f"generated {item['profile']}: {item['scenario']}")
    return 0


def _command_demo(args: argparse.Namespace) -> int:
    sample_dir = Path(args.samples)
    artifact_dir = Path(args.out_dir)
    generated = generate_samples(
        out_dir=sample_dir,
        seed=args.seed,
        profiles=list(SUPPORTED_PROFILES),
    )
    failures = 0
    report_rows: list[dict[str, Any]] = []
    for item in generated:
        run_out = artifact_dir / item["profile"]
        raw = load_json(Path(item["scenario"]))
        truth = load_json(Path(item["truth"]))
        result = run_scenario(raw)
        _persist_run(run_out, raw, result)
        code, differences = check_run(item["scenario"], run_out)
        expected_branches = truth.get("expectedBranches", [])
        actual_branches = result["summary"]["branchFindings"]
        truth_branch_match = all(
            branch in actual_branches for branch in expected_branches
        )
        if not truth_branch_match:
            failures += 1
        report_rows.append(
            {
                "profile": item["profile"],
                "scenario": item["scenario"],
                "runDir": str(run_out),
                "checkExitCode": code,
                "differences": differences,
                "branchFindings": actual_branches,
                "expectedBranches": expected_branches,
                "truthBranchMatch": truth_branch_match,
                "pendingPods": [
                    row["pod"] for row in result["summary"]["pendingPods"]
                ],
            }
        )
        print(
            f"demo {item['profile']}: snapshots={len(result['snapshots'])} "
            f"decisions={len(result['decisions'])} "
            f"branches={','.join(result['summary']['branchFindings']) or 'none'} "
            f"truth={'ok' if truth_branch_match else 'mismatch'} "
            f"check={code}"
        )
        if code != 0:
            failures += 1
            for row in differences[:10]:
                print(f"  - {row}", file=sys.stderr)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        artifact_dir / "acceptance_report.json",
        {
            "schemaVersion": 1,
            "seed": args.seed,
            "profiles": report_rows,
            "allChecksPassed": failures == 0,
        },
    )
    return 0 if failures == 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="schedule_kernel.py",
        description=(
            "Deterministic topology-spread scheduling kernel for harbor berth work "
            "platforms."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="schedule a scenario and persist all accounting artifacts"
    )
    run_parser.add_argument("--scenario", help="input scenario JSON")
    _add_generation_options(run_parser)
    run_parser.add_argument(
        "--out", default="artifacts/last-run", help="local output directory"
    )
    run_parser.set_defaults(func=_command_run)

    check_parser = subparsers.add_parser(
        "check", help="independently recompute and compare a run"
    )
    check_parser.add_argument("--scenario", required=True)
    check_parser.add_argument("--run-dir", required=True)
    check_parser.set_defaults(func=_command_check)

    generate_parser = subparsers.add_parser(
        "generate", help="generate deterministic local sample scenarios"
    )
    generate_parser.add_argument("--out-dir", default="samples")
    generate_parser.add_argument(
        "--profiles",
        nargs="+",
        choices=SUPPORTED_PROFILES,
        default=list(SUPPORTED_PROFILES),
    )
    generate_parser.add_argument("--seed", type=int, default=20261204)
    generate_parser.add_argument("--domains", type=int)
    generate_parser.add_argument("--nodes-per-domain", type=int)
    generate_parser.add_argument("--capacity", type=int)
    generate_parser.add_argument("--rollout-count", type=int)
    generate_parser.add_argument("--skew-level", type=int, default=1)
    generate_parser.set_defaults(func=_command_generate)

    demo_parser = subparsers.add_parser(
        "demo", help="generate, run, and check all built-in acceptance profiles"
    )
    demo_parser.add_argument("--seed", type=int, default=20261204)
    demo_parser.add_argument("--samples", default="samples")
    demo_parser.add_argument("--out-dir", default="artifacts")
    demo_parser.set_defaults(func=_command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
