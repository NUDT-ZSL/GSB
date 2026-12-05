#!/usr/bin/env python3
"""渲染入口：读取本地样本，完成声源提取、四声道增益、PCM 渲染、分析与校验。

示例：
    .venv/bin/python scripts/generate_samples.py
    .venv/bin/python scripts/render_audio.py --sample outputs/sample --out outputs
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from signmath.config import DEFAULT_OUTPUT_ROOT  # noqa: E402
from signmath.pipeline import process_sample  # noqa: E402
from signmath.samples import load_sample  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="从本地样本渲染四声道空间声像并产出诊断报告")
    parser.add_argument("--sample", default=str(REPO_ROOT / "outputs" / "sample"),
                        help="generate_samples.py 写出的样本目录")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT_ROOT),
                        help="产物根目录（audio/analysis/occlusion/checks/diagnostics/report）")
    parser.add_argument("--no-determinism", action="store_true",
                        help="跳过同种子二次生成的逐字节核对")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sample = load_sample(args.sample)
    ctx = process_sample(
        sample,
        args.out,
        sample_dir=args.sample,
        run_determinism=not args.no_determinism,
    )
    acceptance = ctx.acceptance or {}
    print("渲染与校验完成")
    print(f"  样本: {Path(args.sample).resolve()} (seed={sample.seed})")
    print(f"  四声道 PCM: {ctx.audio_info['path']}")
    print(f"  增益曲线: {Path(args.out).resolve() / 'audio' / 'gain_curve.npy'}")
    print(f"  一致性报告: {Path(args.out).resolve() / 'report' / 'consistency_report.md'}")
    print(f"  验收: {'PASS' if acceptance.get('passed') else 'FAIL'} "
          f"({acceptance.get('passed_count')}/{acceptance.get('check_count')})")
    return 0 if acceptance.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
