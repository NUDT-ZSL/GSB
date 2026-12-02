"""Rule-based diagnosis mapping metric failures to filter / gain / layer config."""

from __future__ import annotations

from typing import Any


def _level_brief(lv: dict) -> dict[str, Any]:
    return {
        "level": lv["index"],
        "shape": lv["bf_stats"]["level_shape"],
        "noise_suppression_factor": round(lv["bf_stats"]["noise_suppression_factor"], 3),
        "noise_suppression_rate": round(lv["bf_stats"]["noise_suppression_rate"], 3),
        "edge_variance_retention": round(lv["bf_stats"]["edge_variance_retention"], 3),
        "mean_gain": round(lv["gain_record"]["gain_mean"], 3),
        "flat_mean_gain": round(lv.get("flat_mean_gain", float("nan")), 3),
        "edge_mean_gain": round(lv.get("edge_mean_gain", float("nan")), 3),
        "clip_low_fraction": round(lv["gain_record"]["clip_low_fraction"], 4),
        "clip_high_fraction": round(lv["gain_record"]["clip_high_fraction"], 4),
        "bf": lv["bf_params"],
    }


def attribute_findings(cfg, metrics: dict, per_level: list[dict]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    thr = cfg.metrics

    if not metrics["edge_retention_pass"]:
        weak_edge_levels = [
            lv for lv in per_level
            if lv["bf_stats"]["edge_variance_retention"] < 0.80
        ]
        low_edge_gain_levels = [
            lv for lv in per_level
            if lv.get("edge_mean_gain", 1.0) < 1.05
        ]
        if weak_edge_levels:
            findings.append({
                "metric": "edge_gradient_retention",
                "observed": round(metrics["edge_gradient_retention"], 4),
                "threshold": thr.edge_retention_min,
                "status": "fail",
                "suspect_cause": "filter_strength",
                "affected_levels": [_level_brief(lv) for lv in weak_edge_levels],
                "evidence": "这些层级滤波后边缘区局部方差保留比低于 0.80，双边滤波的空间/值域权把跨边缘系数平均掉了。",
                "recommendation": [
                    "对受影响层级降低 sigma_range（建议 ×0.55~0.7），减小跨边缘灰度混合",
                    "同步降低 sigma_spatial（建议 ×0.75）或缩小 radius，保留窄边缘",
                    "保持增益不变，仅重算受影响层级即可（局部重算）",
                ],
                "rerun_scope": "affected_levels_only",
            })
        elif low_edge_gain_levels:
            findings.append({
                "metric": "edge_gradient_retention",
                "observed": round(metrics["edge_gradient_retention"], 4),
                "threshold": thr.edge_retention_min,
                "status": "fail",
                "suspect_cause": "gain_coefficient",
                "affected_levels": [_level_brief(lv) for lv in low_edge_gain_levels],
                "evidence": "滤波边缘方差保留正常，但掩码边缘带平均增益不足 1.05，自适应增益未把结构梯度拉起。",
                "recommendation": [
                    "提高 gain.edge_weight（建议 +0.25~0.4）或 gain.clip_high",
                    "降低 gain.tau 使梯度方差响应更早进入高增益区",
                    "仅需重算增益与重构，金字塔与滤波结果可复用",
                ],
                "rerun_scope": "gain_and_reconstruct",
            })
        else:
            findings.append({
                "metric": "edge_gradient_retention",
                "observed": round(metrics["edge_gradient_retention"], 4),
                "threshold": thr.edge_retention_min,
                "status": "fail",
                "suspect_cause": "layers_config",
                "affected_levels": [_level_brief(lv) for lv in per_level],
                "evidence": "单层滤波与增益诊断均中性，边缘能量在当前层数划分下被粗尺度近似带走。",
                "recommendation": [
                    "将 pyramid.levels 增加 1，新增一个中尺度细节层并施加较轻的双边滤波",
                    "或保持 scale_factor=2，对最细层使用更小 sigma_range",
                    "层数变化会扩展金字塔，需重算新增层与重构，旧层可按参数哈希复用",
                ],
                "rerun_scope": "pyramid_extension",
            })

    if not metrics["flat_amp_pass"]:
        weak_suppression = [
            lv for lv in per_level
            if lv["bf_stats"]["noise_suppression_factor"] < 1.6
        ]
        strong_suppression_low_gain = [
            lv for lv in per_level
            if lv["bf_stats"]["noise_suppression_factor"] >= 3.0
            and lv.get("flat_mean_gain", 1.0) > 0.75
        ]
        clipped_floor = [
            lv for lv in per_level
            if lv["gain_record"]["clip_low_fraction"] > 0.05
        ]
        if weak_suppression:
            findings.append({
                "metric": "flat_noise_amplification",
                "observed": round(metrics["flat_noise_amplification"], 4),
                "threshold": thr.flat_amp_max,
                "status": "fail",
                "suspect_cause": "filter_strength",
                "affected_levels": [_level_brief(lv) for lv in weak_suppression],
                "evidence": "平坦区滤波前后局部方差抑制比低于 1.6，双边滤波对该层传感器噪声平均不足；"
                            f"输入图平坦区放大比为 {metrics['flat_noise_amplification_input']:.2f}。",
                "recommendation": [
                    "对抑制不足的层级（优先 k=0 最细层）提高 sigma_range（建议 ×1.5~1.8）",
                    "适当提高 sigma_spatial（建议 +0.3~0.5）或 radius 以扩大邻域平均",
                    "调整后仅重算这些层级的双边滤波、增益与重构，其余层按层参数哈希复用",
                ],
                "rerun_scope": "affected_levels_only",
            })
        elif strong_suppression_low_gain or clipped_floor:
            findings.append({
                "metric": "flat_noise_amplification",
                "observed": round(metrics["flat_noise_amplification"], 4),
                "threshold": thr.flat_amp_max,
                "status": "fail",
                "suspect_cause": "gain_coefficient",
                "affected_levels": [_level_brief(lv) for lv in
                                    (strong_suppression_low_gain or clipped_floor)],
                "evidence": "滤波已显著压低平坦区方差（抑制比>=3），但平坦带平均增益仍偏高或大量像素卡在增益下限，"
                            "残余噪声被增益放回。",
                "recommendation": [
                    "降低 gain.flat_weight（建议 ×0.55~0.7）与 gain.clip_low（建议 ×0.7）",
                    "减小 gain.tau（建议 0.6~0.8），让低梯度方差区域获得更低压增益",
                    "增益调整只需重算增益与重构，滤波层结果可复用",
                ],
                "rerun_scope": "gain_and_reconstruct",
            })
        else:
            findings.append({
                "metric": "flat_noise_amplification",
                "observed": round(metrics["flat_noise_amplification"], 4),
                "threshold": thr.flat_amp_max,
                "status": "fail",
                "suspect_cause": "layers_config",
                "affected_levels": [_level_brief(lv) for lv in per_level],
                "evidence": "各层滤波抑制与增益压低均已较强，残余放大来自未被分解处理的粗尺度近似/条带噪声。",
                "recommendation": [
                    "将 pyramid.levels 增加 1，把当前最高近似再分解出一个细节层并做双边+低压增益",
                    "新增层沿用 scale_factor=2，旧近似层与细节层因算子参数未变可按哈希复用",
                    "重跑后用局部重算结果与全量结果逐像素比对确认等价",
                ],
                "rerun_scope": "pyramid_extension",
            })

    if metrics["overall_pass"]:
        findings.append({
            "metric": "overall",
            "status": "pass",
            "suspect_cause": None,
            "affected_levels": [],
            "evidence": "边缘梯度保持率与平坦区噪声放大比均满足阈值。",
            "recommendation": ["当前参数可用于演示图输出；如需更强观感可小幅提高 edge_weight 并复查边缘保持率。"],
            "rerun_scope": "none",
        })
    return findings
