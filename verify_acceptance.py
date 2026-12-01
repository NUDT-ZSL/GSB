#!/usr/bin/env python3
"""独立验收入口：重新分析 samples/ 并运行全部验收核对。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dairy_lab.pipeline import run_analysis  # noqa: E402
from dairy_lab.verify import run_acceptance  # noqa: E402


def main() -> int:
    run_analysis()
    report = run_acceptance()
    print(f"验收结果：{report['passed_count']}/{report['check_count']} 项通过，overall_passed={report['overall_passed']}")
    for check in report["checks"]:
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['name']}")
    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
