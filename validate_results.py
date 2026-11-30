#!/usr/bin/env python3
"""Standalone validation entry using the bundled synthetic dataset by default."""

from __future__ import annotations

import argparse
from pathlib import Path

from aquaculture_acoustics.validation import validate_dataset


PROJECT_ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="独立校验多通道摄食声学检测结果")
    parser.add_argument(
        "--dataset",
        default=str(PROJECT_ROOT / "data" / "demo"),
        help="合成样本目录",
    )
    parser.add_argument(
        "--output",
        default=str(PROJECT_ROOT / "results" / "validation"),
        help="校验输出目录",
    )
    parser.add_argument(
        "--config",
        default=str(PROJECT_ROOT / "config" / "default.json"),
        help="分析配置 JSON",
    )
    args = parser.parse_args()
    result = validate_dataset(args.dataset, args.output, args.config)
    print(f"校验状态: {result['status']}")
    print(f"事件召回率: {result['recall']}")
    print(f"平均边界误差: {result['mean_boundary_error_s']} s")
    print(
        "干扰段 SNR 中位改善: "
        f"{result['separation']['median_snr_improvement_db']} dB"
    )
    print(
        "逐条记录: "
        f"{Path(args.output).expanduser().resolve() / 'validation_records.csv'}"
    )
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
