"""确定性岩芯样本生成器。

按固定种子生成合成岩芯分段照片，内嵌逐像素对齐的层理方向真值图与
颗粒纹理标注；叠加缺失段（mask=1）与模糊段（mask=2）。

样本布局（4 段）：
  seg0 常规段 + 模糊区；
  seg1 正断层（缺失段覆盖断层面，层理方向真实突变）；
  seg2 逆断层（同上）；
  seg3 无构造，但岩性描述文本中的层理倾角被故意写偏（用于检验生成漂移判定）。
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import CONDITION_TEXT_VERSION, MASK_VERSION_ALGO
from .errors import MaskError
from .masks import (
    MASK_BLUR,
    MASK_MISSING,
    validate_blur_region,
    validate_interval,
    validate_mask,
)

CANVAS_W = 128
SEG_H = 96
N_SEGMENTS = 4
LAMBDA = 9.0  # 层理条纹波长（像素）

LITHOLOGIES = {
    "砂岩": (168, 142, 98),
    "泥岩": (120, 110, 104),
    "灰岩": (150, 152, 148),
    "页岩": (96, 92, 88),
}
GRAIN_CLASSES = {  # 颗粒描述 -> 颗粒斑点半径（像素）
    "黏土级": 1,
    "粉砂级": 2,
    "细砂级": 3,
    "中砂级": 5,
    "粗砂级": 8,
}
GRAIN_ORDER = list(GRAIN_CLASSES)
STRUCT_CN = {"none": "无构造", "normal_fault": "正断层", "reverse_fault": "逆断层"}


def box_blur(arr: np.ndarray, k: int) -> np.ndarray:
    """确定性盒式模糊（积分图实现），k 为奇数核边长。"""
    if k <= 1:
        return arr.astype(np.float64)
    pad = k // 2
    padded = np.pad(arr.astype(np.float64), pad, mode="edge")
    integ = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1))
    integ[1:, 1:] = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    out = (
        integ[k:, k:] - integ[:-k, k:] - integ[k:, :-k] + integ[:-k, :-k]
    ) / float(k * k)
    return out


@dataclass
class SegmentSpec:
    index: int
    lithology: str
    grain_class: str
    bedding_angle: float          # 层理方向真值（度，相对水平）
    structure: str = "none"       # none / normal_fault / reverse_fault
    fault_y: int = 0              # 断层面行坐标
    fault_delta: float = 0.0      # 断层下盘方向突变（度）
    missing_intervals: list = field(default_factory=list)   # [(y0, y1)]
    blur_regions: list = field(default_factory=list)        # [(y0, y1, x0, x1)]
    text: str = ""
    expected_verdict: str = "consistent"  # actual / drift / consistent


def _describe(spec: SegmentSpec, dip: float) -> str:
    return (
        f"{spec.lithology}，{spec.grain_class}颗粒，平行层理，"
        f"层理倾角{dip:.0f}°，{STRUCT_CN[spec.structure]}"
    )


def build_specs(seed: int):
    """由种子确定性推出 4 个分段的参数与真值标签。"""
    rng = np.random.RandomState(seed)
    lithos = list(LITHOLOGIES)
    grains = list(GRAIN_CLASSES)
    specs = []
    for i in range(N_SEGMENTS):
        specs.append(
            SegmentSpec(
                index=i,
                lithology=lithos[rng.randint(len(lithos))],
                grain_class=grains[rng.randint(len(grains))],
                bedding_angle=float(rng.uniform(8.0, 24.0)),
            )
        )
    # seg0：常规段，叠加一个模糊区
    specs[0].blur_regions = [(40, 56, 30, 90)]
    specs[0].text = _describe(specs[0], specs[0].bedding_angle)
    # seg1：正断层，缺失段覆盖断层面（真实构造突变）
    specs[1].structure = "normal_fault"
    specs[1].fault_y = 48
    specs[1].fault_delta = 16.0
    specs[1].missing_intervals = [(40, 56)]
    specs[1].expected_verdict = "actual"
    specs[1].text = _describe(specs[1], specs[1].bedding_angle)
    # seg2：逆断层，缺失段覆盖断层面（真实构造突变）
    specs[2].structure = "reverse_fault"
    specs[2].fault_y = 64
    specs[2].fault_delta = -16.0
    specs[2].missing_intervals = [(56, 72)]
    specs[2].expected_verdict = "actual"
    specs[2].text = _describe(specs[2], specs[2].bedding_angle)
    # seg3：无构造，但描述文本倾角故意写偏 -> 补全应出现生成漂移
    specs[3].missing_intervals = [(36, 52)]
    specs[3].expected_verdict = "drift"
    wrong_dip = specs[3].bedding_angle + 30.0
    specs[3].text = _describe(specs[3], wrong_dip)
    return specs


def render_segment(spec: SegmentSpec, rng: np.random.RandomState):
    """渲染分段照片，并返回 (rgb, mask, orient_truth, grain_label)。"""
    h, w = SEG_H, CANVAS_W
    yy, xx = np.mgrid[0:h, 0:w]
    orient = np.full((h, w), spec.bedding_angle, dtype=np.float64)
    if spec.structure != "none":
        orient[yy >= spec.fault_y] += spec.fault_delta
    theta = np.deg2rad(orient)
    phase = (-xx * np.sin(theta) + yy * np.cos(theta)) / LAMBDA
    stripe = 28.0 * np.sin(2.0 * np.pi * phase)

    grain_px = GRAIN_CLASSES[spec.grain_class]
    noise = box_blur(rng.normal(0.0, 1.0, (h, w)), 2 * grain_px + 1)
    noise *= 14.0 / (noise.std() + 1e-9) * 0.35

    base = np.array(LITHOLOGIES[spec.lithology], dtype=np.float64)
    img = np.zeros((h, w, 3))
    for c in range(3):
        img[..., c] = base[c] + stripe + noise

    mask = np.zeros((h, w), dtype=np.uint8)
    for (y0, y1) in spec.missing_intervals:
        mask[y0:y1, :] = MASK_MISSING
        img[y0:y1, :, :] = np.array([38.0, 36.0, 34.0])  # 缺失段在照片上的背景
    for (y0, y1, x0, x1) in spec.blur_regions:
        mask[y0:y1, x0:x1] = MASK_BLUR
        for c in range(3):
            img[y0:y1, x0:x1, c] = box_blur(img[:, :, c], 5)[y0:y1, x0:x1]

    grain_label = np.full((h, w), GRAIN_ORDER.index(spec.grain_class), dtype=np.uint8)
    rgb = np.clip(img, 0, 255).astype(np.uint8)
    orient_truth = (orient % 180.0).astype(np.float32)
    return rgb, mask, orient_truth, grain_label


def mask_version_of(masks) -> str:
    digest = hashlib.sha1()
    for m in masks:
        digest.update(np.ascontiguousarray(m).tobytes())
    return digest.hexdigest()


def generate_sample(seed: int, out_dir: str) -> str:
    """生成整套样本并落盘，返回样本目录。"""
    os.makedirs(out_dir, exist_ok=True)
    specs = build_specs(seed)
    rng = np.random.RandomState(seed * 7919 + 13)
    masks = []
    segments_meta = []
    for spec in specs:
        rgb, mask, orient, grain = render_segment(spec, rng)
        i = spec.index
        Image.fromarray(rgb, "RGB").save(os.path.join(out_dir, f"seg{i}.png"))
        Image.fromarray(mask, "L").save(os.path.join(out_dir, f"mask{i}.png"))
        np.save(os.path.join(out_dir, f"orient{i}.npy"), orient)
        np.save(os.path.join(out_dir, f"grain{i}.npy"), grain)
        masks.append(mask)
        segments_meta.append(
            {
                "index": i,
                "lithology": spec.lithology,
                "grain_class": spec.grain_class,
                "bedding_angle": spec.bedding_angle,
                "structure": spec.structure,
                "fault_y": spec.fault_y,
                "fault_delta": spec.fault_delta,
                "missing_intervals": spec.missing_intervals,
                "blur_regions": spec.blur_regions,
                "text": spec.text,
                "expected_verdict": spec.expected_verdict,
            }
        )
    meta = {
        "seed": seed,
        "canvas": {"width": CANVAS_W, "segment_height": SEG_H, "segments": N_SEGMENTS},
        "mask_values": {"ok": 0, "missing": MASK_MISSING, "blur": MASK_BLUR},
        "condition_text_version": CONDITION_TEXT_VERSION,
        "mask_version": mask_version_of(masks),
        "mask_version_algo": MASK_VERSION_ALGO,
        "segments": segments_meta,
    }
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    return out_dir


@dataclass
class LoadedSegment:
    index: int
    image: np.ndarray
    mask: np.ndarray
    orient_truth: np.ndarray
    grain_truth: np.ndarray
    meta: dict


@dataclass
class Sample:
    seed: int
    meta: dict
    segments: list


def load_sample(sample_dir: str) -> Sample:
    """加载样本并校验尺寸与掩码取值，失败抛出 E_MASK（含分段与坐标）。"""
    with open(os.path.join(sample_dir, "meta.json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    width = meta["canvas"]["width"]
    height = meta["canvas"]["segment_height"]
    segments = []
    for seg_meta in meta["segments"]:
        i = seg_meta["index"]
        image = np.asarray(Image.open(os.path.join(sample_dir, f"seg{i}.png")).convert("RGB"))
        if image.shape != (height, width, 3):
            raise MaskError(
                f"分段图像尺寸不一致: 期望({height},{width},3) 实际{image.shape}",
                segment=i,
                coord=None,
            )
        mask = np.asarray(Image.open(os.path.join(sample_dir, f"mask{i}.png")))
        validate_mask(mask, (height, width), i)
        for (y0, y1) in seg_meta["missing_intervals"]:
            validate_interval(y0, y1, height, i)
        for rect in seg_meta["blur_regions"]:
            validate_blur_region(rect, width, height, i)
        orient = np.load(os.path.join(sample_dir, f"orient{i}.npy"))
        grain = np.load(os.path.join(sample_dir, f"grain{i}.npy"))
        if orient.shape != (height, width) or grain.shape != (height, width):
            raise MaskError(
                f"真值图尺寸不一致: orient{orient.shape} grain{grain.shape}",
                segment=i,
                coord=None,
            )
        segments.append(LoadedSegment(i, image, mask, orient, grain, seg_meta))
    return Sample(seed=meta["seed"], meta=meta, segments=segments)
