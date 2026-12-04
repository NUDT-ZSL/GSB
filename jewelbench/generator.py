"""固定种子样本生成器。

所有随机数来自 numpy.random.default_rng(seed)，同一组参数重放结果逐字节一致。
产出：多焦面整数像素序列、暗角增益场真值、几何/切面标注、重绘区与保护掩码、
接缝覆盖率真值，以及注入的保护区渗色与违序合成样本。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .geometry import (
    circle_mask,
    disk_mask,
    disk_supercover_coverage,
    gaussian_blur,
)
from .morphology import distance_to_foreground


@dataclass
class Sample:
    cfg: Config
    images: np.ndarray                 # (F,H,W,3) uint8 多焦面原图
    gain_truth: np.ndarray             # (H,W) 暗角增益场真值（乘性，>1）
    vignette_field: np.ndarray         # (H,W) 照度衰减场（<1），增益=1/衰减
    gain_truth_peak: float
    facet_mask: np.ndarray             # 切面（宝石）掩码
    bezel_mask: np.ndarray             # 镶口金属环掩码
    protected_mask: np.ndarray         # 保护掩码（金属环+内缩过渡带）
    repaint_mask: np.ndarray           # 可重绘区（含主动越界交叠）
    repaint_clean_mask: np.ndarray     # 未越界前的重绘区
    spots: np.ndarray                  # (N,3) 暗斑 (y,x,radius)
    sector_labels: np.ndarray          # (H,W) 切面扇区编号，背景为 -1
    seam_mask: np.ndarray              # 接缝环带
    seam_segment_id: np.ndarray        # (H,W) 接缝分段编号，非接缝为 -1
    seam_coverage_truth: np.ndarray    # (H,W) 接缝处物体覆盖率真值
    coverage_truth: np.ndarray         # (H,W) 重绘区边界次像素覆盖率真值
    repaint_layer: np.ndarray          # (H,W,3) float 重绘前景色（去暗斑后的干净切面）
    bleed_truth: np.ndarray            # (H,W) bool 注入的保护区渗色像素
    wrong_order_truth: np.ndarray      # (H,W) bool 注入的违序合成像素
    luma_span_truth: np.ndarray        # (S,) 逐接缝段亮度跨度真值
    hue_dev_truth: np.ndarray          # (S,) 逐接缝段色相偏差真值


def _radial_vignette(cfg: Config) -> np.ndarray:
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    xx += 0.5
    yy += 0.5
    rr = np.hypot(xx - cfg.vignette_center_x, yy - cfg.vignette_center_y)
    norm = rr / max(cfg.width, cfg.height)
    field = 1.0 - cfg.vignette_k2 * norm ** 2 - cfg.vignette_k4 * norm ** 4
    return np.clip(field, 0.35, 1.0)


def _sector_labels(cfg: Config, facet: np.ndarray) -> np.ndarray:
    yy, xx = np.mgrid[0:cfg.height, 0:cfg.width].astype(np.float64)
    xx += 0.5
    yy += 0.5
    angle = np.mod(np.arctan2(yy - cfg.center_y, xx - cfg.center_x), 2 * np.pi)
    labels = np.floor(angle / (2 * np.pi / cfg.n_sectors)).astype(np.int64)
    out = np.full((cfg.height, cfg.width), -1, dtype=np.int64)
    out[facet] = labels[facet]
    return out


def generate_sample(cfg: Config | None = None) -> Sample:
    cfg = cfg or Config()
    rng = np.random.default_rng(cfg.seed)
    h, w, f = cfg.height, cfg.width, cfg.n_focus

    # 几何掩码
    facet = circle_mask(w, h, cfg.center_x, cfg.center_y, cfg.gem_radius)
    bezel = disk_mask(w, h, cfg.center_x, cfg.center_y, cfg.bezel_inner, cfg.bezel_outer)
    transition = disk_mask(
        w, h, cfg.center_x, cfg.center_y,
        cfg.bezel_inner - cfg.transition_band, cfg.bezel_inner,
    )
    protected = bezel | transition

    # 切面扇区
    sectors = _sector_labels(cfg, facet)

    # 暗角真值
    vignette = _radial_vignette(cfg)
    gain_truth = 1.0 / vignette
    gain_peak = float(gain_truth.max())

    # 干净切面反射率：按扇区给不同的明亮冷色调
    base_hue = rng.uniform(0, 1, size=cfg.n_sectors)
    reflectance = np.zeros((h, w, 3), dtype=np.float64)
    for s in range(cfg.n_sectors):
        sel = sectors == s
        tone = np.array([0.62, 0.78, 0.92]) + 0.18 * base_hue[s]
        jitter = rng.normal(0, 0.02, size=3)
        reflectance[sel] = np.clip(tone + jitter, 0.0, 1.0)
    # 金属镶口反射率（暖金色，带环向条纹）
    metal = np.array([0.95, 0.78, 0.42])
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    ring_ang = np.arctan2(yy + 0.5 - cfg.center_y, xx + 0.5 - cfg.center_x)
    stripe = 0.05 * np.sin(6 * ring_ang)
    metal_field = np.clip(metal[None, None, :] + stripe[..., None], 0, 1)

    # 暗斑：前 n-1 个落在切面深处，最后一个刻意靠近镶口内缘以便笔刷越界
    spots = []
    attempts = 0
    while len(spots) < cfg.n_spots - 1 and attempts < 1000:
        attempts += 1
        px = rng.uniform(0.15 * w, 0.85 * w)
        py = rng.uniform(0.15 * h, 0.85 * h)
        rad = rng.uniform(3.0, 6.0)
        if np.hypot(px - cfg.center_x, py - cfg.center_y) < cfg.bezel_inner - 14:
            spots.append((py, px, rad))
    # 靠近接缝的暗斑：中心半径取 bezel_inner-8，外扩后可伸入保护过渡带
    edge_ang = rng.uniform(0, 2 * np.pi)
    edge_radius_pos = cfg.bezel_inner - 8.0
    edge_rad = rng.uniform(4.0, 6.0)
    spots.append((
        cfg.center_y + edge_radius_pos * np.sin(edge_ang),
        cfg.center_x + edge_radius_pos * np.cos(edge_ang),
        edge_rad,
    ))
    spots = np.array(spots, dtype=np.float64)

    # 重绘区 = 暗斑笔刷盘的并集，再向接缝方向主动越界 repaint_overlap 像素
    repaint_clean = np.zeros((h, w), dtype=bool)
    spot_coverage = np.zeros((h, w), dtype=np.float64)
    for py, px, rad in spots:
        repaint_clean |= circle_mask(w, h, px, py, rad)
        spot_coverage = np.maximum(
            spot_coverage, disk_supercover_coverage(w, h, px, py, rad, sub=8)
        )
    # 主动越界：取最靠近镶口内缘的一个暗斑，沿径向外扩
    nearest = min(
        spots, key=lambda s: np.hypot(s[1] - cfg.center_x, s[0] - cfg.center_y)
    )
    ny, nx, nr = nearest
    outward_r = nr + cfg.repaint_overlap
    repaint_mask = repaint_clean | circle_mask(w, h, nx, ny, outward_r)
    repaint_mask &= facet
    repaint_clean &= facet

    # 重绘覆盖率真值：盘内为超采样覆盖率，盘外保留一个笔刷羽化环（线性衰减）
    outward_cov = disk_supercover_coverage(w, h, nx, ny, outward_r, sub=8)
    coverage_truth = np.maximum(spot_coverage, outward_cov)
    feather = np.zeros((h, w), dtype=np.float64)
    for py, px, rad in spots:
        ring_cov = disk_supercover_coverage(
            w, h, px, py, rad + cfg.brush_radius, sub=8
        )
        feather = np.maximum(feather, ring_cov)
    # 羽化环只作用于重绘区外，且随到盘边距离衰减
    coverage_truth = np.where(repaint_mask, coverage_truth, feather)
    coverage_truth[~facet] = 0.0

    # 接缝环带与分段
    seam_mask = disk_mask(
        w, h, cfg.center_x, cfg.center_y,
        cfg.bezel_inner - cfg.seam_ring_width,
        cfg.bezel_inner + cfg.seam_ring_width,
    )
    angle = np.mod(
        np.arctan2(yy + 0.5 - cfg.center_y, xx + 0.5 - cfg.center_x), 2 * np.pi
    )
    seg = np.floor(angle / (2 * np.pi / cfg.seam_segments)).astype(np.int64)
    seam_segment_id = np.full((h, w), -1, dtype=np.int64)
    seam_segment_id[seam_mask] = seg[seam_mask]
    # 接缝覆盖率真值：物体（宝石）覆盖比例
    rr = np.hypot(xx + 0.5 - cfg.center_x, yy + 0.5 - cfg.center_y)
    seam_coverage = np.clip(
        (cfg.bezel_inner + cfg.seam_ring_width - rr) / (2 * cfg.seam_ring_width), 0.0, 1.0
    )
    seam_coverage_truth = np.where(seam_mask, seam_coverage, 0.0)

    # 理想照度下的干净场景（无暗角、无噪声）
    clean = np.zeros((h, w, 3), dtype=np.float64)
    clean[facet] = reflectance[facet]
    clean[bezel] = metal_field[bezel]
    repaint_layer = clean.copy()

    # 注入暗灰色斑（缺陷），重绘的目的就是抹掉它们
    defective = clean.copy()
    for py, px, rad in spots:
        spot = circle_mask(w, h, px, py, rad)
        defective[spot] = np.array([0.28, 0.30, 0.33])

    # 多焦面成像：离焦模糊 + 暗角 + 噪声，量化为整数像素
    images = np.zeros((f, h, w, 3), dtype=np.uint8)
    sharp_focus = f // 2
    for k in range(f):
        sigma = cfg.defocus_base * abs(k - sharp_focus)
        focused = gaussian_blur(defective, sigma)
        lit = focused * vignette[..., None] * cfg.illuminance
        lit += rng.normal(0, cfg.noise_sigma, size=lit.shape)
        images[k] = np.clip(np.rint(lit), 0, 255).astype(np.uint8)

    # 注入保护区渗色样本：保护带内、与重绘区相邻且位于接缝附近的像素被画上彩色
    to_repaint = distance_to_foreground(repaint_mask)  # 前景外像素到重绘区距离，>=1
    bleed = protected & ~repaint_mask
    bleed = bleed & (to_repaint >= 1) & (to_repaint <= max(2, cfg.brush_radius // 2))
    bleed &= seam_mask  # 限定在接缝环带，数量可控

    # 注入违序合成样本：本应最后做 alpha 混合，却把重绘层直接覆盖到保护带
    wrong_order = protected & (to_repaint >= 1) & (to_repaint <= 2)
    wrong_order &= ~bleed

    # 逐接缝段真值：基于干净场景在接缝两侧的均值差（0-255 成像量纲，无暗角）
    luma_span_truth = np.zeros(cfg.seam_segments, dtype=np.float64)
    hue_dev_truth = np.zeros(cfg.seam_segments, dtype=np.float64)
    clean_255 = clean * 255.0
    for seg_idx in range(cfg.seam_segments):
        in_band = (seam_segment_id == seg_idx) & (rr < cfg.bezel_inner)
        out_band = (seam_segment_id == seg_idx) & (rr >= cfg.bezel_inner)
        li = _luma(clean_255[in_band]).mean() if in_band.any() else 0.0
        lo = _luma(clean_255[out_band]).mean() if out_band.any() else 0.0
        luma_span_truth[seg_idx] = abs(lo - li)
        hi = _hue(clean_255[in_band]).mean() if in_band.any() else 0.0
        ho = _hue(clean_255[out_band]).mean() if out_band.any() else 0.0
        dh = abs(ho - hi)
        hue_dev_truth[seg_idx] = min(dh, 360.0 - dh)  # 环形色相偏差，限制在 0-180

    return Sample(
        cfg=cfg,
        images=images,
        gain_truth=gain_truth,
        vignette_field=vignette,
        gain_truth_peak=gain_peak,
        facet_mask=facet,
        bezel_mask=bezel,
        protected_mask=protected,
        repaint_mask=repaint_mask,
        repaint_clean_mask=repaint_clean,
        spots=spots,
        sector_labels=sectors,
        seam_mask=seam_mask,
        seam_segment_id=seam_segment_id,
        seam_coverage_truth=seam_coverage_truth,
        coverage_truth=coverage_truth,
        repaint_layer=repaint_layer,
        bleed_truth=bleed,
        wrong_order_truth=wrong_order,
        luma_span_truth=luma_span_truth,
        hue_dev_truth=hue_dev_truth,
    )


def _luma(rgb: np.ndarray) -> np.ndarray:
    rgb = np.atleast_2d(rgb).astype(np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _hue(rgb: np.ndarray) -> np.ndarray:
    """0-360 度色相，灰度像素返回 0。"""
    rgb = np.atleast_2d(rgb).astype(np.float64)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    delta = mx - mn
    hue = np.zeros_like(mx)
    safe_delta = np.where(delta == 0, 1.0, delta)
    mask = (delta > 1e-9) & (mx == r)
    hue[mask] = (60 * ((g - b) / safe_delta))[mask] % 360
    mask = (delta > 1e-9) & (mx == g)
    hue[mask] = (60 * ((b - r) / safe_delta) + 120)[mask]
    mask = (delta > 1e-9) & (mx == b)
    hue[mask] = (60 * ((r - g) / safe_delta) + 240)[mask]
    return hue
