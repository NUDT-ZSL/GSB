"""固定种子的珠宝多焦面微距确定性样本生成器。

产出（全部可复现，同参数重放两次逐像素一致）：
  - 整数像素 8bit 多焦面图像序列（含偏心径向暗角、离焦模糊、读出噪声）；
  - 各焦面标称焦距；
  - 逐焦面暗角增益场真值（乘性场，中心归一为 1）；
  - 清晰结构参考图（全焦面清晰、未压暗角）；
  - 构造离焦位置标注（逐焦面离焦掩码 + 全序列掩码）；
  - 人为注入的暗角残余样本（用于核对可疑像素清单覆盖率）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .utils import GREY_MAX, GREY_MIN, ensure_dir, save_json, save_npy, save_png, to_uint8


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261203
    width: int = 320
    height: int = 384
    n_focus: int = 6
    base_grey: int = 158
    # 偏心暗角：光轴中心偏离图像中心，r2/r4 为径向衰减系数
    vignette_center_x: float = 0.58
    vignette_center_y: float = 0.46
    vignette_r2: float = 0.85
    vignette_r4: float = 0.75
    noise_sigma: float = 2.4
    # 注入残余暗角（角落斑块），固定位置与强度
    residual_patch: tuple[int, int, int, int] = (4, 4, 30, 26)
    residual_strength: float = 0.55


def _facet_scene(
    rng: np.random.Generator, cfg: GeneratorConfig
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """规则多边形切面网格的反射灰度场与切面边缘掩码。

    采用交错棋盘式反射分配，使任意大尺度窗口内高/低反射严格均衡，
    场景本身的平滑照明残差趋近于零，暗角照明场可被形态学背景干净分离。
    """
    cell_w, cell_h = 14, 16
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    col_idx = np.clip((xx // cell_w).astype(int), 0, cfg.width // cell_w + 1)
    row_idx = np.clip((yy // cell_h).astype(int), 0, cfg.height // cell_h + 1)
    ncol, nrow = int(col_idx.max()) + 1, int(row_idx.max()) + 1
    checker = ((np.indices((nrow, ncol)).sum(axis=0)) % 2).astype(bool)
    high = 1.0 + rng.uniform(0.0, 0.035, size=(nrow, ncol))
    low = 1.0 - rng.uniform(0.0, 0.035, size=(nrow, ncol))
    reflect = np.where(checker, high, low)
    scene = cfg.base_grey * reflect[row_idx, col_idx]

    # 切面边缘：规则网格线（含轻微错位的斜切感）
    edge = ((xx % cell_w) == 0) | ((yy % cell_h) == 0)
    scene[edge] = np.clip(scene[edge] + 12.0, GREY_MIN, GREY_MAX)

    # 切面内部确定性微纹理：每个像素独立的小幅高频起伏，
    # 使平坦区域也携带可聚焦的高频能量，离焦后显著衰减。
    # 使用独立 RNG 流，避免场景几何调整改变微纹理而影响全链路稳定性
    micro_rng = np.random.default_rng(cfg.seed ^ 0x5EED)
    micro = micro_rng.uniform(-5.0, 5.0, size=scene.shape)
    scene = np.clip(scene + micro, GREY_MIN, GREY_MAX)
    # 镶口间隙：底部小尺度暗缝（局部结构，不破坏照明场平稳性），作为真实暗结构
    gap_mask = (
        (xx > cfg.width * 0.18)
        & (xx < cfg.width * 0.82)
        & (yy > cfg.height * 0.87)
        & (yy < cfg.height * 0.89)
    )
    scene[gap_mask] = np.clip(scene[gap_mask] * 0.35, GREY_MIN, GREY_MAX)
    gap_mask_final = gap_mask

    return scene, edge, gap_mask_final


def _depth_map(rng: np.random.Generator, cfg: GeneratorConfig) -> np.ndarray:
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    nx = xx / cfg.width
    ny = yy / cfg.height
    depth = (
        0.55
        + 0.30 * np.sin(2.0 * np.pi * nx * 1.3 + rng.uniform(0.0, 2.0 * np.pi))
        + 0.26 * np.cos(2.0 * np.pi * ny * 1.1 + rng.uniform(0.0, 2.0 * np.pi))
        + 0.12 * (nx - 0.5)
    )
    # 归一到略超焦面覆盖的范围 [-1, n_focus]，两端形成无焦面的真实离焦带
    depth = (depth - depth.min()) / (depth.max() - depth.min()) * (cfg.n_focus + 1.0) - 1.0
    return depth


def _gaussian_kernel1d(sigma: float, radius: int) -> np.ndarray:
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / max(sigma, 1e-6)) ** 2)
    return k / k.sum()


def _blur(image: np.ndarray, sigma: float) -> np.ndarray:
    """可分离高斯模糊；sigma 很小（<=0.35）时近似为原图。"""
    if sigma <= 0.35:
        return image.copy()
    radius = max(1, int(np.ceil(3.0 * sigma)))
    kernel = _gaussian_kernel1d(sigma, radius)
    padded = np.pad(image, ((radius, radius), (0, 0)), mode="reflect")
    tmp = np.empty_like(image)
    for i in range(image.shape[0]):
        window = padded[i:i + 2 * radius + 1, :]
        tmp[i] = np.tensordot(kernel, window, axes=(0, 0))
    padded = np.pad(tmp, ((0, 0), (radius, radius)), mode="reflect")
    out = np.empty_like(image)
    for j in range(image.shape[1]):
        window = padded[:, j:j + 2 * radius + 1]
        out[:, j] = np.tensordot(window, kernel, axes=(1, 0))
    return out


def vignette_truth(cfg: GeneratorConfig) -> np.ndarray:
    """构造偏心径向暗角增益场真值，逐焦面仅幅度不同（光轴位置一致）。"""
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    cx, cy = cfg.vignette_center_x * cfg.width, cfg.vignette_center_y * cfg.height
    norm = np.hypot(cfg.width, cfg.height)
    r2 = ((xx - cx) ** 2 + (yy - cy) ** 2) / (norm ** 2)
    field = 1.0 - cfg.vignette_r2 * r2 - cfg.vignette_r4 * (r2 ** 2)
    return np.clip(field, 0.45, 1.0)


def generate(cfg: GeneratorConfig | None = None) -> dict:
    cfg = cfg or GeneratorConfig()
    rng = np.random.default_rng(cfg.seed)

    scene, facet_edge, gap_mask = _facet_scene(rng, cfg)
    depth = _depth_map(rng, cfg)
    focal_planes = np.linspace(0.0, cfg.n_focus - 1, cfg.n_focus)

    base_vignette = vignette_truth(cfg)
    true_peak = float(1.0 - base_vignette.min())  # 构造暗角真值峰值（最大衰减量）

    images = np.empty((cfg.n_focus, cfg.height, cfg.width), dtype=np.uint8)
    gains = np.empty((cfg.n_focus, cfg.height, cfg.width), dtype=np.float64)
    defocus_masks = np.empty((cfg.n_focus, cfg.height, cfg.width), dtype=bool)
    blur_sigmas = np.empty((cfg.n_focus, cfg.height, cfg.width), dtype=np.float64)

    # 注入残余：固定角落斑块，仅在第 0 焦面的暗角场上叠加额外衰减
    px, py, pw, ph = cfg.residual_patch

    for k, plane in enumerate(focal_planes):
        dist = np.abs(depth - plane)
        sigma = 2.0 * dist
        blur_sigmas[k] = sigma
        defocus_masks[k] = dist > 0.45
        # 离散深度相关模糊：按深度差量化为固定档位，每档一次全局模糊后按像素选档。
        # sigma 严格随深度差单调增大，保证离焦区边缘锐度可被焦点度量区分。
        # 最近焦面距离小的像素完全清晰（sigma=0），离焦区跳到大 sigma 档，拉开锐度差
        # 清晰档与离焦档之间拉开更大模糊间隔，保证焦点度量双峰可分
        level_edges = np.array([0.0, 0.35, 0.7, 1.1, 1.7, 2.5, 7.0])
        level_sigmas = np.array([0.0, 0.0, 2.0, 3.2, 4.4, 5.6, 7.0])
        blurred_bands = [_blur(scene, float(sv)) for sv in level_sigmas]
        band_index = np.searchsorted(level_edges, sigma, side="right") - 1
        band_index = np.clip(band_index, 0, len(blurred_bands) - 1)
        layered = np.choose(band_index, blurred_bands)

        # 逐焦面暗角幅度在真值附近小幅确定性变化
        amplitude = 0.85 + 0.08 * np.sin(k * 1.7 + cfg.seed % 7)
        gain_k = 1.0 - amplitude * (1.0 - base_vignette)
        if k == 0:
            gain_k[py:py + ph, px:px + pw] *= 1.0 - cfg.residual_strength
        gains[k] = gain_k

        exposed = layered * gain_k
        noise = rng.normal(0.0, cfg.noise_sigma, size=exposed.shape)
        images[k] = to_uint8(exposed + noise)

    reference = to_uint8(scene)  # 清晰结构参考图：全清晰、无暗角、无噪声
    # 像素级离焦区：该像素到最近焦面的深度差仍超过阈值，即没有任何焦面能清晰成像
    min_focus_distance = np.min(
        [np.abs(depth - plane) for plane in focal_planes], axis=0
    )
    any_defocus = min_focus_distance > 0.45

    return {
        "config": cfg,
        "images": images,
        "gains": gains,
        "reference": reference,
        "facet_edge": facet_edge,
        "gap_mask": gap_mask,
        "depth": depth,
        "focal_planes": focal_planes,
        "defocus_masks": defocus_masks,
        "any_defocus": any_defocus,
        "blur_sigmas": blur_sigmas,
        "true_peak": true_peak,
        "residual_patch": cfg.residual_patch,
    }


def save_sample(sample: dict, out_dir: str) -> dict:
    cfg: GeneratorConfig = sample["config"]
    root = ensure_dir(out_dir)
    raw_dir = ensure_dir(f"{root}/raw")
    gain_dir = ensure_dir(f"{root}/gain_truth")
    defocus_dir = ensure_dir(f"{root}/defocus_truth")
    for k in range(cfg.n_focus):
        save_png(sample["images"][k], f"{raw_dir}/focus_{k:02d}.png")
        save_npy(sample["gains"][k], f"{gain_dir}/gain_{k:02d}.npy")
        save_png(to_uint8(sample["gains"][k] * GREY_MAX), f"{gain_dir}/gain_{k:02d}.png")
        save_png((sample["defocus_masks"][k].astype(np.uint8) * GREY_MAX), f"{defocus_dir}/defocus_{k:02d}.png")
    save_png(sample["reference"], f"{root}/reference.png")
    save_png((sample["facet_edge"].astype(np.uint8) * GREY_MAX), f"{root}/facet_edge.png")
    save_npy(sample["facet_edge"].astype(np.uint8), f"{root}/facet_edge.npy")
    save_npy(sample["gap_mask"].astype(np.uint8), f"{root}/gap_mask.npy")
    save_npy(sample["depth"], f"{root}/depth.npy")
    save_npy(sample["any_defocus"].astype(np.uint8), f"{root}/defocus_truth_any.npy")
    meta = {
        "seed": cfg.seed,
        "width": cfg.width,
        "height": cfg.height,
        "n_focus": cfg.n_focus,
        "focal_planes": [float(v) for v in sample["focal_planes"]],
        "true_peak": sample["true_peak"],
        "residual_patch": list(sample["residual_patch"]),
        "residual_strength": cfg.residual_strength,
        "vignette_center": [cfg.vignette_center_x, cfg.vignette_center_y],
        "vignette_coeffs": [cfg.vignette_r2, cfg.vignette_r4],
        "grey_valid_range": [GREY_MIN, GREY_MAX],
    }
    save_json(meta, f"{root}/sample_meta.json")
    return meta
