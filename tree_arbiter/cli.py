from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .edgecases import run_builtin_edge_cases
from .generator import DEFAULT_SEED, generate_fixtures
from .pipeline import run_pipeline

REPO_ROOT = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tree-arbiter",
        description="城市树木巡检会话—资源归一、状态机裁决、释放记录与残留检测内核（仅标准库）。",
    )
    parser.add_argument("--root", default=str(REPO_ROOT), help="项目根目录，默认为包所在仓库根")
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="生成确定性事件、真值与协调台账")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--out", default=None)

    run_parser = subparsers.add_parser("run", help="运行三版本裁决并落盘报告")
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    check_parser = subparsers.add_parser("check", help="运行参考判定器比对与人工边界样本")
    check_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    selftest_parser = subparsers.add_parser("selftest", help="只运行内置边界样本")
    selftest_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)

    all_parser = subparsers.add_parser("all", help="生成固定种子输入后运行完整流水线与核对")
    all_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    return parser


def _print_edge_results(results) -> None:
    for result in results:
        print(f"[{'PASS' if result.ok else 'FAIL'}] {result.name}")
        print(f"  {result.detail}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "all"
    root = Path(args.root)

    if command == "generate":
        output_dir = Path(args.out) if args.out else root / "data"
        paths = generate_fixtures(output_dir, args.seed)
        for name, path in paths.items():
            print(f"generated {name}: {path}")
        return 0

    if command == "selftest":
        results = run_builtin_edge_cases()
        _print_edge_results(results)
        return 0 if all(result.ok for result in results) else 1

    if command == "all":
        generate_fixtures(root / "data", args.seed)
        print(f"generated deterministic fixtures with seed={args.seed}")

    outcome = run_pipeline(root, seed=args.seed)
    print(f"pipeline output: {outcome.output_dir}")
    for run in outcome.runs:
        status = "PASS" if run.comparison.ok else "FAIL"
        first = run.comparison.first_mismatch
        first_text = "NONE" if first is None else (
            f"session={first.session_id} event_seq={first.event_seq} field={first.field} basis={first.basis}"
        )
        print(
            f"[{status}] {run.label}: sessions={run.comparison.checked_sessions} "
            f"events={run.comparison.checked_events} releases={run.comparison.checked_releases} "
            f"residual={run.residual.residual_count} first_mismatch={first_text}"
        )
    print(
        f"cross-version consistent={outcome.cross_report.consistent} "
        f"semantic_mismatches={outcome.cross_report.semantic_mismatch_count} "
        f"explainable_surface_differences={outcome.cross_report.explainable_surface_count}"
    )
    _print_edge_results(outcome.edge_results)
    print(f"overall: {'PASS' if outcome.ok else 'FAIL'}")
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main())
