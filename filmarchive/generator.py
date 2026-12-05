"""确定性合成底片扫描样本生成器。

固定整数种子 -> 多张底片扫描图，每张包含：
  * 已知色温偏移的通道增益 gains；
  * 径向二次暗角曲线 V(r)=1-k*r^2；
  * 固定种子的胶片颗粒高斯噪声；
  * 中性灰块区域（用于校正估计）；
  * 面部/暗部渐变/细密纹理/高对比边缘四个分区掩码。

输出底片 PNG（255 取反）与解析真值 npz，并写入 manifest 声明尺寸/位深/块尺寸。
"""

import json
from pathlib import Path

import numpy as np
from PIL import Image

from . import config as C
from .errors import (
    E_INVALID_DECLARATION,
    E_MISSING_GAIN_TRUTH,
    E_MISSING_TRUTH,
    E_SHAPE_MISMATCH,
    PipelineError,
)

#: 默认固定种子（多张样本依次 +1）
BASE_SEED = 20260101
DEFAULT_SAMPLE_COUNT = 3

#: 中性灰块布局：(x0, x1, y0, y1, 灰级)，两行覆盖不同径向半径以识别暗角系数
NEUTRAL_BLOCKS = (
    (148, 172, 4, 24, 104),
    (240, 264, 4, 24, 104),
    (296, 320, 96, 120, 104),
    (0, 24, 96, 120, 104),
    (56, 80, 224, 240, 104),
    (296, 320, 224, 240, 104),
)

#: 主分区布局：(zone, x0, x1, y0, y1)
ZONE_LAYOUT = (
    (C.ZONE_FACE, 0, 120, 32, 144),
    (C.ZONE_DARK_GRADIENT, 0, 120, 152, 232),
    (C.ZONE_FINE_TEXTURE, 128, 232, 32, 144),
    (C.ZONE_EDGE, 240, 320, 32, 144),
)

TRUTH_KEYS = (
    "gains",
    "vignette_k",
    "center",
    "mask",
    "neutral_mask",
    "latent_pos",
    "vignette_map",
    "seed",
    "image_height",
    "image_width",
    "bit_depth",
    "block_size",
)


def _radial_grid(height, width):
    """返回归一化半径平方网格与图像中心坐标。"""
    center_x = (width - 1) / 2.0
    center_y = (height - 1) / 2.0
    max_radius = np.hypot(center_x, center_y)
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    radius_sq = ((xs - center_x) ** 2 + (ys - center_y) ** 2) / max_radius**2
    return radius_sq, (center_y, center_x), max_radius


