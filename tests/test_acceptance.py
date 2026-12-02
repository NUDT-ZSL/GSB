"""pytest 兼容入口：直接运行端到端验收套件。"""
from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR))

import acceptance_check  # noqa: E402


def test_acceptance_suite_passes() -> None:
    assert acceptance_check.main() == 0
