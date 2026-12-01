"""异常形态归因：把检测到的偏离映射到三类已知形态异常并给出量化证据。

每条归因结论都携带结构化 ``evidence`` 与可读 ``evidence_text``，
证据中的时间/幅值/比值均可在批次档案的特征与距离字段中复核。
"""
from __future__ import annotations

from typing import Any

from . import config as C


def _shoulder_finding(feat: dict[str, Any]) -> dict[str, Any] | None:
    secondary = [c for c in feat["candidate_peaks"] if c.get("kind") == "secondary_peak"]
    strong_secondary = [
        c
        for c in secondary
        if float(c.get("prominence_ru", 0.0)) >= C.SHOULDER_PROMINENCE_RU
        and 4.0 <= float(c.get("time_min", 0.0)) <= 26.0
    ]
    plateau_width = float(feat["widest_plateau_width_min"])
    marker = feat.get("shoulder_marker")
    asym = float(feat["fwhm_asym_ratio"])

    position = None
    position_source = None
    if strong_secondary:
        best = max(strong_secondary, key=lambda c: float(c["prominence_ru"]))
        position = float(best["time_min"])
        position_source = f"次级候选峰 C 记录（突出度 {best['prominence_ru']} RU）"
    elif marker is not None:
        position = float(marker["time_min"])
        position_source = f"{marker['flank']} 翼斜率变缓点（变缓比 {marker['flatten_ratio']}）"
    else:
        plateaus = [c for c in feat["candidate_peaks"] if c.get("kind") == "summit_plateau"]
        if plateaus:
            widest = max(plateaus, key=lambda c: float(c["width_min"]))
            position = float(widest["time_right_min"])
            position_source = "峰顶平坦段右缘"

    signals = {
        "strong_secondary_peak": bool(strong_secondary),
        "max_secondary_prominence_ru": float(feat["max_secondary_prominence_ru"]),
        "extended_plateau": plateau_width >= C.SHOULDER_PLATEAU_WIDTH_MIN,
        "plateau_width_min": plateau_width,
        "slope_flattening_marker": marker,
        "fwhm_asym_ratio": asym,
        "shoulder_index": float(feat["shoulder_index"]),
    }

    merged_flat_top_shoulder = (
        float(feat["shoulder_index"]) >= 0.70
        and plateau_width >= 1.15
        and (asym >= C.SHOULDER_ASYM_HI or asym <= C.SHOULDER_ASYM_LO)
    )
    fired = bool(strong_secondary) or merged_flat_top_shoulder
    if not fired:
        return None

    parts = [f"在 {position:.2f} min 附近识别到不对称肩峰结构（{position_source}）"]
    if strong_secondary:
        best = max(strong_secondary, key=lambda c: float(c["prominence_ru"]))
        parts.append(f"次级候选峰位于 {best['time_min']:.2f} min、突出度 {best['prominence_ru']:.2f} RU（阈值 {C.SHOULDER_PROMINENCE_RU:.2f}）")
    if plateau_width >= C.SHOULDER_PLATEAU_WIDTH_MIN:
        parts.append(f"峰顶近顶平坦段宽 {plateau_width:.2f} min（参考阈值 {C.SHOULDER_PLATEAU_WIDTH_MIN:.2f} min）")
    if marker is not None:
        parts.append(
            f"{marker['flank']} 翼在 {marker['time_min']:.2f} min 处斜率仅 {marker['slope_ru_per_min']:.2f} RU/min，"
            f"为该翼最陡斜率的 {marker['flatten_ratio']:.2f}"
        )
    parts.append(f"半高左右宽比 {asym:.2f}（对称参考 1.00，肩峰区间外 {C.SHOULDER_ASYM_LO}~{C.SHOULDER_ASYM_HI}）")

    return {
        "category": C.CATEGORY_SHOULDER,
        "category_label": C.CATEGORY_LABELS[C.CATEGORY_SHOULDER],
        "confidence": "high" if (strong_secondary or plateau_width >= 1.2 or float(feat["shoulder_index"]) >= 0.7) else "medium",
        "evidence": {
            "shoulder_position_min": round(position, 3) if position is not None else None,
            "position_source": position_source,
            **signals,
        },
        "evidence_text": "；".join(parts) + "。",
    }


def _drift_finding(feat: dict[str, Any], dist: dict[str, Any]) -> dict[str, Any] | None:
    dev_left = float(dist["baseline_deviation_left_ru"])
    dev_right = float(dist["baseline_deviation_right_ru"])
    slope_dev = float(dist["edge_slope_deviation_ru_per_min"] or 0.0)
    dev_max = max(abs(dev_left), abs(dev_right))

    fired = dev_max >= C.BASELINE_DEV_LIMIT_RU or abs(slope_dev) >= C.EDGE_SLOPE_DEV_LIMIT
    if not fired:
        return None

    direction = "整体抬升" if (dev_left + dev_right) >= 0 else "整体下沉"
    if abs(dev_right - dev_left) >= 0.25:
        direction = "沿时间轴倾斜漂移"
    text = (
        f"外缘基线两端相对标准样偏差：左端 {dev_left:+.2f} RU、右端 {dev_right:+.2f} RU"
        f"（端偏差限值 ±{C.BASELINE_DEV_LIMIT_RU:.2f} RU），表现为{direction}；"
        f"边缘基线拟合斜率偏差 {slope_dev:+.4f} RU/min（限值 ±{C.EDGE_SLOPE_DEV_LIMIT:.3f}）。"
    )
    return {
        "category": C.CATEGORY_DRIFT,
        "category_label": C.CATEGORY_LABELS[C.CATEGORY_DRIFT],
        "confidence": "high" if dev_max >= 0.6 or abs(slope_dev) >= 0.035 else "medium",
        "evidence": {
            "baseline_dev_left_ru": dev_left,
            "baseline_dev_right_ru": dev_right,
            "baseline_dev_max_ru": round(dev_max, 4),
            "edge_slope_deviation_ru_per_min": round(slope_dev, 5),
            "limit_ru": C.BASELINE_DEV_LIMIT_RU,
            "slope_limit_ru_per_min": C.EDGE_SLOPE_DEV_LIMIT,
        },
        "evidence_text": text,
    }


