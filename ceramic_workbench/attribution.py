"""偏差归因规则。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class AttributionConfig:
    delta_e_limit: float = 3.2
    reflection_coverage_high: float = 0.105
    residual_high: float = 0.012
    thickness_gradient_min: float = 3.0
    thickness_correlation_min: float = 0.52
    reshoot_coverage: float = 0.105
    confidence_min: float = 0.52


@dataclass
class Attribution:
    cause: str
    cause_code: str
    evidence: list[str]
    needs_rework: bool
    needs_reshoot: bool
    over_limit: bool


def attribute(
    region_id: int,
    delta_e: float,
    delta_lab: np.ndarray,
    coverage: float,
    residual_score: float,
    thickness_proxy: float,
    l_gradient: float,
    l_gradient_correlation: float,
    hue_angle_deg: float,
    confidence: float,
    config: AttributionConfig,
) -> Attribution:
    delta_lab = np.asarray(delta_lab, dtype=np.float64)
    over_limit = bool(delta_e > config.delta_e_limit)
    thickness_like = (
        abs(l_gradient) >= config.thickness_gradient_min
        and l_gradient_correlation >= config.thickness_correlation_min
        and delta_lab[2] >= 0.0
        and delta_lab[0] >= 0.0
    )
    reflection_like = coverage >= config.reflection_coverage_high
    residual_reflection = residual_score >= config.residual_high

    evidence = [
        f"ΔE00={delta_e:.2f}，阈值={config.delta_e_limit:.2f}",
        f"反光覆盖率={coverage:.1%}，残余反光={residual_score:.1%}",
        f"厚度代理={thickness_proxy:.3f}，ΔL*/Δ厚度={l_gradient:.2f}，相关={l_gradient_correlation:.2f}",
        f"ΔL*a*b*=({delta_lab[0]:+.2f}, {delta_lab[1]:+.2f}, {delta_lab[2]:+.2f})，色相方向={hue_angle_deg:.1f}°",
        f"统计置信度={confidence:.2f}",
    ]

    if over_limit:
        if residual_reflection or (reflection_like and not thickness_like):
            cause, code = "反光伪色", "reflection_artifact"
            evidence.insert(0, "残余反光覆盖或跨光源亮度不一致占主导，优先判为反光伪色。")
            needs_rework = False
            needs_reshoot = True
        elif thickness_like:
            cause, code = "厚度不均", "thickness_nonuniformity"
            evidence.insert(0, "分区内 L* 随厚度代理显著单向变化，色相偏移方向与厚度效应一致。")
            needs_rework = True
            needs_reshoot = coverage >= config.reshoot_coverage
        else:
            cause, code = "配方色偏", "recipe_color_shift"
            evidence.insert(0, "颜色偏移在分区内基本均匀，且未由残余反光或厚度梯度解释。")
            needs_rework = True
            needs_reshoot = coverage >= config.reshoot_coverage
    else:
        if coverage >= config.reflection_coverage_high:
            cause, code = "反光伪色（已抑制）", "reflection_suppressed"
            evidence.insert(0, "反光覆盖率较高，但解析漫反射重建后 ΔE 未超限，不判配方偏差。")
            needs_rework = False
            needs_reshoot = True
        elif thickness_like:
            cause, code = "厚度波动（未超限）", "thickness_minor"
            evidence.insert(0, "存在厚度梯度特征，但综合色差仍在阈值内。")
            needs_rework = False
            needs_reshoot = coverage >= config.reshoot_coverage
        else:
            cause, code = "正常", "normal"
            evidence.insert(0, "ΔE 与反光、厚度特征均在容差范围内。")
            needs_rework = False
            needs_reshoot = False

    if confidence < config.confidence_min:
        needs_reshoot = True
        evidence.append("分区面积或反光覆盖率导致统计置信度偏低，建议补拍复核。")

    return Attribution(
        cause=cause,
        cause_code=code,
        evidence=evidence,
        needs_rework=needs_rework,
        needs_reshoot=needs_reshoot,
        over_limit=over_limit,
    )

