#!/usr/bin/env python3
"""验收脚本入口：python tests/verify.py（或 python run.py verify）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from carbon_sync.acceptance import run_acceptance  # noqa: E402


def main() -> int:
    passed, lines = run_acceptance(ROOT)
    for line in lines:
        print(line)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
