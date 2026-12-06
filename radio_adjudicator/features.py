"""片段特征提取与已知源参考形态逐项比较。

特征包括: 持续时长、中心频率/带宽、上升沿/衰减沿斜率与归一化陡度、
峰均比、起伏峰/周期数、天线指向与已知天体源的角距离和一致性。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .loading import BatchData


def angular_separation_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    ra1r, dec1r, ra2r, dec2r = map(np.radians, (ra1, dec1, ra2, dec2))
    cos_sep = np.sin(dec1r) * np.sin(dec2r) + np.cos(dec1r) * np.cos(dec2r) * np.cos(ra1r - ra2r)
    return float(np.degrees(np.arccos(np.clip(cos_sep, -1.0, 1.0))))


def moving_average_edge(values: np.ndarray, window: int) -> np.ndarray:
    """居中滑动平均，首尾按实际样本截断（不补零）。"""
    radius = max(0, int(window) // 2)
    out = np.empty_like(values, dtype=float)
    n = values.size
    for i in range(n):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        out[i] = np.mean(values[lo:hi])
    return out


def count_prominent_peaks(env: np.ndarray, prominence_frac: float, min_distance: int) -> tuple[int, list[int]]:
    """ plateau 感知的显著峰计数：先按局部极大+突出度筛选，再按最小间距非极大抑制。"""
    n = int(env.size)
    if n == 0:
        return 0, []
    if n < 3:
        return 1, [int(np.argmax(env))]
    max_value = float(env.max())
    candidates: list[tuple[float, int]] = []
    for i in range(1, n - 1):
        is_local_max = env[i] >= env[i - 1] and env[i] >= env[i + 1]
        has_strict_side = env[i] > env[i - 1] or env[i] > env[i + 1]
        if not (is_local_max and has_strict_side):
            continue
        prominence = _peak_prominence(env, i)
        if prominence >= prominence_frac * max_value:
            candidates.append((prominence, i))
    if not candidates:
        return 1, [int(np.argmax(env))]
    candidates.sort(key=lambda item: (-item[0], item[1]))
    kept: list[int] = []
    for _prominence, idx in candidates:
        if all(abs(idx - kept_idx) >= min_distance for kept_idx in kept):
            kept.append(idx)
    kept.sort()
    return len(kept), kept


def _peak_prominence(env: np.ndarray, peak_idx: int) -> float:
    """近似突出度：峰值减去左右两侧至更高峰/边界之间最低谷的较高者。"""
    n = env.size
    left_min = float(env[peak_idx])
    i = peak_idx - 1
    while i >= 0 and env[i] <= env[peak_idx]:
        left_min = min(left_min, float(env[i]))
        i -= 1
    right_min = float(env[peak_idx])
    i = peak_idx + 1
    while i < n and env[i] <= env[peak_idx]:
        right_min = min(right_min, float(env[i]))
        i += 1
    return float(env[peak_idx]) - max(left_min, right_min)


def range_similarity(value: float, match_spec: dict[str, Any]) -> tuple[float, float, float]:
    """梯形软区间相似度，返回 (similarity, lo, hi)。"""
    lo, hi = (float(x) for x in match_spec["range"])
    soft = float(match_spec.get("soft", 0.25))
    margin = soft * max(abs(hi - lo), 1e-9)
    if lo <= value <= hi:
        sim = 1.0
    elif value < lo:
        sim = max(0.0, 1.0 - (lo - value) / max(margin, 1e-9))
    else:
        sim = max(0.0, 1.0 - (value - hi) / max(margin, 1e-9))
    return float(sim), lo, hi


def _circular_mean_deg(values: np.ndarray) -> float:
    radians = np.radians(values)
    mean_sin = float(np.mean(np.sin(radians)))
    mean_cos = float(np.mean(np.cos(radians)))
    return float(np.degrees(np.arctan2(mean_sin, mean_cos)) % 360.0)


def extract_segment_features(
    seg: dict[str, Any],
    batch: BatchData,
    deviation: np.ndarray,
    refs_doc: dict[str, Any],
    feat_cfg: dict[str, Any],
) -> dict[str, Any]:
    t0, t1, f0, f1 = seg["t0"], seg["t1"], seg["f0"], seg["f1"]
    dt = batch.dt_s
    df = batch.df_mhz

    block = deviation[t0 : t1 + 1, f0 : f1 + 1]
    env_raw = block.mean(axis=1)
    smooth_window = int(feat_cfg.get("smooth_window_frames", 3))
    env = moving_average_edge(env_raw, smooth_window) if smooth_window > 1 else env_raw.copy()

    n_frames_seg = t1 - t0 + 1
    time_seg = batch.time_s[t0 : t1 + 1]
    peak_value = float(env.max())
    near_peak = np.flatnonzero(env >= 0.95 * peak_value)
    peak_excess = peak_value
    mean_excess = float(np.mean(env_raw))
    peak_norm = max(peak_excess, 1e-9)

    near_top = np.flatnonzero(env >= 0.90 * peak_value)
    rise_top_idx = int(near_top[0]) if near_top.size else int(np.argmax(env))
    decay_top_idx = int(near_top[-1]) if near_top.size else int(np.argmax(env))

    frame_diffs = np.diff(env)
    rise_step = float(np.max(frame_diffs)) if frame_diffs.size else 0.0
    decay_step = float(max(0.0, -float(np.min(frame_diffs)))) if frame_diffs.size else 0.0
    rise_slope = rise_step / max(dt, 1e-9)
    decay_slope_mag = decay_step / max(dt, 1e-9)
    rise_sharpness = rise_step / peak_norm
    decay_sharpness = decay_step / peak_norm

    rise_frac = float(rise_top_idx / max(1, n_frames_seg - 1))
    decay_frac = float((n_frames_seg - 1 - decay_top_idx) / max(1, n_frames_seg - 1))
    peak_mean_ratio = float(peak_excess / max(mean_excess, 1e-6))

    n_peaks, peak_frames = count_prominent_peaks(
        env,
        prominence_frac=float(feat_cfg.get("peak_prominence_frac", 0.25)),
        min_distance=int(feat_cfg.get("min_peak_distance_frames", 3)),
    )
    duration_s = float(n_frames_seg * dt)
    fluctuation_rate_hz = float(n_peaks / duration_s) if duration_s > 0 else 0.0

    freq_slice = batch.freq_mhz[f0 : f1 + 1]
    channel_energy = np.clip(deviation[t0 : t1 + 1, f0 : f1 + 1].sum(axis=0), 0.0, None)
    energy_sum = float(channel_energy.sum())
    if energy_sum > 1e-9:
        center_freq_weighted = float(np.sum(freq_slice * channel_energy) / energy_sum)
    else:
        center_freq_weighted = float(0.5 * (batch.freq_mhz[f0] + batch.freq_mhz[f1]))
    center_freq_mid = float(0.5 * (batch.freq_mhz[f0] + batch.freq_mhz[f1]))
    bandwidth_mhz = float((batch.freq_mhz[f1] - batch.freq_mhz[f0]) + df)

    # 天线指向一致性
    pointing_tol = float(feat_cfg.get("pointing_tolerance_deg", 2.5))
    pointing_info: dict[str, Any] = {"available": False}
    if batch.pointing_ra_deg is not None and batch.pointing_dec_deg is not None:
        ra_seg = batch.pointing_ra_deg[t0 : t1 + 1]
        dec_seg = batch.pointing_dec_deg[t0 : t1 + 1]
        mean_ra = _circular_mean_deg(ra_seg)
        mean_dec = float(np.mean(dec_seg))
        pointing_std = float(np.sqrt(np.mean((ra_seg - mean_ra) ** 2 + (dec_seg - mean_dec) ** 2)))
        sep_to_sources: dict[str, float] = {}
        score_to_sources: dict[str, float] = {}
        for source in refs_doc.get("sources", []):
            sep = angular_separation_deg(mean_ra, mean_dec, float(source["ra_deg"]), float(source["dec_deg"]))
            sep_to_sources[source["source_id"]] = round(sep, 3)
            score_to_sources[source["source_id"]] = round(max(0.0, 1.0 - sep / pointing_tol), 4)
        best_source = min(sep_to_sources, key=sep_to_sources.get)
        pointing_info = {
            "available": True,
            "mean_ra_deg": round(mean_ra, 4),
            "mean_dec_deg": round(mean_dec, 4),
            "pointing_std_deg": round(pointing_std, 4),
            "separation_to_sources_deg": sep_to_sources,
            "score_to_sources": score_to_sources,
            "best_source_id": best_source,
            "best_separation_deg": sep_to_sources[best_source],
            "best_pointing_score": score_to_sources[best_source],
            "pointing_tolerance_deg": pointing_tol,
            "pointing_pass": bool(sep_to_sources[best_source] <= pointing_tol),
        }
        if batch.schedule:
            mid = (t0 + t1) // 2
            for block in batch.schedule:
                if int(block["start_frame"]) <= mid <= int(block["end_frame"]):
                    pointing_info["schedule_block_id"] = block["block_id"]
                    pointing_info["schedule_target_source_id"] = block["target_source_id"]
                    break

    values = {
        "duration_s": round(duration_s, 3),
        "n_frames": n_frames_seg,
        "center_freq_mhz_weighted": round(center_freq_weighted, 3),
        "center_freq_mhz_mid": round(center_freq_mid, 3),
        "center_freq_mhz": round(center_freq_weighted, 3),
        "bandwidth_mhz": round(bandwidth_mhz, 3),
        "bandwidth_channels": int(f1 - f0 + 1),
        "freq_channel_center_mid": round(0.5 * (f0 + f1), 2),
        "peak_excess": round(peak_excess, 4),
        "mean_excess": round(mean_excess, 4),
        "rise_slope_per_s": round(rise_slope, 4),
        "decay_slope_per_s": round(decay_slope_mag, 4),
        "rise_frac": round(rise_frac, 3),
        "decay_frac": round(decay_frac, 3),
        "rise_sharpness": round(rise_sharpness, 3),
        "decay_sharpness": round(decay_sharpness, 3),
        "peak_mean_ratio": round(peak_mean_ratio, 3),
        "fluctuation_peaks": n_peaks,
        "fluctuation_periods": n_peaks,
        "fluctuation_rate_hz": round(fluctuation_rate_hz, 4),
        "peak_frames": [t0 + p for p in peak_frames],
    }

    similarities = _compare_references(values, pointing_info, refs_doc, pointing_tol)

    description = (
        f"时长 {values['duration_s']:.1f}s（{n_frames_seg} 帧）；"
        f"占用 {values['bandwidth_channels']} 通道 / 带宽 {values['bandwidth_mhz']:.1f} MHz，"
        f"强度加权中心 {values['center_freq_mhz']:.1f} MHz；"
        f"峰均比 {values['peak_mean_ratio']:.2f}；"
        f"上升沿斜率 {values['rise_slope_per_s']:.2f} 强度单位/s（峰位占比 {values['rise_frac']:.2f}，"
        f"归一化陡度 {values['rise_sharpness']:.2f}），"
        f"衰减沿斜率 {values['decay_slope_per_s']:.2f}（峰位占比 {values['decay_frac']:.2f}，"
        f"陡度 {values['decay_sharpness']:.2f}）；"
        f"显著起伏峰 {n_peaks} 个（{values['fluctuation_rate_hz']:.3f} Hz）。"
    )
    if pointing_info.get("available"):
        seps = "，".join(
            f"{sid} 角距 {sep:.2f}°" for sid, sep in pointing_info["separation_to_sources_deg"].items()
        )
        description += f"指向：{seps}；门限 {pointing_tol:.1f}°，" + (
            "一致性通过。" if pointing_info["pointing_pass"] else "一致性不满足。"
        )

    return {
        "values": values,
        "feature_description": description,
        "envelope_smoothed": [round(float(x), 4) for x in env],
        "pointing": pointing_info,
        "similarities": similarities["records"],
        "best_astro_ref_id": similarities["best_astro"],
        "best_rfi_ref_id": similarities["best_rfi"],
    }


_MATCH_KEY_TO_FEATURE = {
    "duration_s": "duration_s",
    "bandwidth_mhz": "bandwidth_mhz",
    "peak_mean_ratio": "peak_mean_ratio",
    "fluctuation_periods": "fluctuation_periods",
    "rise_frac": "rise_frac",
    "decay_frac": "decay_frac",
    "rise_sharpness": "rise_sharpness",
    "decay_sharpness": "decay_sharpness",
}

_ENVELOPE_KEYS = ("rise_frac", "decay_frac", "rise_sharpness", "decay_sharpness")


def _compare_references(
    values: dict[str, Any], pointing: dict[str, Any], refs_doc: dict[str, Any], pointing_tol: float
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    best_astro = None
    best_rfi = None

    for ref in refs_doc.get("references", []):
        component_details: dict[str, Any] = {}
        match_spec = ref.get("match", {})

        for match_key, feature_key in _MATCH_KEY_TO_FEATURE.items():
            if match_key not in match_spec:
                continue
            observed = float(values[feature_key])
            sim, lo, hi = range_similarity(observed, match_spec[match_key])
            component_details[match_key] = {
                "feature": feature_key,
                "observed": observed,
                "ref_range": [lo, hi],
                "soft": float(match_spec[match_key].get("soft", 0.25)),
                "similarity": round(sim, 4),
            }

        envelope_sims = [component_details[k]["similarity"] for k in _ENVELOPE_KEYS if k in component_details]
        components = {
            "duration": component_details.get("duration_s", {}).get("similarity", 0.0),
            "bandwidth": component_details.get("bandwidth_mhz", {}).get("similarity", 0.0),
            "envelope": round(float(np.mean(envelope_sims)), 4) if envelope_sims else 0.0,
            "peak_mean": component_details.get("peak_mean_ratio", {}).get("similarity", 0.0),
            "periodicity": component_details.get("fluctuation_periods", {}).get("similarity", 0.0),
            "pointing": 0.0,
        }
        if ref.get("pointing_required") and pointing.get("available"):
            source_id = ref.get("catalog_source_id")
            components["pointing"] = float(pointing["score_to_sources"].get(source_id, 0.0))
        elif not ref.get("pointing_required"):
            components["pointing"] = 1.0

        weights = ref.get("component_weights", {})
        total = 0.0
        weight_sum = 0.0
        shape_total = 0.0
        shape_weight_sum = 0.0
        for comp, weight in weights.items():
            weight = float(weight)
            score = float(components.get(comp, 0.0))
            total += weight * score
            weight_sum += weight
            if comp != "pointing":
                shape_total += weight * score
                shape_weight_sum += weight
        total = total / max(weight_sum, 1e-9)
        shape_total = shape_total / max(shape_weight_sum, 1e-9)

        record = {
            "ref_id": ref["ref_id"],
            "origin": ref["origin"],
            "name": ref.get("name", ref["ref_id"]),
            "catalog_source_id": ref.get("catalog_source_id"),
            "pointing_required": bool(ref.get("pointing_required", False)),
            "total_similarity": round(float(total), 4),
            "shape_similarity": round(float(shape_total), 4),
            "components": {k: round(float(v), 4) for k, v in components.items()},
            "component_details": component_details,
        }
        records.append(record)
        if ref["origin"] == "astro" and (best_astro is None or record["total_similarity"] > best_astro["total_similarity"]):
            best_astro = record
        if ref["origin"] == "rfi" and (best_rfi is None or record["total_similarity"] > best_rfi["total_similarity"]):
            best_rfi = record

    return {
        "records": records,
        "best_astro": best_astro["ref_id"] if best_astro else None,
        "best_rfi": best_rfi["ref_id"] if best_rfi else None,
    }
