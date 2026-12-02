#!/usr/bin/env python3
"""隧道衬砌多通道扫描串扰解混流水线入口。

用法:
    ./run_pipeline.py                         # 使用 configs/default.json
    ./run_pipeline.py --config configs/leak_ladder.json
    ./run_pipeline.py --config configs/default.json --out /tmp/run_x --seed 1
    ./run_pipeline.py --inspect outputs/default/sample

退出码:
    0 成功; 2 校验类错误(E_CHAN/E_DEPTH/E_ALIGN/E_IO);
    3 估计失败 E_EST; 4 报告错误 E_REPORT; 5 配置错误 E_CONFIG;
    7 阶梯单调性错误 E_LADDER; 1 其他内部错误。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tunnel_unmix.config import load_config  # noqa: E402
from tunnel_unmix.errors import PipelineError  # noqa: E402
from tunnel_unmix.pipeline import run_cli  # noqa: E402
from tunnel_unmix.validation import load_bundle  # noqa: E402


def inspect_bundle(bundle_dir: str) -> int:
    cfg_path = os.path.join(ROOT, "configs", "default.json")
    cfg = load_config(cfg_path)
    sample = load_bundle(bundle_dir, cfg)
    manifest = sample.manifest
    print(json.dumps({
        "bundle_dir": sample.bundle_dir,
        "schema": manifest.get("schema"),
        "seed": manifest.get("seed"),
        "bit_depth": sample.bit_depth,
        "max_value": sample.max_value,
        "shape": manifest.get("shape"),
        "channels": manifest.get("channels"),
        "geometry": manifest.get("geometry"),
        "dark_readings": manifest.get("dark_readings"),
        "regions": manifest.get("regions"),
        "validation_checks": sample.validation_checks,
    }, ensure_ascii=False, indent=2))
    print(f"[OK] 样本包校验通过: {len(sample.channel_ids)} 通道, "
          f"实测偏移 {sample.offset_measured} px")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="隧道多通道扫描串扰解混、残差统计与分级核验")
    parser.add_argument("--config", default=os.path.join(ROOT, "configs", "default.json"),
                        help="JSON 配置路径（默认 configs/default.json）")
    parser.add_argument("--out", default=None, help="覆盖配置中的 output_dir")
    parser.add_argument("--seed", type=int, default=None, help="覆盖固定种子")
    parser.add_argument("--inspect", default=None,
                        help="只读取并校验指定样本包目录后退出")
    args = parser.parse_args(argv)

    if args.inspect:
        try:
            return inspect_bundle(args.inspect)
        except PipelineError as exc:
            print(f"[ERROR {exc.code}] {exc.message}", file=sys.stderr)
            return exc.exit_code

    try:
        cfg = load_config(args.config)
        if args.out:
            cfg["output_dir"] = args.out
        if args.seed is not None:
            cfg["seed"] = args.seed
        return run_cli(cfg)
    except PipelineError as exc:
        print(f"[ERROR {exc.code}] {exc.message}", file=sys.stderr)
        if exc.details:
            print(f"    details: {json.dumps(exc.details, ensure_ascii=False)}",
                  file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，保证非零退出
        print(f"[ERROR E_INTERNAL] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
