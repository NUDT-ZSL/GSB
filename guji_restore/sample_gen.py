"""确定性样本构造：散页灰度扫描图、装订结构图、尺寸配置与页码真值。

全部样本由固定规则 + 种子生成，不依赖网络与真实扫描件。
缺页 / 缺边 / 折痕异常通过参数注入，不修改源码制造异常。
"""

from __future__ import annotations

import json
import math
import os
import random

import numpy as np
from PIL import Image, ImageDraw

BG = 45          # 背景灰度
PAPER = 205      # 纸面灰度
BLOCK = 150      # 版心灰度
FOLD = 90        # 折痕线灰度

# 扫描文件名顺序（真值页序的确定性乱序）
SCAN_PERM = [3, 0, 6, 1, 4, 2, 7, 5]

# 缺损对（真值页码）：(a 右缘, b 左缘)
DEFECT_PAIRS = [(1, 2), (4, 5)]
# 待复核对：第 0 页左缘与第 7 页右缘形状近似但深度不同
REVIEW_PAIR = (0, 7)

MISSING_PAGES = [6]          # 缺页（不生成扫描图）
DAMAGED_PAGE = 3             # 缺边页：上缘残破 + 整体裁短 + 折痕位置异常
NO_FOLD_PAGE = 5             # 折痕丢失页：仅有版心偏移证据


def _notch_depth(t: np.ndarray, depth: float, harmonic: float) -> np.ndarray:
    """缺损轮廓深度曲线，t in [0,1]。"""
    return depth * np.sin(math.pi * t) ** 0.8 + harmonic * np.sin(3 * math.pi * t)


def _cut_notch(img: np.ndarray, edge: str, x_edge: int, y_center: int,
               half: int, depth: float, harmonic: float) -> None:
    """在纸缘切出缺损（用背景色填充）。"""
    ys = np.arange(y_center - half, y_center + half + 1)
    t = (ys - ys[0]) / max(1, (ys[-1] - ys[0]))
    d = np.round(_notch_depth(t, depth, harmonic)).astype(int)
    for y, dep in zip(ys, d):
        if y < 0 or y >= img.shape[0] or dep <= 0:
            continue
        if edge == "right":
            img[y, x_edge - dep:x_edge + 2] = BG
        else:
            img[y, x_edge - 1:x_edge + dep + 1] = BG


