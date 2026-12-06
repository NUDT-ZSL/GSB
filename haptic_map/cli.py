"""Command-line entry points for generation, adjudication, and acceptance."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .acceptance import run_acceptance
from .engine import run_scenario
from .generator import DEFAULT_SEED, generate_scenario
from .replay import compare_traces, simulate_scenario
from .reporting import write_all
from .scenario import write_json


def cmd_generate(args: argparse.Namespace) -> int:
    result = generate_scenario(args.seed, args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    scenario_dir = Path(args.scenario)
    output_dir = Path(args.output)
    result = run_scenario(scenario_dir)
    paths = write_all(result, output_dir)

    comparison: dict[str, Any] | None = None
    if not args.no_replay_check:
        replay_trace = simulate_scenario(scenario_dir)
        comparison = compare_traces(result.trace, replay_trace)
        write_json(output_dir / "replay_trace.json", replay_trace)
        write_json(output_dir / "replay_comparison.json", comparison)

        summary_path = paths["run_summary"]
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["replay_check"] = {
            "status": comparison["status"],
            "match": comparison["match"],
            "compared_ticks": comparison["compared_ticks"],
            "compared_decision_events": comparison["compared_decision_events"],
            "compared_ledger_entries": comparison["compared_ledger_entries"],
            "first_difference": comparison["first_difference"],
        }
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    capacity = json.loads(paths["capacity_report_json"].read_text(encoding="utf-8"))
    print(
        json.dumps(
            {
                "output_dir": str(output_dir),
                "counts": capacity["counts"],
                "ledger_invariant_holds": capacity["ledger_conservation"]["ledger_invariant_holds"],
                "replay": comparison,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if comparison is not None and not comparison["match"]:
        return 1
    return 0


def cmd_acceptance(_args: argparse.Namespace) -> int:
    report = run_acceptance()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["all_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="haptic_map",
        description="确定性触觉地图更新裁决、账本、重放核对与容量报告工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子场景")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--output", type=Path, default=None)
    generate_parser.set_defaults(func=cmd_generate)

    run_parser = subparsers.add_parser("run", help="运行主裁决程序并输出报告")
    run_parser.add_argument("--scenario", required=True, type=Path)
    run_parser.add_argument("--output", required=True, type=Path)
    run_parser.add_argument("--no-replay-check", action="store_true", help="不自动运行内置独立重放核对")
    run_parser.set_defaults(func=cmd_run)

    acceptance_parser = subparsers.add_parser("acceptance", help="运行三类构造样本与守恒验收")
    acceptance_parser.set_defaults(func=cmd_acceptance)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
