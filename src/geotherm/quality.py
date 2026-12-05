"""去交错质量核验：交错残留能量、边缘锯齿度量与锯齿行区定位。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def as_float(img: np.ndarray) -> np.ndarray:
    return img.astype(np.float64, copy=False)


def comb_energy(img: np.ndarray) -> float:
    """交错残留能量：纵向 Nyquist 交替分量（二阶差分中心残差）的均方能量。

    隔行锯齿在相邻行之间产生交替的高频跳变，该指标对其敏感；
    普通平滑画面/自然水平边缘数值较低。单位为灰度值平方（0..255 量纲）。
    """
    f = as_float(img)
    center = f[1:-1, :] - 0.5 * (f[:-2, :] + f[2:, :])
    return float(np.mean(center * center))


def jaggedness(img: np.ndarray) -> tuple[float, float]:
    """边缘锯齿度量，返回 (平均绝对二阶差分, 锯齿归一化比)。

    锯齿归一化比 = 交错残留能量(二阶 Nyquist 残差均方) / 纵向一阶梯度能量，
    无量纲；场合并交织帧因行间时间错位比值偏高，空域插值帧偏低。
    """
    f = as_float(img)
    d1 = np.abs(np.diff(f, axis=0))
    d2 = np.abs(f[2:, :] - 2.0 * f[1:-1, :] + f[:-2, :])
    mean_d2 = float(np.mean(d2))
    grad_energy = float(np.mean(np.diff(f, axis=0) ** 2))
    comb = comb_energy(f)
    return mean_d2, comb / (grad_energy + 1e-9)


def row_comb_profile(img: np.ndarray) -> np.ndarray:
    """逐行交错强度剖面（长度 H，端点为 0），坐标即重建帧实际像素行。"""
    f = as_float(img)
    h = f.shape[0]
    profile = np.zeros(h, dtype=np.float64)
    center = f[1:-1, :] - 0.5 * (f[:-2, :] + f[2:, :])
    profile[1:-1] = np.mean(center * center, axis=1)
    return profile


@dataclass
class Region:
    region_id: str
    row_start: int          # 0-based 含
    row_end: int            # 0-based 半开（不含）
    row_first_1based: int
    row_last_1based: int    # 1-based 含
    score_max: float
    score_mean: float
    center_row: float

    def as_dict(self) -> dict:
        return {
            "region_id": self.region_id,
            "row_start_0based": self.row_start,
            "row_end_exclusive_0based": self.row_end,
            "row_first_line_1based": self.row_first_1based,
            "row_last_line_1based": self.row_last_1based,
            "score_max": round(self.score_max, 4),
            "score_mean": round(self.score_mean, 4),
            "center_row_0based": round(self.center_row, 2),
        }


def localize_regions(img: np.ndarray, comb_threshold: float, band_height: int = 6,
                     clip_id: str = "", frame: int = -1,
                     prominence_ratio: float = 0.5) -> list[Region]:
    """把超过交错阈值的相邻水平条带合并为锯齿主要分布行区。

    行区坐标直接取自重建帧像素网格，可与诊断视图框选位置一一对应。
    条带入选阈值取 ``max(绝对残留阈值, prominence_ratio × 全帧最强条带得分)``，
    只保留主要锯齿区域，避免把所有强边缘都框出。
    """
    profile = row_comb_profile(img)
    h = profile.shape[0]
    band_scores = []
    for y0 in range(0, h, band_height):
        y1 = min(h, y0 + band_height)
        band_scores.append((y0, y1, float(np.mean(profile[y0:y1]))))
    peak = max((b[2] for b in band_scores), default=0.0)
    cutoff = max(float(comb_threshold), float(prominence_ratio) * peak)
    hot = [b for b in band_scores if b[2] >= cutoff]
    if not hot:
        return []
    regions: list[Region] = []
    cur_y0, cur_y1, scores = hot[0][0], hot[0][1], [hot[0][2]]
    for y0, y1, score in hot[1:]:
        if y0 <= cur_y1:  # 相邻条带合并
            cur_y1 = max(cur_y1, y1)
            scores.append(score)
        else:
            regions.append(_make_region(clip_id, frame, len(regions) + 1,
                                        cur_y0, cur_y1, scores))
            cur_y0, cur_y1, scores = y0, y1, [score]
    regions.append(_make_region(clip_id, frame, len(regions) + 1,
                                cur_y0, cur_y1, scores))
    return regions


def _make_region(clip_id: str, frame: int, idx: int, y0: int, y1: int,
                 scores: list[float]) -> Region:
    return Region(
        region_id=f"{clip_id}#f{frame:03d}#R{idx}",
        row_start=y0,
        row_end=y1,
        row_first_1based=y0 + 1,
        row_last_1based=y1,
        score_max=max(scores),
        score_mean=float(np.mean(scores)),
        center_row=0.5 * (y0 + y1 - 1),
    )


def evaluate_quality(img: np.ndarray, cfg_processing: dict, clip_id: str = "",
                     frame: int = -1) -> dict:
    """计算单帧全部质量指标与行区。"""
    comb_thr = float(cfg_processing["comb_energy_threshold"])
    jag_thr = float(cfg_processing["jag_ratio_threshold"])
    band_h = int(cfg_processing["band_height_rows"])
    comb = comb_energy(img)
    jag_abs, jag_ratio = jaggedness(img)
    prom = float(cfg_processing.get("region_prominence_ratio", 0.5))
    regions = localize_regions(img, comb_thr, band_h, clip_id, frame, prom)
    return {
        "comb_residual": comb,
        "jaggedness_abs": jag_abs,
        "jag_ratio": jag_ratio,
        "over_comb": comb > comb_thr,
        "over_jag": jag_ratio > jag_thr,
        # 超阈值清单以交错残留能量主闸门为准；锯齿比作为辅助判据单独记录
        "over_threshold": comb > comb_thr,
        "over_any_metric": (comb > comb_thr) or (jag_ratio > jag_thr),
        "regions": regions,
    }
