"""命令行入口：本地可反复运行的合并裁决内核。"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .pipeline import consistency_check, run_pipeline, write_report


def _print_summary(report: dict) -> None:
    graph = report["dependency_graph"]
    schedule = report["merge_schedule"]
    print(
        f"依赖图：节点 {graph['node_count']} 个、边 {graph['edge_count']} 条；"
        f"循环批次 {report['cycle_detection']['cyclic_batches'] or '无'}"
    )
    blocked = [
        batch_id
        for batch_id, info in report["readiness"].items()
        if info["status"] == "blocked"
    ]
    print(f"合并完成 {len(schedule['merged_order'])} 个批次，阻塞 {len(blocked)} 个：{blocked or '无'}")
    print(f"统一制品 {len(report['unified_artifacts'])} 个")
    promoted = [item["artifact"] for item in report["promotion_ledger"] if item["promoted"]]
    held = [item["artifact"] for item in report["promotion_ledger"] if not item["promoted"]]
    print(f"提升正式版 {len(promoted)} 个：{promoted or '无'}；待提升 {len(held)} 个：{held or '无'}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="离线巡检批次合并裁决内核（依赖诊断 / 合并顺序 / 提升裁决 / 断点续算）"
    )
    parser.add_argument("--input-dir", default="batch_inputs", help="离线批次清单目录")
    parser.add_argument("--rules-dir", default="rules", help="合并规则配置目录")
    parser.add_argument("--db", default="artifacts/merge_state.sqlite3", help="SQLite 检查点文件")
    parser.add_argument("--report", default="artifacts/merge_report.json", help="裁决报告输出路径")
    parser.add_argument(
        "--mode",
        choices=("full", "interrupt", "resume", "resume-check"),
        default="resume-check",
        help=(
            "full=全量重跑；interrupt=从零运行并在 --stop-after 轮后中断；"
            "resume=从检查点续算；resume-check=全量+中断+续算并输出一致性核对（默认）"
        ),
    )
    parser.add_argument("--stop-after", type=int, default=3, help="interrupt 模式下中断前执行的合并轮数")
    parser.add_argument("--full-report", default="artifacts/full_run_report.json", help="全量报告路径")
    parser.add_argument("--resume-report", default="artifacts/resumed_report.json", help="续算报告路径")
    parser.add_argument("--check-report", default="artifacts/consistency_report.json", help="一致性核对报告路径")
    args = parser.parse_args(argv)

    if args.mode == "full":
        report = run_pipeline(args.input_dir, args.rules_dir, args.db, fresh=True)
        write_report(report, args.report)
        _print_summary(report)
        print(f"报告已写入 {args.report}")
        return 0

    if args.mode == "interrupt":
        report = run_pipeline(
            args.input_dir, args.rules_dir, args.db, stop_after=args.stop_after, fresh=True
        )
        write_report(report, args.report)
        print(
            f"已在 {len(report['merge_schedule']['merged_order'])} 轮后中断，"
            f"检查点写入 {args.db}"
        )
        return 0

    if args.mode == "resume":
        report = run_pipeline(args.input_dir, args.rules_dir, args.db, fresh=False)
        write_report(report, args.report)
        _print_summary(report)
        print(f"续算完成，报告已写入 {args.report}")
        return 0

    # resume-check：独立全量重跑 + 中断样本 + 断点续算，逐字段核对。
    full_report = run_pipeline(args.input_dir, args.rules_dir, args.db, fresh=True)
    write_report(full_report, args.full_report)

    run_pipeline(
        args.input_dir,
        args.rules_dir,
        args.db,
        stop_after=args.stop_after,
        fresh=True,
    )
    resumed_report = run_pipeline(args.input_dir, args.rules_dir, args.db, fresh=False)
    write_report(resumed_report, args.resume_report)

    check = consistency_check(full_report, resumed_report)
    write_report(check, args.check_report)
    _print_summary(resumed_report)
    if check["identical"]:
        print(
            f"一致性核对通过：{len(check['compared_sections'])} 个报告区段逐字段一致；"
            f"中断点为第 {args.stop_after} 轮"
        )
    else:
        print(f"一致性核对失败，差异 {check['mismatch_count']} 处，详见 {args.check_report}")
        return 1
    print(f"全量报告 {args.full_report}；续算报告 {args.resume_report}；核对报告 {args.check_report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
