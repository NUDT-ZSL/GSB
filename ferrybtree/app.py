"""命令行应用编排：生成样本、运行内核、人工分支验收、重跑一致性核对。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .acceptance import run_rerun_check
from .btree import BTreeConfig
from .generator import DEFAULT_SEED
from .manual_cases import run_manual_suite
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="渡轮验票事件 B+Tree 离线索引内核：逐次分裂/借用/合并、路径留存与独立对账",
    )
    parser.add_argument("--workspace", default=".", help="工作区根目录（默认当前目录）")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定整数种子")
    parser.add_argument("--leaf-capacity", type=int, default=6, help="叶页容量上限")
    parser.add_argument("--internal-capacity", type=int, default=4, help="内部页分隔键容量")
    parser.add_argument("--fill-factor", type=float, default=0.5, help="分裂/下溢填充因子")
    parser.add_argument("--skip-rerun", action="store_true", help="跳过重跑逐项一致性核对")
    parser.add_argument("--quiet", action="store_true", help="只输出汇总，不打印每个操作")
    return parser


def run_all(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    workspace = Path(args.workspace).resolve()
    if not workspace.exists():
        print(f"工作区不存在：{workspace}", file=sys.stderr)
        return 2

    config = BTreeConfig(
        leaf_capacity=args.leaf_capacity,
        internal_capacity=args.internal_capacity,
        fill_factor=args.fill_factor,
    )
    echo = None if args.quiet else print

    print("=" * 78)
    print(f"渡轮验票 B+Tree 内核  workspace={workspace}  seed={args.seed}")
    print(f"配置：leaf_cap={config.leaf_capacity} internal_cap={config.internal_capacity} "
          f"fill={config.fill_factor} leaf_min={config.leaf_min_keys} "
          f"internal_min={config.internal_min_keys}")
    print("=" * 78)

    summary = run_pipeline(
        workspace, seed=args.seed, config=config, out_dirname="output", echo=echo
    )

    print("\n[验收] 人工构造页满/低填充/跨页查询样本 ...")
    manual_report = run_manual_suite(workspace, workspace / "output" / "manual_cases_report.json")
    for case in manual_report["cases"]:
        status = "PASS" if case["passed"] else "FAIL"
        print(
            f"  [{status}] {case['case_id']}: 事件 {case['event_counts']} "
            f"最终树高 {case['final_height']}"
        )
        for message in case["messages"]:
            print(f"        {message}")

    rerun_report = None
    if not args.skip_rerun:
        print("\n[验收] 固定种子重跑并逐项比对快照与日志 ...")
        rerun_report = run_rerun_check(workspace, args.seed, config, echo=None)
        print(f"  [{'PASS' if rerun_report['equal'] else 'FAIL'}] 重跑产物逐项一致：{rerun_report['equal']}")
        for mismatch in rerun_report["mismatches"]:
            print(f"        {mismatch}")

    canonical_ok = (
        summary["status"] == "COMPLETED"
        and summary["validation"]["all_passed"]
        and summary["reference"]["all_equal"]
    )
    manual_ok = manual_report["all_passed"]
    rerun_ok = rerun_report is None or rerun_report["equal"]
    passed = canonical_ok and manual_ok and rerun_ok

    acceptance_report = {
        "workspace": str(workspace),
        "seed": args.seed,
        "config": config.to_dict(),
        "overall_passed": passed,
        "checks": {
            "canonical_sequence": {
                "passed": canonical_ok,
                "status": summary["status"],
                "operations_executed": summary["operations"]["total_executed"],
                "validation_all_passed": summary["validation"]["all_passed"],
                "first_validation_failure": summary["validation"]["first_failure_op_seq"],
                "reference_all_equal": summary["reference"]["all_equal"],
                "first_reference_mismatch": summary["reference"]["first_mismatch_op_seq"],
                "tree": summary["tree"],
                "input_errors": summary["input"],
            },
            "manual_branch_samples": {
                "passed": manual_ok,
                "case_count": manual_report["case_count"],
                "cases": [
                    {
                        "case_id": case["case_id"],
                        "passed": case["passed"],
                        "event_counts": case["event_counts"],
                        "messages": case["messages"],
                    }
                    for case in manual_report["cases"]
                ],
            },
            "fixed_seed_rerun": {
                "passed": rerun_ok,
                "equal": rerun_report["equal"] if rerun_report else None,
                "mismatches": rerun_report["mismatches"] if rerun_report else [],
            },
        },
        "artifacts_dir": "output/",
    }
    (workspace / "output" / "acceptance_report.json").write_text(
        json.dumps(acceptance_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("\n" + "=" * 78)
    print("验收清单")
    print("-" * 78)
    print(f"  [{'PASS' if canonical_ok else 'FAIL'}] 固定种子事件流解析、错误清单与初始建索引")
    print(f"  [{'PASS' if summary['tree']['structural_event_counts'].get('leaf_split') else 'FAIL'}] 逐次插入页分裂（含内部/根分裂与树高升高）")
    print(f"  [{'PASS' if summary['tree']['borrow_events'] and summary['tree']['merge_events'] else 'FAIL'}] 逐次删除借用/合并（含父链递归）")
    print(f"  [{'PASS' if all(q['query_equal'] for q in summary['queries']) else 'FAIL'}] 叶链双向链表与跨页范围查询路径/回表")
    print(f"  [{'PASS' if summary['validation']['all_passed'] else 'FAIL'}] 每操作结构校验报告与异常节点清单")
    print(f"  [{'PASS' if summary['reference']['all_equal'] else 'FAIL'}] 独立参考 B+Tree 逐操作结构/查询比对")
    print(f"  [{'PASS' if manual_ok else 'FAIL'}] 人工页满/低填充/跨页样本分支核对（{manual_report['case_count']} 例）")
    print(f"  [{'PASS' if rerun_ok else 'SKIP'}] 固定种子重跑快照与日志逐项一致")
    print("=" * 78)
    print(f"总体结果：{'ALL PASS' if passed else 'HAS FAILURE'}；产物目录 output/")
    return 0 if passed else 1
