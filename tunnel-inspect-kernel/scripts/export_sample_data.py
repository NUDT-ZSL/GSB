#!/usr/bin/env python3
"""把默认种子数据集导出为 --input-dir 可直接读取的 JSON 目录。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tunnel_kernel.generator import generate_dataset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="导出确定性示例输入目录")
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--batches", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=80)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "examples" / "input_data"))
    args = parser.parse_args()

    dataset = generate_dataset(args.seed, args.batches, args.timeout)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "manifests.json": dataset.raw["manifest_records"],
        "sign_events.json": dataset.raw["sign_records"],
        "receipt_events.json": dataset.raw["receipt_records"],
        "supplement_records.json": dataset.raw["supplement_records"],
        "dependency_edges.json": dataset.raw["dependency_edges"],
        "ground_truth.json": dataset.truth,
    }
    for filename, payload in files.items():
        with (out_dir / filename).open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    print(f"示例输入已导出到: {out_dir}")
    print("运行: python3 run.py --input-dir " + str(out_dir) + " --timeout " + str(args.timeout))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
