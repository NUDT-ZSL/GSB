#!/usr/bin/env python3
"""步骤 3：内嵌真值验收、误判归因汇总、逻辑自检与重复运行确定性校验。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from beehive_audit.config import DEFAULT_CONFIG, INPUT_DIR, OUTPUT_DIR
from beehive_audit.evaluate import run_verification


def main() -> int:
    parser = argparse.ArgumentParser(description="蜂箱巡检分析验收")
    parser.add_argument("--input", default=str(INPUT_DIR))
    parser.add_argument("--output", default=str(OUTPUT_DIR))
    parser.add_argument("--no-determinism", action="store_true",
                        help="跳过两次完整重跑的字节级一致性校验（调试用）")
    args = parser.parse_args()

    report = run_verification(args.input, args.output, DEFAULT_CONFIG,
                               run_determinism=not args.no_determinism)
    print(f"[verify] 检查项 {report['checks_total']}，失败 {report['checks_failed']}")
    for check in report["failed_checks"]:
        print(f"  FAIL {check['name']}: {check['detail']}")
    for check in report.get("soft_failed_checks", []):
        print(f"  SOFT {check['name']}: {check['detail']}")
    det = report.get("determinism", {})
    if det.get("passed") is not None:
        print(f"[verify] 确定性校验: {'PASS' if det['passed'] else 'FAIL'} "
              f"({det['files_compared']} files)")
    print(f"[verify] 报告: {Path(args.output) / 'verification_report.md'}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
