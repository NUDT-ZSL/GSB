"""Command line entry point: generate / validate / all."""

from __future__ import annotations
import argparse
import sys
from pathlib import Path

from .config import DEFAULT_GAP_RANGE, DEFAULT_MINUTES, DEFAULT_SEED, WORKSPACE_ROOT
from .errors import BusinessError
from .generator import generate_scenario
from .model import load_scenario, write_json
from .pipeline import run_all, run_main_pipeline


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seaweed_chain",
        description="海藻养殖观测站多通道遥测快照链合并与读路径裁剪工具",
    )
    sub = parser.add_subparsers(dest="command")

    p_gen = sub.add_parser("generate", help="生成确定性样本 JSON")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--minutes", type=int, default=DEFAULT_MINUTES)
    p_gen.add_argument("--gap-min", type=int, default=DEFAULT_GAP_RANGE[0])
    p_gen.add_argument("--gap-max", type=int, default=DEFAULT_GAP_RANGE[1])
    p_gen.add_argument("--delete-count", type=int, default=None)
    p_gen.add_argument("--out", type=str, default=str(WORKSPACE_ROOT / "data" / "telemetry.json"))

    p_val = sub.add_parser("validate", help="校验场景 JSON 的一致性")
    p_val.add_argument("path", type=str)

    p_all = sub.add_parser("all", help="运行完整流水线并产出全部报告与 SQLite 数据库")
    p_all.add_argument("--root", type=str, default=str(WORKSPACE_ROOT))
    p_all.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_all.add_argument("--minutes", type=int, default=DEFAULT_MINUTES)
    p_all.add_argument("--gap-min", type=int, default=DEFAULT_GAP_RANGE[0])
    p_all.add_argument("--gap-max", type=int, default=DEFAULT_GAP_RANGE[1])
    p_all.add_argument("--delete-count", type=int, default=None)
    p_all.add_argument("--main-only", action="store_true", help="只跑主流水线，跳过旧快照/续作演示")

    return parser


def _print_summary(result: dict) -> None:
    summary = result["main"]["summary"]
    print("=" * 72)
    print("海藻遥测快照链压缩流水线完成")
    print("-" * 72)
    print(f"种子={summary['seed']}  写入数={summary['write_count']}  "
          f"快照版本数={len(summary['snapshot_versions'])}  "
          f"存活={len(summary['live_versions'])} 删除={len(summary['deleted_versions'])}")
    print(f"链层数: 合并前 {summary['layers_before_merge']} -> 合并后 {summary['chain_nodes_after_merge']}")
    print(f"合并操作={summary['merge_ops']}  归属行={summary['ownership_rows']}  "
          f"墓碑回收块={summary['tombstones_reclaimed']}")
    print(f"读请求={summary['read_requests']}  全部逐键一致={summary['comparison_all_match']}  "
          f"差异={summary['mismatched']}")
    totals = summary["cost_totals"]
    print(f"代价合计: 层数 {totals['baseline_layers_total']} -> {totals['pruned_layers_total']} "
          f"({totals['layers_reduction_pct']}% 降幅); "
          f"数据块 {totals['baseline_blocks_total']} -> {totals['pruned_blocks_total']} "
          f"({totals['blocks_reduction_pct']}% 降幅)")
    print(f"瓶颈判断: {summary['bottleneck_assessment']}")
    if "old_sample" in result:
        print(f"需求7 旧快照防误删验证: {'PASS' if result['old_sample']['requirement_7_pass'] else 'FAIL'}")
        print(f"需求6 续作逐块一致/版本重算: {'PASS' if result['resume']['requirement_6_pass'] else 'FAIL'}")
        if "attribution" in result:
            print(f"需求5 三类差异归因注入演示: {'PASS' if result['attribution']['all_classes_demonstrated'] else 'FAIL'}")
    print("-" * 72)
    print("产物:")
    for artifact in summary["artifacts"]:
        print(f"  - {artifact}")
    print("  - data/old_snapshot_verify.json")
    print("  - data/resume_equivalence.json")
    print("  - state/chain.db (SQLite 元数据/归属/引用计数/读计划/合并进度)")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command or "all"
    if command == "all" and not hasattr(args, "root"):
        # Bare `python run.py` behaves like `python run.py all` with defaults.
        args.root = str(WORKSPACE_ROOT)
        args.seed = DEFAULT_SEED
        args.minutes = DEFAULT_MINUTES
        args.gap_min = DEFAULT_GAP_RANGE[0]
        args.gap_max = DEFAULT_GAP_RANGE[1]
        args.delete_count = None
        args.main_only = False
    try:
        if command == "generate":
            scenario = generate_scenario(
                seed=args.seed, minutes=args.minutes,
                gap_range=(args.gap_min, args.gap_max),
                delete_count=args.delete_count,
            )
            path = write_json(args.out, scenario)
            print(f"已生成确定性场景: {path}")
            print(f"writes={len(scenario['writes'])} events={len(scenario['snapshot_events'])}")
            return 0

        if command == "validate":
            scenario = load_scenario(args.path)
            creates = [e["version"] for e in scenario["snapshot_events"] if e["kind"] == "create"]
            print(f"校验通过: {args.path}")
            print(f"writes={len(scenario['writes'])} create_versions={creates}")
            return 0

        if command == "all":
            if args.main_only:
                result = {"main": run_main_pipeline(
                    root=Path(args.root), seed=args.seed, minutes=args.minutes,
                    gap_range=(args.gap_min, args.gap_max), delete_count=args.delete_count,
                )}
            else:
                from .pipeline import run_all
                result = run_all(
                    root=Path(args.root), seed=args.seed, minutes=args.minutes,
                    gap_range=(args.gap_min, args.gap_max),
                    delete_count=args.delete_count,
                )
            _print_summary(result)
            overall = result.get("overall", {})
            if overall and not (
                overall.get("main_comparison_all_match")
                and overall.get("old_snapshot_requirement7_pass")
                and overall.get("resume_requirement6_pass")
                and overall.get("attribution_classes_demonstrated")
            ):
                return 2
            return 0

        parser.error(f"未知命令 {command}")
        return 2
    except BusinessError as exc:
        print(f"业务错误 {exc.code}: {exc.message}", file=sys.stderr)
        if exc.details:
            import json
            print(json.dumps(exc.details, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"文件不存在: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
