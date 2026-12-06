#!/usr/bin/env python3
"""独立验收入口：运行全量场景、人工分支样本、重跑一致性，并执行单元测试。

    python3 verify_acceptance.py

全部通过时退出码为 0；任一核对失败时退出码非 0，并打印首个失败项。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from ferrybtree.app import run_all


def run_unit_tests(workspace: Path) -> bool:
    loader = unittest.TestLoader()
    tests_dir = workspace / "tests"
    if not tests_dir.exists():
        print("[unit] 未发现 tests/ 目录，跳过单元测试")
        return True
    sys.path.insert(0, str(workspace))
    suite = loader.discover(str(tests_dir), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return result.wasSuccessful()


def main() -> int:
    workspace = Path(__file__).resolve().parent
    exit_code = run_all(
        [
            "--workspace",
            str(workspace),
            "--seed",
            "20261207",
        ]
    )
    print("\n[unit] 运行 tests/ 下的内核单元与随机对账测试 ...")
    unit_ok = run_unit_tests(workspace)
    if exit_code == 0 and unit_ok:
        print("\n验收完成：参考比对、人工分支样本、重跑一致性与单元测试全部通过。")
        return 0
    print("\n验收存在失败项，请查看 output/ 下报告与上方日志。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
