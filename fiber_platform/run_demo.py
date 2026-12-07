#!/usr/bin/env python3
"""一键演示：固定种子生成样本 -> 运行全部场景 -> 写 SQLite 与报告。

用法：
    python3 run_demo.py

重复运行会重新生成完全一致的 ``data/`` 样本，并重置 ``output/`` 下的
SQLite 与报告（台账版本回到 1）。验收复算请运行 ``python3 verify.py``。
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fiberplatform.pipeline import DEFAULT_DATA_DIR, DEFAULT_OUTPUT_DIR, run_pipeline
from fiberplatform.sample_generator import DEFAULT_SEED, generate_samples


def main() -> int:
    print(f"[1/2] 生成固定种子样本 seed={DEFAULT_SEED} -> {DEFAULT_DATA_DIR}")
    files = generate_samples(DEFAULT_SEED, DEFAULT_DATA_DIR)
    print(f"      写入 {len(files)} 个样本文件")
    print(f"[2/2] 运行离线投放管线 -> {DEFAULT_OUTPUT_DIR}")
    artifacts = run_pipeline(
        data_dir=DEFAULT_DATA_DIR,
        output_dir=DEFAULT_OUTPUT_DIR,
        reset_db=True,
        persist=True,
        write_reports=True,
        seed=DEFAULT_SEED,
    )
    summary = artifacts["budget_ledger"]["summary"]
    print("-" * 72)
    print(f"台账版本 v{artifacts['ledger_version']}；批次 "
          f"{summary['batch_total']}（接受 {summary['batch_accepted']} / "
          f"拒绝 {summary['batch_rejected']}）")
    print(f"抽取真值命中 "
          f"{artifacts['extraction_report']['summary']['truth_exact']}/"
          f"{artifacts['extraction_report']['summary']['total_materials']}")
    print(f"异常记录 {artifacts['exceptions']['summary']['total']} 条："
          f"{artifacts['exceptions']['summary']['by_code']}")
    print(f"末端归因 {len(artifacts['attribution']['latest'])} 条；"
          f"对账全部通过："
          f"{all(c['consumed_matches_entries'] and c['count_matches'] and c['remaining_matches'] for c in artifacts['reconciliation']['checks'])}")
    print("报告与数据库位于：", DEFAULT_OUTPUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
