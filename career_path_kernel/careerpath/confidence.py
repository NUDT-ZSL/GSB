"""单条推荐技能的置信度评估。

置信度 = 三个因子的加权和（权重在 config.confidence_weights，和为 1）：

    prereq_completeness 前置满足完整度 = 已满足直接前置数 / 直接前置总数
                         （已掌握，或出现在路径更早位置；无前置时记 1.0）
    history_support      历史案例支持分   = min(1, 采纳案例数 / history_saturation_k)
    demand_percentile    需求强度分位     = 该技能权重在目标职位需求向量中的分位
                         （非目标职位直接需求的前置技能记 0，并在 detail 中说明）

输出不仅给汇总分，还逐因子给出 value/weight/weighted_score/shortfall，
并在低于阈值时给出可逐条核对的降分因子与数值。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .history import SkillHistoryEvidence


@dataclass
class ConfidenceFactor:
    name: str
    label: str
    value: float
    weight: float
    weighted_score: float
    shortfall: float
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "value": round(self.value, 6),
            "weight": self.weight,
            "weighted_score": round(self.weighted_score, 6),
            "shortfall": round(self.shortfall, 6),
            "detail": self.detail,
        }


@dataclass
class ConfidenceResult:
    skill_id: str
    score: float
    threshold: float
    needs_review: bool
    factors: list[ConfidenceFactor]
    deduction_factors: list[str]
    review_reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "confidence_score": round(self.score, 6),
            "confidence_threshold": self.threshold,
            "needs_manual_review": self.needs_review,
            "review_flag_label": "需人工复核" if self.needs_review else "置信度达标",
            "factors": [f.to_dict() for f in self.factors],
            "deduction_factors": list(self.deduction_factors),
            "review_reasons": list(self.review_reasons),
        }


def evaluate_confidence(
    *,
    skill_id: str,
    config: Config,
    threshold: float,
    prereq_total: int,
    prereq_satisfied: int,
    prereq_mastered: int,
    prereq_planned: int,
    history_evidence: SkillHistoryEvidence,
    demand_weight: float,
    demand_percentile: float,
    directly_required: bool,
    raw_count: int,
) -> ConfidenceResult:
    cw = config.confidence_weights
    w_pre = float(cw["prereq"])
    w_hist = float(cw["history"])
    w_dem = float(cw["demand"])

    pre_value = (prereq_satisfied / prereq_total) if prereq_total > 0 else 1.0
    hist_value = history_evidence.history_score
    dem_value = demand_percentile if directly_required else 0.0

    factors = [
        ConfidenceFactor(
            name="prereq_completeness",
            label="前置满足完整度",
            value=pre_value,
            weight=w_pre,
            weighted_score=w_pre * pre_value,
            shortfall=w_pre * (1.0 - pre_value),
            detail={
                "prereq_total": prereq_total,
                "prereq_satisfied": prereq_satisfied,
                "prereq_mastered": prereq_mastered,
                "prereq_planned_earlier": prereq_planned,
                "rule": "直接前置全部已掌握或位于路径更早位置即满足；无前置记 1.0",
            },
        ),
        ConfidenceFactor(
            name="history_support",
            label="历史案例支持数量",
            value=hist_value,
            weight=w_hist,
            weighted_score=w_hist * hist_value,
            shortfall=w_hist * (1.0 - hist_value),
            detail={
                "adopted_case_count": len(history_evidence.adopted_cases),
                "same_job_case_count": history_evidence.same_job_count,
                "cross_job_case_count": history_evidence.cross_job_count,
                "adopted_case_ids": history_evidence.case_ids,
                "saturation_k": config.history_saturation_k,
                "rule": f"min(1, 采纳案例数 / {config.history_saturation_k})",
                "has_history_evidence": history_evidence.has_history_evidence,
            },
        ),
        ConfidenceFactor(
            name="demand_percentile",
            label="需求强度分位",
            value=dem_value,
            weight=w_dem,
            weighted_score=w_dem * dem_value,
            shortfall=w_dem * (1.0 - dem_value),
            detail={
                "demand_weight": round(demand_weight, 8),
                "raw_count": raw_count,
                "demand_percentile": round(demand_percentile, 6),
                "directly_required_by_target_job": directly_required,
                "rule": "该技能降权后需求权重在目标职位全部需求技能中的 <= 占比；"
                        "非目标职位直接需求的前置技能记 0",
            },
        ),
    ]

    score = sum(f.weighted_score for f in factors)
    needs_review = score < threshold - 1e-12

    deduction_factors = [f.name for f in factors if f.shortfall > 1e-9]
    reasons: list[str] = []
    for factor in factors:
        if factor.shortfall <= 1e-9:
            continue
        if factor.name == "prereq_completeness":
            reasons.append(
                f"[前置完整度] 因子值 {factor.value:.2f}（{factor.detail['prereq_satisfied']}/"
                f"{factor.detail['prereq_total']} 个直接前置满足；已掌握 "
                f"{factor.detail['prereq_mastered']}、路径更早 "
                f"{factor.detail['prereq_planned_earlier']}），权重 {factor.weight:.2f}，"
                f"拉低总分 {factor.shortfall:.4f}。"
            )
        elif factor.name == "history_support":
            ids = ",".join(factor.detail["adopted_case_ids"]) or "无"
            reasons.append(
                f"[历史证据] 采纳案例 {factor.detail['adopted_case_count']} 个"
                f"（同职位 {factor.detail['same_job_case_count']}、跨职位 "
                f"{factor.detail['cross_job_case_count']}；案例标识：{ids}），"
                f"支持分 {factor.value:.2f}（饱和 k={factor.detail['saturation_k']}），"
                f"权重 {factor.weight:.2f}，拉低总分 {factor.shortfall:.4f}；"
                + ("该技能无历史案例支持，需人工复核证据来源。"
                   if factor.detail["adopted_case_count"] == 0 else "")
            )
        else:
            if not factor.detail["directly_required_by_target_job"]:
                reasons.append(
                    f"[需求分位] 该技能不是目标职位的直接需求技能（仅作为前置进入路径），"
                    f"目标职位需求权重 0、分位 0.00，权重 {factor.weight:.2f}，"
                    f"拉低总分 {factor.shortfall:.4f}；需人工确认该跨技能前置边的可靠性。"
                )
            else:
                reasons.append(
                    f"[需求分位] 需求强度分位 {factor.value:.2f}（需求权重 "
                    f"{factor.detail['demand_weight']:.4f}，原始计数 "
                    f"{factor.detail['raw_count']}），权重 {factor.weight:.2f}，"
                    f"拉低总分 {factor.shortfall:.4f}。"
                )

    if needs_review:
        reasons.insert(0, f"置信度 {score:.4f} 低于阈值 {threshold:.2f}，标记为需人工复核。")

    return ConfidenceResult(
        skill_id=skill_id, score=score, threshold=threshold, needs_review=needs_review,
        factors=factors, deduction_factors=deduction_factors, review_reasons=reasons,
    )