def generate_samples(out_dir: str, num_pages: int = 8, seed: int = 42,
                     batch_version: str = "batch-2026-0001", version_seq: int = 1,
                     missing_pages=None, damaged_page: int = DAMAGED_PAGE,
                     no_fold_page: int = NO_FOLD_PAGE) -> dict:
    """生成整套样本，返回配置字典（同时写入 config.json / truth.json）。"""
    missing_pages = list(MISSING_PAGES if missing_pages is None else missing_pages)
    os.makedirs(out_dir, exist_ok=True)
    rng = random.Random(seed)

    px_per_mm = 3
    width_mm, height_mm = 180.0, 260.0
    W, H = int(width_mm * px_per_mm), int(height_mm * px_per_mm)  # 540 x 780
    ox, oy = 40, 50
    canvas_w, canvas_h = W + 2 * ox, H + 2 * oy
    fold_px = int(18 * px_per_mm)  # 折痕距装订边 18mm

    # 纸高随机游走（相邻页差异小，保证连续性约束可区分）
    wobble = [0]
    for _ in range(1, num_pages):
        wobble.append(max(-8, min(8, wobble[-1] + rng.randint(-2, 2))))

    block_w, block_h = 360, 560
    block_shift_x = 10  # 版心相对纸面中心右移 => 装订在左（镜像关系证据）

    truth = {"pages": {}, "defect_pairs_confirmed": [], "defect_pairs_review": [],
             "missing_pages": missing_pages, "damaged_page": damaged_page,
             "no_fold_page": no_fold_page}

    block_noise = {k: rng.randint(-1, 1) for k in range(num_pages)}

    defect_specs = {}
    for idx, (a, b) in enumerate(DEFECT_PAIRS):
        yc = 300 + idx * 120
        spec = {"yc": yc, "half": 55, "depth": 40.0, "harmonic": 8.0}
        defect_specs[(a, "right")] = spec
        defect_specs[(b, "left")] = spec
        truth["defect_pairs_confirmed"].append([a, b])
    # 待复核对：同族曲线、深度不同、位置略有偏差
    defect_specs[(REVIEW_PAIR[0], "left")] = {"yc": 600, "half": 45, "depth": 38.0, "harmonic": 6.0}
    defect_specs[(REVIEW_PAIR[1], "right")] = {"yc": 605, "half": 48, "depth": 42.0, "harmonic": 6.0}
    truth["defect_pairs_review"].append(list(REVIEW_PAIR))
    # 无配对干扰缺损：第 0 页右缘
    defect_specs[(0, "right")] = {"yc": 150, "half": 30, "depth": 22.0, "harmonic": 4.0}

    for scan_idx, k in enumerate(SCAN_PERM[:num_pages]):
        if k in missing_pages:
            continue
        height_k = H - 40 if k == damaged_page else H + wobble[k]
        img = np.full((canvas_h, canvas_w), BG, dtype=np.uint8)
        img[oy:oy + height_k, ox:ox + W] = PAPER

        # 版心
        bx = ox + (W - block_w) // 2 + block_shift_x
        by = oy + 100 + 4 * k + block_noise[k]
        img[by:by + block_h, bx:bx + block_w] = BLOCK

        # 折痕线（缺边页位置异常；no_fold 页不画）
        if k != no_fold_page:
            fx = ox + (20 if k == damaged_page else fold_px)
            img[oy + 10:oy + height_k - 10, fx:fx + 2] = FOLD

        # 缺边页：上缘残破（左半部分纸顶参差不齐）
        if k == damaged_page:
            for x in range(ox, ox + int(W * 0.45)):
                tear = 12 + int(6 * math.sin((x - ox) / 9.0))
                img[oy:oy + tear, x] = BG

        # 缺损切口
        for (pk, edge), spec in defect_specs.items():
            if pk != k:
                continue
            x_edge = ox + W - 1 if edge == "right" else ox
            _cut_notch(img, edge, x_edge, oy + spec["yc"], spec["half"],
                       spec["depth"], spec["harmonic"])

        name = f"scan_{scan_idx + 1:02d}.png"
        Image.fromarray(img).save(os.path.join(out_dir, name))
        truth["pages"][name] = {
            "truth_index": k,
            "status_hint": ("damaged" if k == damaged_page else "ok"),
        }

    # 装订结构图：书脊 + 各页折痕位置示意
    struct_img = Image.fromarray(np.full((canvas_h, 120), 240, dtype=np.uint8))
    draw = ImageDraw.Draw(struct_img)
    draw.line([(60, 20), (60, canvas_h - 20)], fill=80, width=3)
    for k in range(num_pages):
        y = 40 + k * (canvas_h - 80) // max(1, num_pages - 1)
        draw.line([(60, y), (100, y)], fill=120, width=2)
    struct_img.save(os.path.join(out_dir, "binding_structure.png"))

    config = {
        "batch_version": batch_version,
        "version_seq": version_seq,
        "page_width_mm": width_mm,
        "page_height_mm": height_mm,
        "px_per_mm": px_per_mm,
        "fold_offset_mm": 18.0,
        "num_pages": num_pages,
        "seed": seed,
        "thresholds": {
            "edge_fit_max_mm": 1.5,
            "size_disc_max_mm": 2.0,
            "fold_dir_max_px": 6.0,
            "defect_residual_max_mm": 15.0,
            "conf_confirmed": 0.70,
            "conf_review": 0.35,
        },
    }
    with open(os.path.join(out_dir, "config.json"), "w", encoding="utf-8") as fh:
        json.dump(config, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "truth.json"), "w", encoding="utf-8") as fh:
        json.dump(truth, fh, ensure_ascii=False, indent=2)
    return config


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "samples"
    generate_samples(out)
    print(f"样本已生成: {out}")
