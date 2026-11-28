"""命令行入口。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .constants import (
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_DB,
    DEFAULT_FIXTURE_DIR,
    DEFAULT_SEED,
)
from .runner import WeatherRepairRunner


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="weather-repair",
        description="跨区气象多副本版本修复、并发裁决与一致性核对",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("run", "status"),
        default="run",
        help="run 执行或续算；status 只输出已持久化状态",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="确定性生成种子")
    parser.add_argument("--db", default=DEFAULT_DB, help="SQLite 数据库路径")
    parser.add_argument("--fixtures", default=DEFAULT_FIXTURE_DIR, help="输入夹具目录")
    parser.add_argument("--reports", default=DEFAULT_ARTIFACT_DIR, help="报告输出目录")
    parser.add_argument("--reset", action="store_true", help="删除数据库与报告后重跑")
    parser.add_argument(
        "--max-action-writes",
        type=int,
        default=None,
        help="本次最多提交多少个修复动作，用于演示中断续算",
    )
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 摘要")
    return parser


def _print_human(report: dict[str, Any]) -> None:
    summary = report["summary"]
    print("区域气象多副本观测修复")
    print(f"种子: {report['seed']}  DB: {report['db_path']}")
    print(
        "阶段: "
        + ("全部完成" if report["all_phases_complete"] else f"暂停于 {report['paused_at']}")
    )
    print(
        f"版本: {summary['accepted_write_versions']} 个写入版本, "
        f"{summary['derived_merge_versions']} 个合并版本"
    )
    print(
        f"拒绝: {sum(summary['rejection_counts'].values())} 条 "
        f"{summary['rejection_counts']}"
    )
    print(
        f"初始诊断: 落后 {summary['initial_lagging']}, "
        f"并发 {summary['initial_concurrent']}, "
        f"不可读 {summary['initial_unreadable']}"
    )
    print(
        f"修复动作: 读修复 {summary['read_repairs']}, "
        f"冲突 {summary['conflicts']}, "
        f"合并写回 {summary['conflict_replica_writebacks']} 副本次"
    )
    print(
        f"一致性: 恢复前 {'通过' if summary['consistency_before_recovery_ok'] else '未通过'}, "
        f"最终 {'通过' if summary['final_consistency_ok'] else '未通过'}"
    )
    print(
        f"分区恢复: {summary['recovery_affected_records']} 条受影响记录, "
        f"重做偏序 {summary.get('recovery_comparison_count', 0)} 对, "
        f"重做读修复 {summary['recovery_read_repairs']}, "
        f"恢复冲突 {summary['recovery_conflicts']}, "
        f"增量=全量 {'是' if summary['incremental_full_equal'] else '否'}, "
        f"未受影响时段不变 {'是' if summary['unaffected_unchanged'] else '否'}"
    )
    print(f"报告: {Path(report['artifact_dir']) / 'report.json'}")
    if not report["all_phases_complete"]:
        print("本次因动作预算暂停；再次运行同一命令会从已提交动作之后续算。")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with WeatherRepairRunner(
        seed=args.seed,
        db_path=args.db,
        fixture_dir=args.fixtures,
        artifact_dir=args.reports,
        reset=args.reset,
        max_action_writes=args.max_action_writes,
    ) as runner:
        if args.command == "status":
            report = runner.build_report()
            runner.write_artifacts(report)
        else:
            report = runner.run()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_human(report)
    return 0
