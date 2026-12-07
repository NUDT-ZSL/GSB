#!/usr/bin/env python3
"""步骤 2：清空 output/ 并运行逐帧分析管线，产出全部结果与复核清单。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from beehive_audit.config import DEFAULT_CONFIG, INPUT_DIR, OUTPUT_DIR
from beehive_audit.pipeline import run_all


def main() -> int:
    parser = argparse.ArgumentParser(description="蜂箱巡检离线回声分析管线")
    parser.add_argument("--input", default=str(INPUT_DIR))
    parser.add_argument("--output", default=str(OUTPUT_DIR))
    args = parser.parse_args()

    manifest = run_all(args.input, args.output, DEFAULT_CONFIG)
    print(f"[pipeline] 已清空并写入: {args.output}")
    for sample in manifest["samples"]:
        print(f"  - {sample['sample_id']}: 帧={sample['n_frames']} "
              f"状态={sample['state_counts_hyst']}")
        print(f"    双讲区间={sample['accepted_intervals']} "
              f"冻结记录={sample['freeze_episodes']}")
        print(f"    归属={sample['attribution_counts']}")
    print(f"[pipeline] 复核清单: {manifest['review']['checklist_csv']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
