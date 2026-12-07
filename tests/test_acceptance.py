"""pytest 包装：直接运行完整端到端验收脚本并要求全部通过。"""

from __future__ import annotations

import importlib.util
from pathlib import Path


def test_acceptance_checks_pass() -> None:
    script = Path(__file__).with_name("acceptance_check.py")
    spec = importlib.util.spec_from_file_location("acceptance_check", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.main() == 0
