"""按深度档位的最小二乘校色与背向散射基线估计。

观测模型：obs = reflectance * wb * attenuation + backscatter（单通道）。
暗像素分位数给出背向散射基线 b；扣除基线后，对中性色板（已知 45% 反射率）
与低饱和背景（三通道反射率近似相等）联立一元线性方程 obs-b = k * reflectance，
按档位最小二乘求 k，再除以该样方白平衡得到水层增益 1/attenuation。
"""

from __future__ import annotations

import numpy as np

from .config import Config, ProjectPaths
from .utils import dump_json, load_json, load_rgb01, write_csv

PARAM_FIELDS = [
    "quad_id", "depth_m", "depth_bin", "valid", "issues",
    "baseline_r", "baseline_g", "baseline_b",
    "gain_r", "gain_g", "gain_b",
    "gain_r_unclamped", "gain_g_unclamped", "gain_b_unclamped",
    "clamp_flags", "clamp_reasons", "neutral_mean_r", "neutral_mean_g",
    "neutral_mean_b", "equation_count",
]


def _box_slices(box: list[int]) -> tuple[slice, slice]:
    x, y, w, h = box
    return slice(y, y + h), slice(x, x + w)


def _sample_pixels(pixels: np.ndarray, limit: int, rng: np.random.Generator) -> np.ndarray:
    if pixels.shape[0] > limit:
        chosen = rng.choice(pixels.shape[0], size=limit, replace=False)
        pixels = pixels[chosen]
    return pixels


def _estimate_baseline(images: list[np.ndarray], dark_boxes: list[list[int]],
                       quantile: float) -> np.ndarray:
    """在暗参照区（暗卡/稳定阴影）内按暗像素分位数估计背向散射基线。"""
    dark_pool = []
    for image, box in zip(images, dark_boxes):
        sy, sx = _box_slices(box)
        dark_pool.append(image[sy, sx].reshape(-1, 3))
    pool = np.concatenate(dark_pool, axis=0)
    return np.quantile(pool, quantile, axis=0)


def _build_channel_equations(image: np.ndarray, baseline: np.ndarray,
                             neutral_box: list[int], background_box: list[int],
                             target: float, low_sat_ratio: float,
                             pixel_limit: int, rng: np.random.Generator
                             ) -> tuple[list[np.ndarray], list[np.ndarray], np.ndarray]:
    neutral = image[_box_slices(neutral_box)].reshape(-1, 3)
    bg_region = image[_box_slices(background_box)].reshape(-1, 3)
    saturation = (bg_region.max(axis=1) - bg_region.min(axis=1)) / (bg_region.mean(axis=1) + 1e-9)
    low_sat = bg_region[saturation <= low_sat_ratio]
    neutral = _sample_pixels(neutral, min(pixel_limit, 2000), rng)
    low_sat = _sample_pixels(low_sat, pixel_limit, rng)

    equations_x: list[np.ndarray] = []
    equations_y: list[np.ndarray] = []
    for pixels, reflectance in ((neutral, target), (low_sat, None)):
        if pixels.size == 0:
            continue
        if reflectance is None:
            reflectance = float(np.mean(pixels - baseline[None, :]))
            reflectance = max(reflectance, 1e-3)
        equations_x.append(np.full(pixels.shape[0], reflectance))
        equations_y.append(pixels)
    x_values = np.concatenate(equations_x) if equations_x else np.empty(0)
    y_values = np.concatenate(equations_y, axis=0) if equations_y else np.empty((0, 3))
    return x_values, y_values, neutral.mean(axis=0)


