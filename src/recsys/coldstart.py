"""冷启动资源曝光加分。

加分仅对无历史使用记录（``history_usage == 0``）的资源生效，依据三个可复核因子：

1. 活跃主题数：资源标签覆盖的主题越多，可承接的需求主题越广；
2. 标签完整度：主题标签 / 服务对象 / 适用地区三类字段齐备程度；
3. 适用地区匹配程度：需求地区与资源地区的行政层级距离映射分。

加分受配置上限约束，并且禁止冷启动资源仅凭标记被抬到列表首位
（由 :mod:`recsys.rerank` 在选首位时强制执行）。
"""

from __future__ import annotations

from dataclasses import dataclass

from .recall import Candidate
from .region import region_match_score


@dataclass
class ColdStartBonus:
    resource_id: str
    is_cold_start: bool
    active_theme_score: float
    label_completeness_score: float
    region_match_score: float
    raw_bonus: float
    capped_bonus: float

    def as_row(self) -> dict:
        return {
            "resource_id": self.resource_id,
            "is_cold_start": int(self.is_cold_start),
            "active_theme_score": round(self.active_theme_score, 4),
            "label_completeness_score": round(self.label_completeness_score, 4),
            "region_match_score": round(self.region_match_score, 4),
            "raw_bonus": round(self.raw_bonus, 4),
            "capped_bonus": round(self.capped_bonus, 4),
        }


def _label_completeness(candidate: Candidate, full_label_fields: int) -> float:
    resource = candidate.resource
    present = 0
    if resource.themes:
        present += 1
    if resource.beneficiaries:
        present += 1
    if any(part is not None for part in resource.region):
        present += 1
    return min(present / full_label_fields, 1.0)


def compute_bonus(candidate: Candidate, config: dict) -> ColdStartBonus:
    """计算单个候选的冷启动加分；非冷启动资源加分为 0。"""
    resource = candidate.resource
    weights = config["coldstart_factor_weights"]

    if resource.history_usage > 0 or not resource.is_cold_start:
        zero = ColdStartBonus(
            resource_id=resource.resource_id,
            is_cold_start=False,
            active_theme_score=0.0,
            label_completeness_score=0.0,
            region_match_score=0.0,
            raw_bonus=0.0,
            capped_bonus=0.0,
        )
        return zero

    # 活跃主题数：以 3 个主题标签为满分锚点
    active_theme_score = min(len(resource.themes) / 3.0, 1.0)
    label_score = _label_completeness(candidate, config["full_label_fields"])
    region_score = region_match_score(candidate.region_distance)

    raw_bonus = (
        weights["active_themes"] * active_theme_score
        + weights["label_completeness"] * label_score
        + weights["region_match"] * region_score
    )
    cap = config["coldstart_bonus_cap"]
    capped_bonus = min(raw_bonus, cap)

    return ColdStartBonus(
        resource_id=resource.resource_id,
        is_cold_start=True,
        active_theme_score=active_theme_score,
        label_completeness_score=label_score,
        region_match_score=region_score,
        raw_bonus=raw_bonus,
        capped_bonus=capped_bonus,
    )


def attach_bonuses(candidates: list[Candidate], config: dict) -> dict[str, ColdStartBonus]:
    """批量计算加分，返回 资源标识 -> 加分明细。"""
    return {
        candidate.resource_id: compute_bonus(candidate, config)
        for candidate in candidates
    }
