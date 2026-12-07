"""recwb 命令行入口。

常用命令（在项目根目录、PYTHONPATH=src 或已 pip install -e . 时）：
  python -m recwb.cli generate --seed 20261208 --out data/sample_seed_20261208
  python -m recwb.cli run --data data/sample_seed_20261208 --out output/runs/seed20261208
  python -m recwb.cli reproduce --data data/sample_seed_20261208 --root output/repro
  python -m recwb.cli compare --a output/runs/A --b output/runs/B --report output/compare.json
  python -m recwb.cli acceptance
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .acceptance import run_acceptance
from .config import Config
from .generator import DEFAULT_SEED, generate_dataset, write_dataset
from .pipeline import run_pipeline
from .repro import compare_runs, run_reproduce


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="recwb",
        description="职业技能训练基地离线学习资源推荐评价工作台",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成确定性样本（练习/资源/曝光+真值）")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子")
    p_gen.add_argument("--out", type=str, default=None, help="输出目录")
    p_gen.add_argument("--inject", type=str, default=None,
                       help="退化样本注入参数：JSON 字符串或 JSON 文件路径")

    p_run = sub.add_parser("run", help="对样本目录执行完整评价流程")
    p_run.add_argument("--data", type=str, required=True, help="样本目录")
    p_run.add_argument("--config", type=str, default=None, help="配置 JSON（默认 configs/default.json）")
    p_run.add_argument("--out", type=str, default="output/runs/latest", help="运行产物目录")

    p_repro = sub.add_parser("reproduce", help="同样本同配置双跑并逐项核对")
    p_repro.add_argument("--data", type=str, required=True)
    p_repro.add_argument("--config", type=str, default=None)
    p_repro.add_argument("--root", type=str, default="output/repro", help="双跑与报告根目录")

    p_cmp = sub.add_parser("compare", help="比对两个历史运行目录的明细一致性")
    p_cmp.add_argument("--a", type=str, required=True)
    p_cmp.add_argument("--b", type=str, required=True)
    p_cmp.add_argument("--report", type=str, default=None, help="比对报告 JSON 输出路径")

    p_acc = sub.add_parser("acceptance", help="运行题面验收场景并输出核对结果")
    p_acc.add_argument("--report", type=str, default="output/acceptance_report.json")
    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    out = args.out or f"data/sample_seed_{args.seed}"
    bundle = generate_dataset(args.seed, args.inject)
    target = write_dataset(bundle, out)
    counts = bundle["meta"]["counts"]
    print(f"[generate] seed={args.seed} 输出目录: {target.resolve()}")
    print(f"[generate] 技能 {counts['skills']} / 资源 {counts['resources']} / "
          f"学员 活跃{counts['active_students']}+冷启动{counts['cold_students']} / "
          f"练习 {counts['practice_rows']} / 曝光 {counts['exposure_rows']} / "
          f"注入坏记录 练习{counts['bad_practice_rows']}、目录{counts['bad_resource_rows']}、"
          f"曝光{counts['bad_exposure_rows']}")
    if args.inject:
        print(f"[generate] 注入参数: {args.inject}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = Config.load(args.config)
    result = run_pipeline(args.data, config=config, run_dir=args.out)
    summary = result.summary
    print(f"[run] 完成: {result.run_dir.resolve()}")
    print(f"[run] 配置哈希 {config.config_hash()}；样本 {summary['counts']['samples']} "
          f"(活跃 {summary['counts']['active_samples']} / 冷启动 {summary['counts']['cold_start_samples']})；"
          f"隔离 {summary['counts']['quarantine']} 条；屏蔽事件 {summary['counts']['masked_events']} 条；"
          f"关联 {summary['counts']['associations']} 条；候选得分行 {summary['counts']['candidate_rows']}")
    our = summary["overall_metrics"]["our"]
    base = summary["overall_metrics"]["hot_baseline"]
    print(f"[run] 我方  coverage@k={our['coverage_at_k']:.4f} "
          f"CI[{our['coverage_ci'][0]:.4f},{our['coverage_ci'][1]:.4f}] "
          f"NDCG@k={our['ndcg_at_k']:.4f} CI[{our['ndcg_ci'][0]:.4f},{our['ndcg_ci'][1]:.4f}]")
    print(f"[run] 热门基线 coverage@k={base['coverage_at_k']:.4f} NDCG@k={base['ndcg_at_k']:.4f}")
    print(f"[run] 教员报告: {(result.run_dir / 'report.md').resolve()}")
    return 0


def cmd_reproduce(args: argparse.Namespace) -> int:
    config = Config.load(args.config)
    report = run_reproduce(args.data, config, args.root)
    comp = report["comparison"]
    print(f"[reproduce] 双跑目录: {Path(args.root).resolve()}/run_a 与 run_b")
    print(f"[reproduce] 排序样本核对 {comp['ranking_samples_compared']} 个；"
          f"分层行 {comp['stratified_rows_compared']}；样本指标 {comp['sample_metrics_rows_compared']}；"
          f"归因行 {comp['attribution_rows_compared']}；漂移 {comp['drift_count']} 条")
    print(f"[reproduce] 报告: {Path(args.root).resolve() / 'reproducibility_report.json'}")
    if report["identical"]:
        print("[reproduce] PASS：同一固定样本与配置下排序序列与分层指标逐项一致")
        return 0
    print("[reproduce] FAIL：存在漂移，见 comparison_report.json 与 detail_comparison.csv")
    return 1


def cmd_compare(args: argparse.Namespace) -> int:
    report = compare_runs(args.a, args.b, args.report)
    print(f"[compare] A={args.a}")
    print(f"[compare] B={args.b}")
    print(f"[compare] 排序样本 {report['ranking_samples_compared']}，"
          f"分层行 {report['stratified_rows_compared']}，漂移 {report['drift_count']} 条")
    if args.report:
        print(f"[compare] 报告: {Path(args.report).resolve()}")
    if report["identical"]:
        print("[compare] PASS：历史明细按学员与技能点逐项一致")
        return 0
    for entry in report["drift_entries"][:20]:
        print(f"[compare] DRIFT: {entry}")
    return 1


def cmd_acceptance(args: argparse.Namespace) -> int:
    report = run_acceptance(args.report)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[acceptance] [{mark}] {check['name']} :: {check['detail']}")
    print(f"[acceptance] 合计 {report['passed_checks']}/{report['total_checks']} 通过；"
          f"报告: {Path(args.report).resolve()}")
    metrics = report["default_sample_metrics"]
    print(f"[acceptance] 默认样本真值核对：我方 coverage={metrics['our_coverage']} "
          f"NDCG={metrics['our_ndcg']}；基线 coverage={metrics['baseline_coverage']} "
          f"NDCG={metrics['baseline_ndcg']}；双跑漂移={metrics['drift_count']}")
    return 0 if report["all_passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": cmd_generate,
        "run": cmd_run,
        "reproduce": cmd_reproduce,
        "compare": cmd_compare,
        "acceptance": cmd_acceptance,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
