"""可运行示例入口。

用法::

    python3 run_example.py

流程：载入固定种子样本 -> 以两种铅条宽度各跑一轮 -> 诊断视图与报告
落盘 -> SQLite 轮次对照 -> 复算一致性自检（重复执行逐字节一致）。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from stainedglass import persistence
from stainedglass.pipeline import persist_round, run_round
from stainedglass.samplegen import generate_sample

OUTPUT_DIR = Path(__file__).resolve().parent / "output"
DB_NAME = "stainedglass.db"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    sample = generate_sample(seed=20261205)
    baseline_width = 0.0
    adjusted_width = sample["config"].lead_width

    rounds = [
        ("round_lead00", baseline_width),
        ("round_lead16", adjusted_width),
    ]
    bundles = {}
    for round_id, lead_width in rounds:
        bundle = run_round(sample, lead_width, round_id)
        persist_round(bundle, OUTPUT_DIR, DB_NAME)
        bundles[round_id] = bundle

    conn = persistence.connect(OUTPUT_DIR / DB_NAME)
    comparison = persistence.compare_rounds(conn, "round_lead00", "round_lead16")
    round_summary = persistence.list_rounds(conn)
    conn.close()

    # 确定性自检：重跑一轮，比对报告与诊断数组哈希。
    rerun = run_round(sample, adjusted_width, "round_lead16")
    rerun_dir = OUTPUT_DIR / "_rerun_check"
    persist_round(rerun, rerun_dir, "rerun.db")
    deterministic = True
    for view in sample["views"]:
        first = OUTPUT_DIR / "round_lead16" / f"{view.view_id}_diagnostics.npz"
        second = rerun_dir / "round_lead16" / f"{view.view_id}_diagnostics.npz"
        if _file_sha256(first) != _file_sha256(second):
            deterministic = False

    print("=== 彩绘玻璃透射预览示例 ===")
    print(f"有效色片: {bundles['round_lead16']['piece_count']}，"
          f"解析错误条目: {bundles['round_lead16']['error_count']}，"
          f"共享缝: {bundles['round_lead16']['seam_count']}，"
          f"叠压关系: {bundles['round_lead16']['overlap_count']}")
    for round_id, _ in rounds:
        bundle = bundles[round_id]
        print(
            f"[{round_id}] 铅条宽度={bundle['lead_width']:.2f} "
            f"补偿前总亮度={bundle['total_flux_pre']:.6f} "
            f"补偿后总亮度={bundle['total_flux_post']:.6f} "
            f"补偿量={bundle['total_compensation']:.6f}"
        )
    print("逐色片补偿后亮度（round_lead16）:")
    for row in bundles["round_lead16"]["piece_rows"]:
        print(f"  {row[0]}: 有效面积={row[9]:.4f} 本征亮度={row[10]:.6f} 补偿后亮度={row[12]:.6f}")
    print(f"SQLite 轮次: {[r['round_id'] for r in round_summary]}")
    print(f"跨轮次对照色片数: {len(comparison)}")
    print(f"重复执行逐字节一致: {deterministic}")
    print(f"产物目录: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
