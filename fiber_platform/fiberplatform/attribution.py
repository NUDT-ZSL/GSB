"""连续未覆盖纤维层级归因。

两类业务原因（与验收口径一致）：

- ``LOW_SCORE_BELOW_GATE``：该层级候选材料的最高初检分仍低于层级进入门槛
  ``SCORE_ENTRY_GATE``，即“初检分整体偏低”，建议补充人工标注 / 复核构造
  相似度向量与同义词归一，或评估下调门槛、追加定向查询意图。
- ``BUDGET_EXHAUSTED``：层级存在达门槛材料，但连续未覆盖窗口内各批探索预算
  均被耗尽（``consumed == budget``、``remaining == 0``），预算在选择到达该
  层级之前已用完，建议追加探索预算或调整覆盖缺口权重。

归因证据（分数区间、窗口批次、预算消耗、层级最佳候选排名）随结果落库。
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from .codes import (
    CAUSE_BUDGET_EXHAUSTED,
    CAUSE_LOW_SCORE_GATE,
)
from .scoring import SCORE_ENTRY_GATE, MIN_UNCOVERED_STREAK
from .taxonomy import NODES, TREE_ORDER


def node_belongs(member_node_id: Optional[str], ancestor_node_id: str) -> bool:
    """材料解析节点是否落在某标签树节点子树内。"""
    if not member_node_id:
        return False
    if member_node_id == ancestor_node_id:
        return True
    member = NODES.get(member_node_id)
    ancestor = NODES.get(ancestor_node_id)
    if member is None or ancestor is None:
        return False
    cur = member.parent_id
    while cur is not None:
        if cur == ancestor_node_id:
            return True
        cur = NODES[cur].parent_id
    return False


def attribute_for_batch(batch_result: dict,
                        coverage_rows: Sequence[dict],
                        candidates: Sequence[dict],
                        score_by_material: Dict[str, float],
                        history_batches: Sequence[dict],
                        gate: float = SCORE_ENTRY_GATE,
                        min_streak: int = MIN_UNCOVERED_STREAK) -> List[dict]:
    """对本批达到连续未覆盖阈值的层级生成归因记录。"""
    batch_no = batch_result["batch_no"]
    scenario_id = batch_result.get("scenario_id")
    attribution_rows: List[dict] = []

    for row in coverage_rows:
        node_id = row["node_id"]
        if NODES[node_id].level == 0:
            continue
        streak = int(row["uncovered_streak"])
        if streak < min_streak:
            continue

        node_candidates = [
            c for c in candidates if node_belongs(c["node_id"], node_id)
        ]
        node_scores = [
            score_by_material[c["material_id"]]
            for c in node_candidates
            if c["material_id"] in score_by_material
        ]
        if not node_scores:
            continue
        top_score = max(node_scores)
        mean_score = sum(node_scores) / len(node_scores)

        window = list(history_batches[-streak:]) if streak <= len(history_batches) \
            else list(history_batches)
        exhausted_batches: List[str] = []
        budget_used_window = 0.0
        for prior in window:
            if prior.get("status") != "ACCEPTED":
                continue
            budget_total = float(prior.get("budget_total", 0) or 0)
            consumed = float(prior.get("budget_consumed", 0) or 0)
            remaining = float(prior.get("budget_remaining", 0) or 0)
            budget_used_window += consumed
            if budget_total > 0 and remaining <= 1e-9 and consumed + 1e-9 >= budget_total:
                exhausted_batches.append(prior["batch_no"])

        best_material = max(
            (c for c in node_candidates if c["material_id"] in score_by_material),
            key=lambda c: score_by_material[c["material_id"]],
            default=None,
        )
        best_rank = None
        ranking = batch_result.get("exploration_ranking_start") or []
        if best_material is not None:
            for rank, item in enumerate(ranking, start=1):
                if item["material_id"] == best_material["material_id"]:
                    best_rank = rank
                    break

        if top_score < gate:
            cause = CAUSE_LOW_SCORE_GATE
            action = "SUPPLEMENT_ANNOTATION"
            suggestion = (
                f"层级「{NODES[node_id].name_zh}」({node_id}) 共 {len(node_scores)} 个候选，"
                f"最高初检分 {top_score:.4f} 低于进入门槛 {gate:.2f}；"
                f"建议补充人工标注、复核该层级构造相似度向量与同义词归一，"
                f"或评估下调门槛/增设定向查询意图后再安排曝光。"
            )
        elif exhausted_batches:
            cause = CAUSE_BUDGET_EXHAUSTED
            action = "ADD_BUDGET"
            suggestion = (
                f"层级「{NODES[node_id].name_zh}」({node_id}) 最高初检分 {top_score:.4f} "
                f"已达门槛 {gate:.2f}，但连续 {streak} 批未曝光，窗口内 "
                f"{len(exhausted_batches)} 批探索预算耗尽（{', '.join(exhausted_batches)}）；"
                f"建议追加每批探索预算或提高层级覆盖缺口权重，使该层级在预算耗尽前被选中。"
            )
        else:
            cause = "SELECTION_PRIORITY_NOT_REACHED"
            action = "TUNE_WEIGHTS"
            suggestion = (
                f"层级「{NODES[node_id].name_zh}」({node_id}) 分数达门槛且窗口内预算未全部"
                f"耗尽仍未被选中，建议检查 UCB/覆盖缺口权重与饱和阈值。"
            )

        attribution_rows.append({
            "scenario_id": scenario_id,
            "batch_no": batch_no,
            "node_id": node_id,
            "node_name_zh": NODES[node_id].name_zh,
            "node_level": NODES[node_id].level,
            "uncovered_streak": streak,
            "candidate_count": len(node_scores),
            "node_max_score": round(top_score, 6),
            "node_mean_score": round(mean_score, 6),
            "entry_gate": gate,
            "score_band": _score_band(top_score, gate),
            "cause_code": cause,
            "action": action,
            "suggestion": suggestion,
            "evidence": {
                "window_batches": [b["batch_no"] for b in window],
                "exhausted_batches": exhausted_batches,
                "budget_consumed_window": round(budget_used_window, 6),
                "best_material_id": best_material["material_id"] if best_material else None,
                "best_material_score": round(
                    score_by_material[best_material["material_id"]], 6)
                if best_material else None,
                "best_start_rank_in_batch": best_rank,
                "exploration_count": batch_result.get("exploration_count"),
            },
        })
    return attribution_rows


def _score_band(top_score: float, gate: float) -> str:
    if top_score < gate * 0.85:
        return "far_below_gate"
    if top_score < gate:
        return "below_gate"
    if top_score < gate + 0.12:
        return "at_gate"
    return "above_gate"


def latest_attribution_by_node(all_rows: Sequence[dict]) -> List[dict]:
    """取每个 (scenario, node) 最后一次归因记录，形成批次序列末端归因清单。"""
    latest: Dict[tuple, dict] = {}
    for row in all_rows:
        latest[(row.get("scenario_id"), row["node_id"])] = row
    return sorted(latest.values(),
                  key=lambda r: (r.get("scenario_id") or "", TREE_ORDER.index(r["node_id"])))
