#!/usr/bin/env python3
"""处理流程入口：读取生成样本 -> 平场 -> 焦点融合 -> 报告与可疑清单。

用法：
  python3 run_pipeline.py --sample output/sample_a --out output/result_a
无显示环境可运行（不依赖 Tkinter）。
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jw.generator import GeneratorConfig, generate
from jw.pipeline import run_pipeline
from jw.utils import load_json


def load_sample_from_disk(sample_dir: str) -> dict:
    """从磁盘重建与生成器同构的 sample 字典（支持重拍后替换 raw 图）。"""
    meta = load_json(os.path.join(sample_dir, "sample_meta.json"))
    cfg = GeneratorConfig(
        seed=meta["seed"], width=meta["width"], height=meta["height"], n_focus=meta["n_focus"]
    )
    images = np.stack([
        np.asarray(Image.open(os.path.join(sample_dir, "raw", f"focus_{k:02d}.png")), dtype=np.uint8)
        for k in range(meta["n_focus"])
    ])
    gains = np.stack([
        np.load(os.path.join(sample_dir, "gain_truth", f"gain_{k:02d}.npy"))
        for k in range(meta["n_focus"])
    ])
    defocus = np.stack([
        np.asarray(Image.open(os.path.join(sample_dir, "defocus_truth", f"defocus_{k:02d}.png"))) > 0
        for k in range(meta["n_focus"])
    ])
    reference = np.asarray(Image.open(os.path.join(sample_dir, "reference.png")), dtype=np.uint8)
    depth = np.load(os.path.join(sample_dir, "depth.npy"))
    any_defocus = np.load(os.path.join(sample_dir, "defocus_truth_any.npy"))
    edge_path = os.path.join(sample_dir, "facet_edge.npy")
    if os.path.exists(edge_path):
        facet_edge = np.load(edge_path).astype(bool)
    else:
        # 兼容旧样本：用参考图强梯度位置重建切面边缘掩码
        gy, gx = np.gradient(reference.astype(np.float64))
        facet_edge = np.hypot(gx, gy) > np.percentile(np.hypot(gx, gy), 90)
    gap_path = os.path.join(sample_dir, "gap_mask.npy")
    gap_mask = np.load(gap_path).astype(bool) if os.path.exists(gap_path) else np.zeros_like(facet_edge)
    return {
        "config": cfg,
        "images": images,
        "gains": gains,
        "reference": reference,
        "facet_edge": facet_edge,
        "gap_mask": gap_mask,
        "depth": depth,
        "focal_planes": np.asarray(meta["focal_planes"]),
        "defocus_masks": defocus,
        "any_defocus": any_defocus.astype(bool),
        "true_peak": meta["true_peak"],
        "residual_patch": tuple(meta["residual_patch"]),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="珠宝多焦面平场与融合处理流程")
    parser.add_argument("--sample", default="output/sample_a")
    parser.add_argument("--out", default="output/result_a")
    parser.add_argument("--residual-threshold", type=float, default=0.22)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if os.path.isdir(os.path.join(args.sample, "raw")):
        sample = load_sample_from_disk(args.sample)
        print(f"[pipeline] 从磁盘载入样本 {args.sample}")
    else:
        sample = generate()
        print("[pipeline] 未找到磁盘样本，使用默认种子即时生成")
    report = run_pipeline(sample, args.out, residual_threshold=args.residual_threshold)
    print(f"[pipeline] 报告已写出：{os.path.abspath(args.out)}/quality_report.json")
    print(f"[pipeline] 融合图：{os.path.abspath(args.out)}/fused.png")
    cov = report["suspicious"]["injection_coverage"]["coverage_ratio"]
    print(f"[pipeline] 注入残余覆盖率：{cov}")
    print(f"[pipeline] 重拍建议：{report['recommendation']['reshoot_suggested']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
