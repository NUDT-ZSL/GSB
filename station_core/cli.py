"""命令行入口：run（全流程）/ verify（独立校验）/ restore（快照恢复）。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import ConfigError
from .pipeline import run_pipeline, restore_latest
from .report import console_summary
from .verify import run_verify

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "thresholds.json"
DEFAULT_DB = ROOT / "data" / "station_state.db"
DEFAULT_SNAPSHOT = ROOT / "output" / "snapshot.json"
DEFAULT_OUTDIR = ROOT / "output"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="station_pipeline.py",
        description="建材再利用检测站：探测归一/窗口分级/依赖门禁/交接调度/快照恢复（仅标准库）",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="运行完整分析流水线并写入 SQLite 与 JSON 产物")
    p_run.add_argument("seed_pos", nargs="?", type=int, default=None,
                       help="位置参数：样本种子（等价 --seed）")
    p_run.add_argument("config_pos", nargs="?", default=None,
                       help="位置参数：阈值配置路径（等价 --config）")
    p_run.add_argument("snapshot_pos", nargs="?", default=None,
                       help="位置参数：快照文件路径（等价 --snapshot）")
    p_run.add_argument("--seed", type=int, default=42, help="内置样本生成器随机种子（默认 42）")
    p_run.add_argument("--config", default=str(DEFAULT_CONFIG),
                       help="健康分级阈值配置 JSON 路径（含阈值变更时刻与门禁参数）")
    p_run.add_argument("--snapshot", default=str(DEFAULT_SNAPSHOT),
                       help="快照 JSON 文件输出路径（同时在 SQLite snapshots 表版本化保存）")
    p_run.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库文件路径")
    p_run.add_argument("--outdir", default=str(DEFAULT_OUTDIR), help="JSON/Markdown 报告输出目录")

    p_verify = sub.add_parser("verify", help="独立校验：两次运行比对 + 构造工况复算 + 快照恢复")
    p_verify.add_argument("--seed", type=int, default=42)
    p_verify.add_argument("--config", default=str(DEFAULT_CONFIG))
    p_verify.add_argument("--report", default=str(DEFAULT_OUTDIR / "verify_report.json"))

    p_restore = sub.add_parser("restore", help="从 SQLite 最新快照恢复裁决并校验不变量")
    p_restore.add_argument("--db", default=str(DEFAULT_DB))
    p_restore.add_argument("--snapshot", default=str(DEFAULT_SNAPSHOT),
                           help="可选：与该快照 JSON 文件逐字段比对")
    return parser


def _normalize_argv(argv: list[str] | None) -> list[str]:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        return ["run"]
    if raw[0] not in {"run", "verify", "restore", "-h", "--help"}:
        return ["run"] + raw
    return raw


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(argv))
    if args.command == "run":
        return cmd_run(args)
    if args.command == "verify":
        return cmd_verify(args)
    if args.command == "restore":
        return cmd_restore(args)
    parser.print_help()
    return 2


def cmd_run(args: argparse.Namespace) -> int:
    seed = args.seed_pos if args.seed_pos is not None else args.seed
    config_path = args.config_pos or args.config
    snapshot_path = args.snapshot_pos or args.snapshot
    try:
        result = run_pipeline(
            seed=seed, config=config_path, db_path=args.db,
            snapshot_path=snapshot_path, outdir=args.outdir,
        )
    except ConfigError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    print(console_summary(result))
    print(f"\n报告目录: {args.outdir}")
    print(f"Markdown 报告: {result.paths.get('report')}")
    print(f"SQLite 状态库: {args.db}（快照版本 v{result.snapshot_version}）")
    print(f"快照文件: {snapshot_path}")
    print("\n下一步：")
    print("  python3 station_pipeline.py verify   # 独立校验（确定性/构造工况/快照恢复）")
    print("  python3 station_pipeline.py restore  # 模拟中断重启后从 SQLite 恢复裁决")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    ok, report = run_verify(seed=args.seed, config_path=args.config, report_path=args.report)
    print("=" * 72)
    print("独立校验：构造工况复算 / 两次运行逐字段比对 / 快照恢复")
    print("=" * 72)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        if not check["passed"] and check["detail"]:
            print(f"        详情: {check['detail'][:600]}")
    print("-" * 72)
    print(f"合计 {report['passed']}/{report['total']} 项通过；报告: {args.report}")
    return 0 if ok else 1


def cmd_restore(args: argparse.Namespace) -> int:
    try:
        restored = restore_latest(args.db, args.snapshot)
    except FileNotFoundError as exc:
        print(f"[恢复失败] {exc}", file=sys.stderr)
        return 2
    payload = restored["payload"]
    print("=" * 72)
    print("SQLite 快照恢复（交接服务中断重启场景）")
    print("=" * 72)
    print(f"数据库: {restored['db_path']}")
    print(f"历史快照版本: {restored['versions']} -> 恢复 v{restored['restored_version']}")
    print(f"种子: {payload.get('seed')}；快照生成时刻: {payload.get('created_at')}")
    print(f"已放行实例集合: {restored['released_instances']}")
    print(f"已拦截实例清单: {restored['blocked_instances']}")
    print(f"可调度实例集合: {restored['schedulable_instances']}")
    print("-" * 72)
    for dec in payload["gate_decisions"]:
        dep_state = ",".join(f"{d['dep_id']}:{d['status']}" for d in dec["dependencies"])
        print(f"[{dec['verdict_cn']}] {dec['instance_id']:<18} "
              f"自身分级={dec['self_grade_at_eval_cn']}  依赖就绪=[{dep_state}]")
    if restored["snapshot_file"]:
        print("-" * 72)
        print(f"快照文件比对 {restored['snapshot_file']}: "
              f"{'逐字段一致' if restored['snapshot_file_matches_db'] else '不一致'}")
    if restored["invariant_issues"]:
        print("\n[不变量校验失败]")
        for issue in restored["invariant_issues"]:
            print(f"  - {issue}")
        return 1
    print("\n恢复后裁决不变量全部满足：未重复放行已拦截实例，未误拦已放行实例。")
    return 0


