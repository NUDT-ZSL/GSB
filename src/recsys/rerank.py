"""基础排序分与主题覆盖缺口边际增益的联合重排。

流程：

1. 用 NumPy 构建 候选 × 需求主题 的覆盖统计矩阵（精确路 / 扩展路均可覆盖）；
2. 基础分做固定区间归一化，并叠加受上限约束的冷启动加分；
3. 逐位贪心：每轮计算每个候选对“尚未覆盖主题”的边际增益
   （新增覆盖主题数 / 需求主题总数），与归一化基础分按配置权重联合打分；
4. 平手时依次比较原始基础分、资源标识，保证固定种子下逐项可复现；
5. 冷启动首位保护：冷启动资源一律不得占据推荐首位（加分与单点覆盖增益都
   不能成为抬到第一的理由），首位轮次只在非冷启动候选中择优；仅当目录
   候选全部为冷启动资源时才放开，并在该情形下按不含加分的联合分排序。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .coldstart import ColdStartBonus, attach_bonuses
from .recall import Candidate, supported_demand_themes


@dataclass
class RankedItem:
    rank: int
    resource_id: str
    base_score: float
    coldstart_bonus: float
    effective_score: float
    marginal_gain: float
    final_score: float
    newly_covered_themes: tuple[str, ...]
    routes: tuple[str, ...]
    is_cold_start: bool


def build_coverage_matrix(candidates: list[Candidate], themes: tuple[str, ...]):
    """返回 (候选数, 主题数) 的 0/1 覆盖矩阵与主题列索引。"""
    theme_index = {theme: col for col, theme in enumerate(themes)}
    matrix = np.zeros((len(candidates), len(themes)), dtype=np.int8)
    for row, candidate in enumerate(candidates):
        for theme in supported_demand_themes(candidate):
            col = theme_index.get(theme)
            if col is not None:
                matrix[row, col] = 1
    return matrix, theme_index


def normalize_base_scores(candidates: list[Candidate], config: dict) -> np.ndarray:
    """按配置固定区间做 min-max 归一化；全量同分时统一给 0.5。"""
    scores = np.array([candidate.resource.base_score for candidate in candidates], dtype=float)
    floor = config["score_floor"]
    ceiling = config["score_ceiling"]
    span = ceiling - floor
    low, high = float(scores.min()), float(scores.max())
    if high - low < 1e-12:
        return np.full_like(scores, 0.5)
    normalized = (scores - low) / (high - low)
    return floor + normalized * span


def rerank(
    candidates: list[Candidate],
    demand_themes: tuple[str, ...],
    config: dict,
) -> tuple[list[RankedItem], np.ndarray, dict[str, ColdStartBonus]]:
    """联合重排，返回有序推荐项、覆盖矩阵与冷启动加分明细。"""
    if not candidates:
        return [], np.zeros((0, len(demand_themes)), dtype=np.int8), {}

    bonuses = attach_bonuses(candidates, config)
    coverage_matrix, theme_index = build_coverage_matrix(candidates, demand_themes)
    normalized_base = normalize_base_scores(candidates, config)
    bonus_vector = np.array(
        [bonuses[candidate.resource_id].capped_bonus for candidate in candidates],
        dtype=float,
    )
    # 加分叠加在归一化基础分上，并截断到配置区间，避免加分突破整体量纲
    effective_base = np.clip(
        normalized_base + bonus_vector,
        config["score_floor"],
        config["score_ceiling"],
    )

    weight = config["coverage_weight"]
    total_themes = max(len(demand_themes), 1)
    remaining = np.ones(len(demand_themes), dtype=bool)
    available = np.ones(len(candidates), dtype=bool)
    ranked: list[RankedItem] = []
    top_k = min(config["top_k"], len(candidates))

    for rank in range(1, top_k + 1):
        best_row = None
        best_final = -1.0
        best_gain = -1.0
        for row in range(len(candidates)):
            if not available[row]:
                continue
            candidate = candidates[row]

            # 首位保护：首位轮次直接排除冷启动资源
            if rank == 1 and candidate.resource.is_cold_start:
                continue

            newly = coverage_matrix[row] & remaining
            marginal_gain = float(newly.sum()) / total_themes
            final_score = (1 - weight) * float(effective_base[row]) + weight * marginal_gain

            if best_row is None or _beats(
                final_score,
                best_final,
                marginal_gain,
                best_gain,
                candidate.resource.base_score,
                candidates[best_row].resource.base_score if best_row is not None else -1.0,
                candidate.resource_id,
                candidates[best_row].resource_id if best_row is not None else "",
            ):
                best_row = row
                best_final = final_score
                best_gain = marginal_gain

        if best_row is None:
            # 目录全为冷启动资源时才放开保护，并记录该资源不能因加分获益的事实
            for row in range(len(candidates)):
                if not available[row]:
                    continue
                newly = coverage_matrix[row] & remaining
                marginal_gain = float(newly.sum()) / total_themes
                no_bonus_base = float(normalized_base[row])
                final_score = (1 - weight) * no_bonus_base + weight * marginal_gain
                if best_row is None or final_score > best_final or (
                    final_score == best_final
                    and candidates[row].resource_id < candidates[best_row].resource_id
                ):
                    best_row = row
                    best_final = final_score
                    best_gain = marginal_gain

        candidate = candidates[best_row]
        newly = coverage_matrix[best_row] & remaining
        newly_themes = tuple(
            demand_themes[col]
            for col in range(len(demand_themes))
            if newly[col]
        )
        remaining = remaining & (~newly)
        available[best_row] = False

        bonus = bonuses[candidate.resource_id]
        ranked.append(
            RankedItem(
                rank=rank,
                resource_id=candidate.resource_id,
                base_score=round(candidate.resource.base_score, 4),
                coldstart_bonus=round(bonus.capped_bonus, 4),
                effective_score=round(float(effective_base[best_row]), 4),
                marginal_gain=round(best_gain, 4),
                final_score=round(float(best_final), 4),
                newly_covered_themes=newly_themes,
                routes=candidate.route_names,
                is_cold_start=candidate.resource.is_cold_start,
            )
        )

    return ranked, coverage_matrix, bonuses


def _beats(
    final_score: float,
    best_final: float,
    gain: float,
    best_gain: float,
    raw_base: float,
    best_raw_base: float,
    resource_id: str,
    best_resource_id: str,
) -> bool:
    """平手裁决：联合分 -> 边际增益 -> 原始基础分 -> 资源标识升序。"""
    if final_score != best_final:
        return final_score > best_final
    if gain != best_gain:
        return gain > best_gain
    if raw_base != best_raw_base:
        return raw_base > best_raw_base
    return resource_id < best_resource_id
