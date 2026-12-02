"""Command line interface: ``python3 -m port_drill [run|generate|selftest]``."""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path

from . import __version__
from .config import PlanError
from .pipeline import regenerate_sample, run_pipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m port_drill",
        description="港口夜间缆绳报警跨区作业演练编排内核（仅标准库）",
    )
    parser.add_argument("--version", action="version", version=f"port_drill {__version__}")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="读取 plan.json 与三类输入，执行完整编排并写出 output/")
    run_parser.add_argument("--plan", default=None, help="plan.json 路径（默认向上查找）")
    run_parser.add_argument("--output-dir", default=None, help="覆盖 plan.paths.output_dir")
    run_parser.add_argument(
        "--regenerate-inputs",
        action="store_true",
        help="先按种子重新生成三类输入文件再运行",
    )

    gen_parser = sub.add_parser("generate", help="按 plan.json 的固定种子（重新）生成依赖登记/缆绳事件/窗口约束")
    gen_parser.add_argument("--plan", default=None)
    gen_parser.add_argument(
        "--init-plan",
        action="store_true",
        help="在当前目录按内置确定性构造写入 plan.json（含两组候选序列），并生成输入文件",
    )
    gen_parser.add_argument(
        "--force-plan",
        action="store_true",
        help="与 --init-plan 配合：覆盖已存在的 plan.json",
    )

    sub.add_parser("selftest", help="运行内置 unittest 真值核对与边界/诊断用例")
    return parser


def _print_run_summary(result: dict) -> None:
    v = result["verification"]
    print("=" * 72)
    print("port_drill 演练编排完成")
    print(f"输出目录: {result['output_dir']}")
    print(
        f"输入校验: {result['validation']['status']} "
        f"(拒绝 {result['validation']['rejection_count']} 项); "
        f"可识别性诊断 {result['diagnostics']['diagnostic_count']} 条"
    )
    print(
        f"参考核对: {'一致 ✅' if v['match'] else '不一致 ❌'} "
        f"(事件 {v['checked_event_count']}, 时刻 {v.get('checked_moment_count', 0)}, "
        f"服务 {v['checked_service_count']}, 事件差异 {v['event_set_difference_count']}, "
        f"时刻差异 {v.get('moment_set_difference_count', 0)}, 区间差异 {v['interval_table_difference_count']})"
    )
    if v["first_mismatch"]:
        print(f"首个不一致: {v['first_mismatch']}")
    print(f"受影响服务: {', '.join(result['impact']['affected_services'])}")
    print(f"合并区间总停摆跨度: {result['impact']['downtime_ticks']} tick")
    for score in result["score_results"]:
        print(
            f"  候选 {score['group_id']}: 总分 {score['total_score']:.4f} "
            f"(停摆 {score['components']['downtime']['component_score']:.4f}, "
            f"覆盖 {score['components']['coverage']['component_score']:.4f}, "
            f"成功率 {score['components']['switch_success']['component_score']:.4f}) "
            f"冲突 {score['raw_conflict_count']} -> 残余 {score['residual_conflict_count']}"
        )
    comparison = result["comparison"]
    delta = comparison["delta_alpha_minus_beta"]
    print(
        f"两组差值(Alpha-Beta): 总分 {delta['total_score']:+.4f}; "
        f"停摆 {delta['downtime_component']:+.4f}; 覆盖 {delta['coverage_component']:+.4f}; "
        f"成功率 {delta['switch_success_component']:+.3f}"
    )
    print(f"推荐执行: {comparison['recommended_group']}")
    print("-" * 72)
    print("产物: validation_report.json / identifiability_diagnostics.json / "
          "affected_sets.json / interval_table.json / verification_report.json / "
          "boundary_adjudications.json / drill_timeline.json / conflicts.json / "
          "scores.json / candidate_comparison.json / run_summary.json / summary.md / run_manifest.json")
    print("=" * 72)


def run_selftest() -> int:
    tests_dir = Path(__file__).resolve().parent.parent / "tests"
    loader = unittest.TestLoader()
    if tests_dir.is_dir():
        suite = loader.discover(start_dir=str(tests_dir), pattern="test_*.py")
    else:  # pragma: no cover
        suite = loader.loadTestsFromName("tests")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    subcommands = {"run", "generate", "selftest"}
    if raw_argv and raw_argv[0] not in subcommands and not any(
        token in ("-h", "--help", "--version") for token in raw_argv
    ):
        raw_argv = ["run", *raw_argv]
    parser = _build_parser()
    args = parser.parse_args(raw_argv)
    command = args.command or "run"
    try:
        if command == "selftest":
            return run_selftest()
        if command == "generate":
            generated = regenerate_sample(getattr(args, "plan", None),
                                          init_plan=getattr(args, "init_plan", False),
                                          force_plan=getattr(args, "force_plan", False))
            if "plan" in generated and isinstance(generated["plan"], Path):
                print(f"plan.json: {generated['plan']}")
            if generated.get("plan_unchanged"):
                print("plan.json 已存在，保持不变（如需覆盖请加 --force-plan）")
            for key, path in generated["inputs"].items():
                print(f"已生成 {key}: {path}")
            return 0
        result = run_pipeline(
            plan_path=getattr(args, "plan", None),
            output_dir=getattr(args, "output_dir", None),
            regenerate_inputs=bool(getattr(args, "regenerate_inputs", False)),
        )
    except PlanError as exc:
        print(f"[plan 错误] {exc}", file=sys.stderr)
        return 2
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"[运行失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    _print_run_summary(result)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
