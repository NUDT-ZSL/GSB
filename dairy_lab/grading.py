"""三级质量分级：合格 / 关注 / 不合格。

等级边界同时由自适应形态距离分数与峰形特征限共同确定：
* 不合格：命中自适应异常阈值，或触发任一硬性峰形/基线特征限；
* 关注：进入距离关注带，或触发任一软性特征限；
* 合格：两者均未触发。
"""
from __future__ import annotations

from typing import Any

from . import config as C


def grade_batch(
    feat: dict[str, Any],
    dist: dict[str, Any],
    detection: dict[str, Any],
    attribution: dict[str, Any],
    std_feat: dict[str, Any],
    threshold_params: dict[str, Any],
) -> dict[str, Any]:
    fwhm_ratio = float(feat["fwhm_min"]) / max(float(std_feat["fwhm_min"]), 1e-9)
    peak_shift = abs(float(feat["peak_t_min"]) - float(std_feat["peak_t_min"]))
    base_dev_max = max(abs(float(dist["baseline_deviation_left_ru"])), abs(float(dist["baseline_deviation_right_ru"])))
    rise_ratio = float(feat["rise_slope_abs_ru_per_min"]) / max(float(std_feat["rise_slope_abs_ru_per_min"]), 1e-9)
    fall_ratio = float(feat["fall_slope_abs_ru_per_min"]) / max(float(std_feat["fall_slope_abs_ru_per_min"]), 1e-9)
    score = float(detection["anomaly_score"])
    t_anomaly = float(threshold_params["threshold"])
    t_watch = float(threshold_params["threshold_watch_band"])

    category_set = set(attribution["categories"])

    hard_reasons: list[str] = []
    soft_reasons: list[str] = []

    if detection["is_anomaly"]:
        hard_reasons.append(f"异常分数 {score:.2f} ≥ 自适应阈值 {t_anomaly:.2f}（{threshold_params['threshold_method']}）")
    if C.CATEGORY_SHOULDER in category_set:
        hard_reasons.append("触发峰顶肩峰硬性形态证据")
    if C.CATEGORY_DRIFT in category_set:
        hard_reasons.append(f"基线端偏差最大值 {base_dev_max:.2f} RU ≥ {C.BASELINE_DEV_LIMIT_RU:.2f}")
    if fwhm_ratio >= C.FWHM_RATIO_LIMIT:
        hard_reasons.append(f"FWHM 比值 {fwhm_ratio:.2f} ≥ 展宽硬限 {C.FWHM_RATIO_LIMIT:.2f}")

    if score >= t_watch and not detection["is_anomaly"]:
        soft_reasons.append(f"异常分数 {score:.2f} 进入关注带 {t_watch:.2f}~{t_anomaly:.2f}")
    if fwhm_ratio >= C.FWHM_RATIO_WARN and fwhm_ratio < C.FWHM_RATIO_LIMIT:
        soft_reasons.append(f"FWHM 比值 {fwhm_ratio:.2f} ≥ 关注限 {C.FWHM_RATIO_WARN:.2f}")
    if peak_shift >= C.PEAK_SHIFT_WARN_MIN:
        soft_reasons.append(f"峰位偏移 {peak_shift:.2f} min ≥ 关注限 {C.PEAK_SHIFT_WARN_MIN:.2f}")
    if base_dev_max >= C.BASELINE_DEV_WARN_RU and base_dev_max < C.BASELINE_DEV_LIMIT_RU:
        soft_reasons.append(f"基线端偏差最大值 {base_dev_max:.2f} RU ≥ 关注限 {C.BASELINE_DEV_WARN_RU:.2f}")
    if min(rise_ratio, fall_ratio) <= C.SLOPE_RATIO_WARN:
        soft_reasons.append(f"升降斜率相对标准偏小（上升比 {rise_ratio:.2f}，下降比 {fall_ratio:.2f}，关注限 {C.SLOPE_RATIO_WARN:.2f}）")
    if feat["widest_plateau_width_min"] >= C.SHOULDER_PLATEAU_WIDTH_MIN and C.CATEGORY_SHOULDER not in category_set:
        soft_reasons.append(f"峰顶平坦段宽 {feat['widest_plateau_width_min']:.2f} min 偏宽")

    if hard_reasons:
        grade = C.GRADE_REJECT
    elif soft_reasons:
        grade = C.GRADE_WATCH
    else:
        grade = C.GRADE_PASS

    return {
        "grade": grade,
        "grade_basis": hard_reasons + soft_reasons,
        "boundary_values": {
            "anomaly_score": round(score, 4),
            "threshold_anomaly": t_anomaly,
            "threshold_watch": t_watch,
            "fwhm_ratio": round(fwhm_ratio, 4),
            "fwhm_warn": C.FWHM_RATIO_WARN,
            "fwhm_limit": C.FWHM_RATIO_LIMIT,
            "peak_shift_min": round(peak_shift, 4),
            "peak_shift_warn_min": C.PEAK_SHIFT_WARN_MIN,
            "baseline_dev_max_ru": round(base_dev_max, 4),
            "baseline_dev_warn_ru": C.BASELINE_DEV_WARN_RU,
            "baseline_dev_limit_ru": C.BASELINE_DEV_LIMIT_RU,
            "rise_slope_ratio": round(rise_ratio, 4),
            "fall_slope_ratio": round(fall_ratio, 4),
            "slope_ratio_warn": C.SLOPE_RATIO_WARN,
        },
        "hard_triggers": hard_reasons,
        "soft_triggers": soft_reasons,
    }