def _widen_finding(feat: dict[str, Any], std_feat: dict[str, Any]) -> dict[str, Any] | None:
    fwhm_b = float(feat["fwhm_min"])
    fwhm_s = float(std_feat["fwhm_min"])
    ratio = fwhm_b / fwhm_s if fwhm_s > 1e-9 else 1.0
    rise_ratio = float(feat["rise_slope_abs_ru_per_min"]) / max(float(std_feat["rise_slope_abs_ru_per_min"]), 1e-9)
    fall_ratio = float(feat["fall_slope_abs_ru_per_min"]) / max(float(std_feat["fall_slope_abs_ru_per_min"]), 1e-9)

    # 展宽归因以半高全宽超限为主判据；斜率变缓仅作佐证，避免把肩峰
    # 造成的局部翼部变缓误判为整体峰宽展宽。
    fired = ratio >= C.FWHM_RATIO_LIMIT
    if not fired:
        return None

    text = (
        f"半高全宽 FWHM={fwhm_b:.2f} min，标准样为 {fwhm_s:.2f} min，比值 {ratio:.2f}"
        f"（展宽判定限 ≥ {C.FWHM_RATIO_LIMIT:.2f}，关注限 ≥ {C.FWHM_RATIO_WARN:.2f}）；"
        f"上升/下降段斜率相对标准比值分别为 {rise_ratio:.2f}、{fall_ratio:.2f}，峰形明显变缓展宽。"
    )
    return {
        "category": C.CATEGORY_WIDEN,
        "category_label": C.CATEGORY_LABELS[C.CATEGORY_WIDEN],
        "confidence": "high" if ratio >= 1.35 else "medium",
        "evidence": {
            "fwhm_batch_min": fwhm_b,
            "fwhm_standard_min": fwhm_s,
            "fwhm_ratio": round(ratio, 4),
            "fwhm_warn_ratio": C.FWHM_RATIO_WARN,
            "fwhm_limit_ratio": C.FWHM_RATIO_LIMIT,
            "rise_slope_ratio": round(rise_ratio, 4),
            "fall_slope_ratio": round(fall_ratio, 4),
        },
        "evidence_text": text,
    }


def attribute_batch(
    feat: dict[str, Any],
    dist: dict[str, Any],
    std_feat: dict[str, Any],
    detection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """返回批次归因结论与逐条形态证据。"""
    findings = []
    shoulder = _shoulder_finding(feat)
    drift = _drift_finding(feat, dist)
    widen = _widen_finding(feat, std_feat)
    # 肩峰本身会把右侧半高穿越点外推、抬升 FWHM；若肩峰已成立且 FWHM
    # 未达到“整体展宽”的更高限，则不再重复归因峰宽展宽。
    if shoulder is not None and widen is not None:
        if float(widen["evidence"]["fwhm_ratio"]) < C.WIDEN_COOCCUR_SHOULDER_RATIO:
            widen = None
    for finding in (shoulder, drift, widen):
        if finding is not None:
            findings.append(finding)

    categories = [f["category"] for f in findings]
    if findings:
        conclusion = "；".join(f"{f['category_label']}：{f['evidence_text']}" for f in findings)
    elif detection is not None and detection.get("is_anomaly"):
        conclusion = (
            f"形态距离分数 {detection['anomaly_score']} 超过自适应阈值 "
            f"{detection.get('threshold')}，但未匹配到肩峰/基线/展宽的典型规则，需人工复核整条曲线。"
        )
    else:
        conclusion = "未发现达到归因阈值的形态异常，曲线形态与标准样一致。"

    evidence_index = []
    for seq, finding in enumerate(findings, start=1):
        evidence_index.append(
            {
                "evidence_id": f"E{seq:02d}",
                "category": finding["category"],
                "category_label": finding["category_label"],
                "confidence": finding["confidence"],
                "structured_evidence": finding["evidence"],
                "evidence_text": finding["evidence_text"],
                "locator": _locator_for(finding),
            }
        )

    return {
        "categories": categories,
        "category_labels": [C.CATEGORY_LABELS[c] for c in categories],
        "findings": findings,
        "evidence_index": evidence_index,
        "conclusion": conclusion,
    }


def _locator_for(finding: dict[str, Any]) -> dict[str, Any]:
    ev = finding["evidence"]
    if finding["category"] == C.CATEGORY_SHOULDER:
        return {"time_min": ev.get("shoulder_position_min"), "feature": "candidate_peaks / shoulder_marker"}
    if finding["category"] == C.CATEGORY_DRIFT:
        return {"time_min": None, "feature": "baseline_deviation_left/right_ru", "windows_min": [[0, 3], [27, 30]]}
    if finding["category"] == C.CATEGORY_WIDEN:
        return {"time_min": None, "feature": "fwhm_min", "crossings_min": [None, None]}
    return {"time_min": None, "feature": None}
