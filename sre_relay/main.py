"""命令行入口：生成、全量运行、断点续算、验收核对。"""

import argparse
import json
import os
import shutil

from .generator import write_outputs
from .pipeline import run_full, run_resume
from .verify import all_checks


def _load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="远程教学与考试平台多源告警关联与降噪系统（纯标准库）")
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--run-dir", default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("generate", help="确定性生成事件流、拓扑数据、策略与真值")

    full_parser = subparsers.add_parser("full", help="全量一次运行")
    full_parser.add_argument("--clean", action="store_true", help="运行前清空运行目录")

    resume_parser = subparsers.add_parser("resume", help="从快照中断点续算")
    resume_parser.add_argument(
        "--interrupt-after", type=int, default=0,
        help="先基于全量快照截断到第 N 轮合并，模拟在第 N 轮后中断")
    subparsers.add_parser("verify", help="运行全部验收核对")

    args = parser.parse_args(argv)
    if args.run_dir is None:
        args.run_dir = "run/full" if args.command == "full" else "run/resume"

    if args.command == "generate":
        records, ground_truth, policy = write_outputs(args.data_dir)
        print(f"已生成 {len(records)} 条多源原始告警 -> {args.data_dir}/")
        return 0

    if args.command == "full":
        if args.clean and os.path.exists(args.run_dir):
            shutil.rmtree(args.run_dir)
        records = _load(os.path.join(args.data_dir, "raw_events.json"))
        policy = _load(os.path.join(args.data_dir, "suppression_policy.json"))
        result = run_full(args.run_dir, records, policy)
        _print_summary(result)
        return 0

    if args.command == "resume":
        records = _load(os.path.join(args.data_dir, "raw_events.json"))
        policy = _load(os.path.join(args.data_dir, "suppression_policy.json"))
        if args.interrupt_after:
            from .snapshot import load_snapshot, write_snapshot
            full_snapshot = load_snapshot("run/full")
            full_snapshot["merge_log"] = full_snapshot["merge_log"][:args.interrupt_after]
            full_snapshot["stage"] = "interrupted"
            if os.path.exists(args.run_dir):
                shutil.rmtree(args.run_dir)
            write_snapshot(args.run_dir, full_snapshot)
        result = run_resume(args.run_dir, records, policy)
        _print_summary(result)
        return 0

    if args.command == "verify":
        ground_truth = _load(os.path.join(args.data_dir, "ground_truth.json"))
        full_result = _load(os.path.join(args.run_dir, "result.json"))
        resume_dir = args.run_dir.replace("full", "resume")
        resume_result = _load(os.path.join(resume_dir, "result.json"))
        checks = all_checks(full_result, resume_result, ground_truth)
        passed = sum(1 for item in checks if item["passed"])
        report = {"total": len(checks), "passed": passed,
                  "failed": len(checks) - passed, "checks": checks}
        with open(os.path.join(os.path.dirname(resume_dir), "verification.json"),
                  "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        for item in checks:
            mark = "PASS" if item["passed"] else "FAIL"
            print(f"[{mark}] {item['item']}")
        print(f"验收 {passed}/{len(checks)} 通过")
        return 0 if passed == len(checks) else 1

    return 1


def _print_summary(result):
    totals = result["summary"]["totals"]
    print(f"模式={result['mode']} 版本={result['generator_version']}")
    print(f"告警总数={totals['alerts_before']} 降噪后={totals['alerts_after_reduction']} "
          f"抑制={totals['suppressed']} 独立告警={totals['independent_alerts']}")
    print(f"合格簇={totals['qualified_clusters']} 歧义簇={totals['ambiguous_clusters']} "
          f"冲突告警={totals['conflict_alerts']}")


if __name__ == "__main__":
    raise SystemExit(main())