def build_latent_scene(rng):
    """构造干净的潜在正片场景与分区掩码（无增益/暗角/颗粒）。"""
    height, width = C.IMAGE_HEIGHT, C.IMAGE_WIDTH
    latent = np.empty((height, width, 3), dtype=np.float64)
    # 缓慢变化的背景底
    base_value = 100.0 - 12.0 * np.linspace(0.0, 1.0, height, dtype=np.float64)[:, None]
    latent[:] = base_value[:, :, None]

    mask = np.full((height, width), C.ZONE_NONE, dtype=np.uint8)
    neutral_mask = np.zeros((height, width), dtype=bool)

    for zone, x0, x1, y0, y1 in ZONE_LAYOUT:
        mask[y0:y1, x0:x1] = zone
        if zone == C.ZONE_FACE:
            # 椭圆面部：平滑明暗 + 双眼与嘴部结构
            ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float64)
            ellipse = ((xs - 60.0) / 58.0) ** 2 + ((ys - 88.0) / 54.0) ** 2
            face_value = np.clip(168.0 - 42.0 * ellipse, 82.0, 168.0)
            for eye_x in (40.0, 80.0):
                eye = ((xs - eye_x) ** 2 + (ys - 86.0) ** 2) <= 36.0
                face_value[eye] = 62.0
            mouth = (ys >= 118.0) & (ys <= 122.0) & (xs >= 36.0) & (xs <= 84.0)
            face_value[mouth] = 88.0
            latent[y0:y1, x0:x1] = face_value[:, :, None]
        elif zone == C.ZONE_DARK_GRADIENT:
            # 暗部平滑渐变（压缩后最容易出现色带）
            t = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float64)
            gradient = 22.0 + 56.0 * t
            latent[y0:y1, x0:x1] = gradient[:, None, None]
        elif zone == C.ZONE_FINE_TEXTURE:
            # 高频细密棋盘纹理
            ys, xs = np.mgrid[y0:y1, x0:x1]
            checker = ((xs // 3 + ys // 3) % 2).astype(np.float64)
            texture = 112.0 + 36.0 * checker
            latent[y0:y1, x0:x1] = texture[:, :, None]
        elif zone == C.ZONE_EDGE:
            # 锐利高对比垂直边缘（振铃来源）
            region = np.full((y1 - y0, x1 - x0), 60.0, dtype=np.float64)
            region[:, 40:] = 200.0
            latent[y0:y1, x0:x1] = region[:, :, None]

    for x0, x1, y0, y1, gray in NEUTRAL_BLOCKS:
        latent[y0:y1, x0:x1] = float(gray)
        mask[y0:y1, x0:x1] = C.ZONE_NEUTRAL
        neutral_mask[y0:y1, x0:x1] = True

    latent_uint8 = np.clip(np.rint(latent), 0, 255).astype(np.uint8)
    return latent_uint8, mask, neutral_mask


def generate_sample(seed, index):
    """按固定整数种子生成一张合成底片扫描图及全部解析真值。"""
    rng = np.random.default_rng(seed)
    # 解析真值参数（确定性抽取）
    gains = np.array(
        [
            float(rng.uniform(1.06, 1.24)),
            1.0,
            float(rng.uniform(0.76, 0.93)),
        ],
        dtype=np.float64,
    )
    vignette_k = float(rng.uniform(0.12, 0.22))
    grain_sigma = float(rng.uniform(3.5, 5.5))

    latent_pos, mask, neutral_mask = build_latent_scene(rng)
    radius_sq, center, _ = _radial_grid(C.IMAGE_HEIGHT, C.IMAGE_WIDTH)
    vignette_map = (1.0 - vignette_k * radius_sq).astype(np.float32)

    grain_rng = np.random.default_rng(np.uint64(seed) ^ np.uint64(0x9E3779B9))
    grain = grain_rng.normal(0.0, grain_sigma, latent_pos.shape)
    degraded = (
        latent_pos.astype(np.float64) * gains[None, None, :] * vignette_map[:, :, None]
        + grain
    )
    scan = np.clip(np.rint(degraded), 0, 255).astype(np.uint8)
    negative = (255 - scan).astype(np.uint8)

    truth = {
        "gains": gains.astype(np.float64),
        "vignette_k": vignette_k,
        "center": np.array(center, dtype=np.float64),
        "mask": mask,
        "neutral_mask": neutral_mask,
        "latent_pos": latent_pos,
        "vignette_map": vignette_map,
        "grain_sigma": grain_sigma,
        "seed": int(seed),
        "index": int(index),
        "image_height": C.IMAGE_HEIGHT,
        "image_width": C.IMAGE_WIDTH,
        "bit_depth": C.BITS_PER_CHANNEL,
        "block_size": C.BLOCK_SIZE,
    }
    return negative, scan, truth


def write_samples(samples_dir, count=DEFAULT_SAMPLE_COUNT, base_seed=BASE_SEED):
    """生成并落盘全部样本，返回 manifest 声明列表。"""
    samples_dir = Path(samples_dir)
    samples_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for index in range(count):
        seed = base_seed + index
        negative, scan, truth = generate_sample(seed, index)
        name = "sample_%03d" % index
        neg_path = samples_dir / (name + "_neg.png")
        truth_path = samples_dir / (name + "_truth.npz")
        Image.fromarray(negative, mode="RGB").save(neg_path, format="PNG")
        np.savez(truth_path, **truth)
        manifest.append(
            {
                "name": name,
                "index": index,
                "seed": seed,
                "negative_file": neg_path.name,
                "truth_file": truth_path.name,
                "image_height": C.IMAGE_HEIGHT,
                "image_width": C.IMAGE_WIDTH,
                "bit_depth": C.BITS_PER_CHANNEL,
                "block_size": C.BLOCK_SIZE,
            }
        )
    with open(samples_dir / "manifest.json", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    return manifest


def load_sample(truth_path, negative_path=None):
    """读取真值并做尺寸/位深/块尺寸与必需字段校验。"""
    truth_path = Path(truth_path)
    if not truth_path.exists():
        raise PipelineError(E_MISSING_TRUTH, "真值文件不存在: %s" % truth_path)
    with np.load(truth_path, allow_pickle=False) as data:
        truth = {key: data[key] for key in data.files}

    missing = [key for key in TRUTH_KEYS if key not in truth]
    if "gains" in missing:
        missing.remove("gains")
        raise PipelineError(E_MISSING_GAIN_TRUTH, "色温增益真值缺失: %s" % truth_path)
    if missing:
        raise PipelineError(E_MISSING_TRUTH, "真值缺少字段 %s: %s" % (missing, truth_path))

    height = int(truth["image_height"])
    width = int(truth["image_width"])
    if int(truth["bit_depth"]) != C.BITS_PER_CHANNEL:
        raise PipelineError(
            E_INVALID_DECLARATION,
            "位深声明 %s != %d" % (truth["bit_depth"], C.BITS_PER_CHANNEL),
        )
    block = int(truth["block_size"])
    if block != C.BLOCK_SIZE or height % block or width % block:
        raise PipelineError(
            E_INVALID_DECLARATION,
            "块尺寸声明非法: block=%d 尺寸=%dx%d" % (block, height, width),
        )
    for key in ("mask", "neutral_mask", "latent_pos", "vignette_map"):
        array = truth[key]
        if array.shape[:2] != (height, width):
            raise PipelineError(
                E_SHAPE_MISMATCH,
                "%s 形状 %s 与声明尺寸 %dx%d 不匹配"
                % (key, array.shape, height, width),
            )
    if truth["latent_pos"].shape != (height, width, 3):
        raise PipelineError(
            E_SHAPE_MISMATCH,
            "latent_pos 通道形状非法: %s" % (truth["latent_pos"].shape,),
        )

    negative = None
    if negative_path is not None:
        negative_path = Path(negative_path)
        if not negative_path.exists():
            raise PipelineError(E_MISSING_TRUTH, "底片文件不存在: %s" % negative_path)
        negative = np.asarray(Image.open(negative_path).convert("RGB"), dtype=np.uint8)
        if negative.shape != (height, width, 3):
            raise PipelineError(
                E_SHAPE_MISMATCH,
                "底片形状 %s 与声明尺寸 %dx%d 不匹配"
                % (negative.shape, height, width),
            )
    return truth, negative
