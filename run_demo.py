"""本机可反复运行的入口：固定种子 -> 校正 -> 邻接图 -> 检测 -> 修复 -> 核验 -> 快照。

用法：
    python3 run_demo.py
所有产物写入 outputs/，无需任何外部数据。
"""

from __future__ import annotations

import json
import os

from sandbox.pipeline import compare_results, run_incremental, run_pipeline
from sandbox.visualize import save_snapshots


def main() -> None:
    out_dir = os.path.join(os.path.dirname(__file__), "outputs")
    full = run_pipeline()
    paths = save_snapshots(full, os.path.join(out_dir, "full"))

    revised, full_equiv, overrides = run_incremental()
    save_snapshots(revised, os.path.join(out_dir, "incremental_revised"))

    # 相同修订输入下，局部重算与全量重算必须逐像素、逐表一致。
    consistency = compare_results(revised, full_equiv)
    consistency["rerun_sections"] = revised.rerun_sections
    consistency["revised_tile_count"] = len(overrides)
    with open(os.path.join(out_dir, "incremental_consistency.json"),
              "w", encoding="utf-8") as fh:
        json.dump(consistency, fh, ensure_ascii=False, indent=2)

    print("== 控制点残差 ==")
    for c in full.corrections:
        print(f"  {c.tile_id}: max={c.max_residual:.4f} "
              f"within_tol={c.residual_within_tol}")
    print("== 注入缺陷命中 ==", full.match_report)
    print("== 修复 ==", full.repair_summary)
    print("== 核验通过 ==", full.verify_report["all_passed"])
    print("== 局部/全量一致性 ==", consistency)
    print("产物目录:", out_dir)
    print("快照:", json.dumps(paths, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
