"""python -m gsb 入口。

子命令：
  generate   仅生成确定性原始采样与事件
  run        全管线（生成/校验/判定/归因/快照/核对）
  review     版本守卫下加载历史快照并复盘停滞-中断对齐
  conflict   演示旧版本快照与新探针对端配置混用的版本冲突
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys

from gsb import generator, pipeline
from gsb.snapshot import SnapshotVersionConflict, load_snapshot, write_json


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gsb")
    parser.add_argument("--config", default="configs/scenario.json")
    parser.add_argument("--out", default="outputs")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("generate", help="生成确定性原始采样与升级事件")
    sub.add_parser("run", help="执行完整判定管线并核对")
    sub.add_parser("review", help="加载历史快照复盘（带版本守卫）")
    sub.add_parser("conflict", help="构造配置版本漂移并演示快照版本冲突")
    args = parser.parse_args(argv)

    cfg = pipeline.load_config(args.config)

    if args.command == "generate":
        manifest = generator.generate(cfg, os.path.join(args.out, "raw"))
        _print(manifest)
        return 0

    if args.command == "run":
        result = pipeline.run(args.config, args.out)
        verification = result["verification"]
        print(f"[run] 装载错误 {result['loaded']['stats']['error_records']} 条，"
              f"切换 {len(result['health']['transitions'])} 次，"
              f"矛盾窗口 {len(result['propagation']['contradictions'])} 个")
        print(f"[run] 核对 {verification['passed_checks']}/{verification['total_checks']} 通过，"
              f"总体结论: {'PASS' if verification['passed'] else 'FAIL'}")
        return 0 if verification["passed"] else 1

    if args.command == "review":
        try:
            report = pipeline.review(args.config, args.out)
        except SnapshotVersionConflict as exc:
            _print(exc.report)
            return 2
        _print(report)
        return 0

    if args.command == "conflict":
        # 先确保存在一份当前版本快照
        pipeline.run(args.config, args.out)
        drifted = copy.deepcopy(cfg)
        drifted["config_version"] = cfg["config_version"] + 1
        drifted["probes"][0]["ip"] = "10.10.0.99"
        drifted_path = os.path.join(args.out, "config_drifted.json")
        write_json(drifted_path, drifted)
        try:
            load_snapshot(drifted, os.path.join(args.out, "results"))
        except SnapshotVersionConflict as exc:
            report_path = os.path.join(args.out, "results", "version_conflict_report.json")
            write_json(report_path, exc.report)
            _print(exc.report)
            print(f"[conflict] 版本冲突报告已写入 {report_path}")
            return 0
        print("[conflict] 未检测到预期的版本冲突", file=sys.stderr)
        return 3

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
