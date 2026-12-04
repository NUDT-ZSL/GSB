#!/usr/bin/env python3
"""斗拱数字化修缮诊断流水线入口。

用法：
    venv/bin/python run_pipeline.py all      # 生成样本+分析+渲染+快照+报告+验收
    venv/bin/python run_pipeline.py pipeline # 仅跑流水线并生成报告
    venv/bin/python run_pipeline.py check   # 仅运行验收自查
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dougong.pipeline import run_all  # noqa: E402
from dougong.report import write_build_report  # noqa: E402
from dougong import config  # noqa: E402


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "all"
    summary = None
    acceptance = None
    if cmd in ("all", "pipeline"):
        summary = run_all()
        print(f"\n流水线完成，耗时 {summary['elapsed_seconds']}s；汇总见 output/tables/run_summary.json")
        if cmd == "all":
            write_build_report(summary, None)  # 先落报告，供验收产物检查
    if cmd in ("all", "check"):
        from acceptance_check import run_checks
        acceptance = run_checks()
    if summary is not None:
        # all 模式下验收先跑、报告后写（报告内嵌验收结论）；pipeline 模式无验收
        report_path = write_build_report(summary, acceptance)
        print(f"构建报告已生成：{report_path}")
    if cmd == "check" and acceptance is not None and not acceptance["all_passed"]:
        return 1
    if cmd == "all" and acceptance is not None and not acceptance["all_passed"]:
        print("警告：验收存在失败项，请查看 output/acceptance_summary.json")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
