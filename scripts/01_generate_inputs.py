#!/usr/bin/env python3
"""步骤 1：用固定种子生成输入目录（近/远端 WAV + 内嵌真值 + 巡检时刻表）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from beehive_audit.config import INPUT_DIR, DEFAULT_CONFIG
from beehive_audit.synthetic import build_inputs


def main() -> int:
    manifest = build_inputs(INPUT_DIR, DEFAULT_CONFIG)
    print(f"[generate] seed={manifest['seed']} 样本数={len(manifest['samples'])}")
    for sample in manifest["samples"]:
        print(f"  - {sample['sample_id']}: {sample['n_samples']} samples, "
              f"{sample['n_frames']} frames -> input/samples/{sample['sample_id']}/")
    print(f"[generate] 巡检时刻表 -> input/schedule/inspection_schedule.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
