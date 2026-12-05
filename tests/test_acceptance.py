#!/usr/bin/env python3
"""验收脚本：运行完整流水线并执行任务验收项。

直接运行：
    .venv/bin/python tests/test_acceptance.py

验收覆盖：
- 固定种子两次运行逐字节一致；
- 手工动作区域真值 vs 像素差提取框；
- 解析声源方位公式 vs 流水线方位/仰角；
- 遮挡标记（提取框 vs 真值框重算）与声源关联；
- 口播时刻/头部朝向局部重算 vs 全量重算；
- 四声道增益能量守恒与越界清单；
- 四声道 16-bit 整数 PCM 读回。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from signmath.config import DEFAULT_OUTPUT_ROOT  # noqa: E402
from signmath.pipeline import run_all  # noqa: E402


def main() -> int:
    ctx = run_all(DEFAULT_OUTPUT_ROOT)
    acceptance = ctx.acceptance or {}
    print("=" * 72)
    print("验收结果")
    for check in acceptance.get("checks", []):
        print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['id']} — {check['title']}")
    print("=" * 72)
    if acceptance.get("passed"):
        print(f"全部 {acceptance['check_count']} 项验收通过。")
        return 0
    failed = [c["id"] for c in acceptance.get("checks", []) if not c["passed"]]
    print(f"验收失败项: {failed}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


def test_acceptance_pipeline_end_to_end() -> None:
    """pytest 入口：运行完整流水线并断言八项验收全部通过。"""
    ctx = run_all(DEFAULT_OUTPUT_ROOT)
    acceptance = ctx.acceptance or {}
    failed = [
        f"{check['id']}: {check.get('evidence', {})}"
        for check in acceptance.get("checks", [])
        if not check["passed"]
    ]
    assert acceptance.get("passed") is True, "验收失败: " + "; ".join(failed)
    assert ctx.determinism is not None and ctx.determinism["byte_identical"]
    assert ctx.recompute is not None and ctx.recompute["all_consistent"]
    assert ctx.verification is not None and ctx.verification["energy"]["violation_count"] == 0
    assert len(ctx.occlusion["marks"]) >= 1