def calibrate(cfg: Config, paths: ProjectPaths, validation: dict) -> dict:
    neutral_annotations = load_json(paths.neutral_json)
    background_annotations = load_json(paths.background_json)
    dark_annotations = load_json(paths.dark_json)
    rng = np.random.default_rng(cfg.seed + 101)

    images: dict[str, np.ndarray] = {}
    for record in validation["quadrats"]:
        if record["valid"]:
            images[record["quad_id"]] = load_rgb01(paths.raw_png(record["quad_id"]))

    bin_baselines: dict[int, np.ndarray] = {}
    bin_gains: dict[int, np.ndarray] = {}
    bin_gains_raw: dict[int, np.ndarray] = {}
    bin_equation_counts: dict[int, int] = {}

    for bin_no_text, members in validation["bins"].items():
        bin_no = int(bin_no_text)
        bin_images = [images[qid] for qid in members]
        dark_boxes = [dark_annotations[qid]["box_xywh"] for qid in members]
        baseline = _estimate_baseline(bin_images, dark_boxes, cfg.dark_quantile)
        bin_baselines[bin_no] = baseline

        x_all: list[np.ndarray] = []
        y_all: list[np.ndarray] = []
        for qid in members:
            x_values, y_values, _ = _build_channel_equations(
                images[qid], baseline,
                neutral_annotations[qid]["box_xywh"],
                background_annotations[qid]["box_xywh"],
                cfg.neutral_target, cfg.low_sat_ratio,
                cfg.max_pixels_per_role, rng)
            x_all.append(x_values)
            y_all.append(y_values)
        x_matrix = np.concatenate(x_all)[:, None]
        y_matrix = np.concatenate(y_all, axis=0) - baseline[None, :]
        slope, *_ = np.linalg.lstsq(x_matrix, y_matrix, rcond=None)
        k_values = slope[0]  # k = wb * attenuation 的档位代表值（每通道）
        bin_equation_counts[bin_no] = x_matrix.shape[0]

        raw_gains = np.empty((len(members), 3))
        gains = np.empty((len(members), 3))
        for row, qid in enumerate(members):
            wb = next(item["white_balance"] for item in validation["quadrats"]
                      if item["quad_id"] == qid)
            # k = wb * attenuation，故水层增益 1/attenuation = 1 / (k * wb)
            raw_gains[row] = 1.0 / (k_values * np.asarray(wb))
            gains[row] = np.clip(raw_gains[row], cfg.gain_min, cfg.gain_max)
        bin_gains_raw[bin_no] = raw_gains
        bin_gains[bin_no] = gains

    rows: list[dict] = []
    detailed: dict[str, dict] = {}
    for record in validation["quadrats"]:
        qid = record["quad_id"]
        row = {field: "" for field in PARAM_FIELDS}
        row.update({
            "quad_id": qid,
            "depth_m": record["depth_m"],
            "depth_bin": record["depth_bin"],
            "valid": record["valid"],
            "issues": ";".join(record["issues"]),
        })
        detail = dict(row)
        if not record["valid"]:
            rows.append(row)
            detailed[qid] = detail
            continue

        bin_no = record["depth_bin"]
        member_index = validation["bins"][str(bin_no)].index(qid)
        baseline = bin_baselines[bin_no]
        gain = bin_gains[bin_no][member_index]
        gain_raw = bin_gains_raw[bin_no][member_index]
        neutral_mean = images[qid][_box_slices(
            neutral_annotations[qid]["box_xywh"])].reshape(-1, 3).mean(axis=0)

        flags = []
        reasons = []
        for channel, value, raw_value in zip("rgb", gain, gain_raw):
            if raw_value > cfg.gain_max:
                flags.append(channel)
                reasons.append(f"raw gain {raw_value:.4f} > max {cfg.gain_max}")
            elif raw_value < cfg.gain_min:
                flags.append(channel)
                reasons.append(f"raw gain {raw_value:.4f} < min {cfg.gain_min}")
        row.update({
            "baseline_r": baseline[0], "baseline_g": baseline[1], "baseline_b": baseline[2],
            "gain_r": gain[0], "gain_g": gain[1], "gain_b": gain[2],
            "gain_r_unclamped": gain_raw[0], "gain_g_unclamped": gain_raw[1],
            "gain_b_unclamped": gain_raw[2],
            "clamp_flags": "".join(flags),
            "clamp_reasons": " | ".join(reasons),
            "neutral_mean_r": neutral_mean[0], "neutral_mean_g": neutral_mean[1],
            "neutral_mean_b": neutral_mean[2],
            "equation_count": bin_equation_counts[bin_no],
        })
        detail.update(row)
        detail["baseline"] = baseline.tolist()
        detail["gain"] = gain.tolist()
        detail["gain_unclamped"] = gain_raw.tolist()
        rows.append(row)
        detailed[qid] = detail
        dump_json(paths.params_cache_json(qid), detail)

    write_csv(paths.params_csv, rows, PARAM_FIELDS)
    summary = {
        "bin_baselines": {str(b): v.tolist() for b, v in sorted(bin_baselines.items())},
        "bin_equation_counts": {str(b): n for b, n in sorted(bin_equation_counts.items())},
        "clamped_quadrats": sorted(
            qid for qid, detail in detailed.items() if detail.get("clamp_flags")),
        "parameters": detailed,
    }
    return summary


def load_parameters(paths: ProjectPaths) -> dict:
    payload: dict[str, dict] = {}
    for cache in sorted(paths.cache_dir.glob("Q*_params.json")):
        detail = load_json(cache)
        payload[detail["quad_id"]] = detail
    return payload
