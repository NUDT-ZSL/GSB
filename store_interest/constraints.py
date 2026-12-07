"""陈列位几何规则约束重排（业务要求 4）。

硬约束（不满足则该 候选×陈列位 配对不可用）：
  RULE_CAPACITY_FULL          容量未被占满（含本次快照已分配槽位）
  RULE_ADJACENCY_CONFLICT     与左右邻接陈列位品类不冲突（配置化冲突对）
优先级评分（连续）：
  eye_score  = clamp(1 - |层高 - 视线高度| / eye_band, 0, 1)
  slack_ratio= 剩余槽位 / 容量上限
  feasibility = eye_weight*eye_score + slack_weight*slack_ratio

候选商品只在其贡献主题对应的主题区内选择陈列位（主题区由陈列位 zone_topic
与商品主题标签确定）；多主题商品可在多个主题区中选择。分配按召回顺序贪心
占用槽位，随后按 兴趣归一×interest_weight + 可行度×feasibility_weight 重排。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import SolverConfig
from .models import Dataset, Position
from .recall import CandidateRecall, RecallResult

RULE_CAPACITY_FULL = "RULE_CAPACITY_FULL"
RULE_ADJACENCY_CONFLICT = "RULE_ADJACENCY_CATEGORY_CONFLICT"
RULE_EYE_PRIORITY = "RULE_EYE_LEVEL_PRIORITY"  # 非排除规则，体现在可行度与排序中


@dataclass
class ConflictPolicy:
    category_pairs: set[tuple[str, str]]
    topic_pairs: set[tuple[str, str]]
    category_topic: dict[str, str]

    @classmethod
    def from_config(cls, pairs: list[list[str]], category_topic: dict[str, str]) -> "ConflictPolicy":
        topic_ids = set(category_topic.values())
        category_pairs: set[tuple[str, str]] = set()
        topic_pairs: set[tuple[str, str]] = set()
        for raw_pair in pairs:
            if len(raw_pair) != 2:
                continue
            a, b = str(raw_pair[0]), str(raw_pair[1])
            if a in topic_ids and b in topic_ids:
                topic_pairs.add(tuple(sorted((a, b))))
            else:
                category_pairs.add(tuple(sorted((a, b))))
        return cls(category_pairs, topic_pairs, category_topic)

    def _adjacent_topic(self, adjacent_category: str) -> str | None:
        return self.category_topic.get(adjacent_category)

    def conflicts_with_adjacent(
        self,
        candidate_category: str,
        candidate_topics: list[str],
        adjacent_category: str,
    ) -> bool:
        pair = tuple(sorted((candidate_category, adjacent_category)))
        if pair in self.category_pairs:
            return True
        adj_topic = self._adjacent_topic(adjacent_category)
        if adj_topic is None:
            return False
        for topic in candidate_topics:
            tpair = tuple(sorted((topic, adj_topic)))
            if tpair in self.topic_pairs:
                return True
        return False

    def conflicting_adjacents(
        self,
        candidate_category: str,
        candidate_topics: list[str],
        adjacent_categories: list[str],
    ) -> list[str]:
        return [
            adj
            for adj in adjacent_categories
            if self.conflicts_with_adjacent(candidate_category, candidate_topics, adj)
        ]


def eye_score(position: Position, solver: SolverConfig) -> float:
    delta = abs(position.layer_height_cm - position.eye_height_cm)
    return max(0.0, min(1.0, 1.0 - delta / max(solver.eye_band_cm, 1e-9)))


@dataclass
class PairCheck:
    product_id: str
    position_id: str
    occupancy_before: int
    capacity_max: int
    allocated_in_plan: int
    remaining: int
    cap_ok: bool
    conflict_ok: bool
    conflict_objects: list[str]
    eye_score: float
    slack_ratio: float
    feasibility_score: float
    feasible: bool
    violation_rules: list[str]
    detail: str

    def to_row(self, snapshot_id: str, session_id: str) -> dict[str, Any]:
        return {
            "snapshot_id": snapshot_id,
            "session_id": session_id,
            "product_id": self.product_id,
            "position_id": self.position_id,
            "cap_ok": 1 if self.cap_ok else 0,
            "conflict_ok": 1 if self.conflict_ok else 0,
            "eye_score": round(self.eye_score, 6),
            "cap_slack": round(self.slack_ratio, 6),
            "feasibility_score": round(self.feasibility_score, 6),
            "feasible": 1 if self.feasible else 0,
            "violation_rule": ",".join(self.violation_rules) or None,
            "conflict_object": ";".join(self.conflict_objects) or None,
            "detail": self.detail,
        }


@dataclass
class Recommendation:
    candidate: CandidateRecall
    position: Position
    pair_check: PairCheck
    interest_norm: float
    feasibility_score: float
    final_score: float
    final_rank: int = 0
    action: str = ""
    rank_basis: str = ""

    def to_record(self) -> dict[str, Any]:
        c = self.candidate
        p = self.position
        return {
            "final_rank": self.final_rank,
            "product_id": c.product.product_id,
            "product_name": c.product.name,
            "category": c.product.category,
            "topic_id": c.product.primary_topic,
            "contributing_topics": c.contributing_topics,
            "recall_rank": c.rec_rank,
            "assigned_position_id": p.position_id,
            "position_zone_topic": p.zone_topic,
            "position_primary_category": p.primary_category,
            "layer_height_cm": p.layer_height_cm,
            "eye_height_cm": p.eye_height_cm,
            "eye_score": round(self.pair_check.eye_score, 6),
            "occupancy_before": self.pair_check.occupancy_before,
            "capacity_max": self.pair_check.capacity_max,
            "remaining_slots": self.pair_check.remaining,
            "interest_score": round(c.recall_score, 9),
            "interest_norm": round(self.interest_norm, 6),
            "feasibility_score": round(self.feasibility_score, 6),
            "final_score": round(self.final_score, 9),
            "action": self.action,
            "rank_basis": self.rank_basis,
            "evidence": [e.to_dict() for e in c.evidence],
        }


@dataclass
class ExcludedCandidate:
    candidate: CandidateRecall
    rules: list[str]
    conflict_objects: list[str]
    reason_summary: str
    checks: list[PairCheck] = field(default_factory=list)

    def to_record(self) -> dict[str, Any]:
        return {
            "product_id": self.candidate.product.product_id,
            "product_name": self.candidate.product.name,
            "category": self.candidate.product.category,
            "recall_rank": self.candidate.rec_rank,
            "recall_score": round(self.candidate.recall_score, 9),
            "excluded_rules": self.rules,
            "conflict_objects": self.conflict_objects,
            "reason_summary": self.reason_summary,
        }


@dataclass
class RerankResult:
    recommendations: list[Recommendation]
    excluded: list[ExcludedCandidate]
    checks: list[PairCheck]
    slot_usage: dict[str, int]
    policy: ConflictPolicy


def rerank_candidates(
    recall: RecallResult,
    dataset: Dataset,
    solver: SolverConfig,
    category_topic: dict[str, str],
) -> RerankResult:
    policy = ConflictPolicy.from_config(solver.conflict_pairs, category_topic)
    occupancy = dataset.occupancy()
    used: dict[str, int] = {pid: 0 for pid in dataset.positions}
    checks: list[PairCheck] = []
    recommendations: list[Recommendation] = []
    excluded: list[ExcludedCandidate] = []

    all_recall_scores = [c.recall_score for c in recall.candidates] or [1.0]
    max_recall = max(all_recall_scores) if all_recall_scores else 1.0
    if max_recall <= 0:
        max_recall = 1.0

    for candidate in recall.ranked(solver.recall_top_n):
        eligible_ids = sorted(
            pid
            for pid, pos in dataset.positions.items()
            if pos.zone_topic in set(candidate.contributing_topics)
        )
        evaluated: list[PairCheck] = []
        best_pos: Position | None = None
        best_check: PairCheck | None = None
        best_key: tuple[float, float, float] | None = None

        for pid in eligible_ids:
            pos = dataset.positions[pid]
            occ_before = occupancy.get(pid, 0)
            allocated = used[pid]
            remaining = pos.capacity_max - occ_before - allocated
            cap_ok = remaining > 0
            hits = policy.conflicting_adjacents(
                candidate.product.category,
                candidate.product.topic_tags,
                pos.adjacent_categories,
            )
            conflict_ok = not hits
            e_score = eye_score(pos, solver)
            slack = max(remaining, 0) / pos.capacity_max if pos.capacity_max > 0 else 0.0
            feasible = cap_ok and conflict_ok
            feas = solver.eye_weight * e_score + solver.slack_weight * slack if feasible else 0.0

            violations: list[str] = []
            objects: list[str] = []
            details: list[str] = []
            if not cap_ok:
                violations.append(RULE_CAPACITY_FULL)
                objects.append(pid)
                details.append(
                    f"容量不足: capacity_max={pos.capacity_max}, 已登记={occ_before}, "
                    f"本快照已分配={allocated}, 剩余={remaining}"
                )
            if not conflict_ok:
                violations.append(RULE_ADJACENCY_CONFLICT)
                for adj in hits:
                    obj = f"{pid}|adjacent={adj}"
                    objects.append(obj)
                details.append(f"邻接品类冲突: 候选品类={candidate.product.category}, 冲突邻接={hits}")

            check = PairCheck(
                product_id=candidate.product.product_id,
                position_id=pid,
                occupancy_before=occ_before,
                capacity_max=pos.capacity_max,
                allocated_in_plan=allocated,
                remaining=remaining,
                cap_ok=cap_ok,
                conflict_ok=conflict_ok,
                conflict_objects=hits,
                eye_score=e_score,
                slack_ratio=slack,
                feasibility_score=feas,
                feasible=feas,
                violation_rules=violations,
                detail="; ".join(details),
            )
            evaluated.append(check)
            checks.append(check)

            if feasible:
                key = (feas, e_score, slack)
                if (
                    best_pos is None
                    or best_key is None
                    or key > best_key
                    or (key == best_key and pid < best_pos.position_id)
                ):
                    best_pos = pos
                    best_check = check
                    best_key = key

        if best_pos is not None and best_check is not None:
            pos = best_pos
            check = best_check
            feas = check.feasibility_score
            used[pos.position_id] += 1
            interest_norm = candidate.recall_score / max_recall
            final_score = (
                solver.interest_weight * interest_norm
                + solver.feasibility_weight * feas
            )
            action = (
                "原位补货"
                if pos.position_id == candidate.product.position_id
                else "调整至推荐陈列位"
            )
            basis = (
                f"兴趣归一={interest_norm:.4f}(recall={candidate.recall_score:.4f}/max={max_recall:.4f})"
                f"×{solver.interest_weight:.2f} + "
                f"规则可行度={feas:.4f}(视线={check.eye_score:.3f},"
                f"层高{pos.layer_height_cm:g}vs眼高{pos.eye_height_cm:g},"
                f"容量余量={check.slack_ratio:.3f})×{solver.feasibility_weight:.2f} "
                f"= {final_score:.4f}"
            )
            recommendations.append(
                Recommendation(
                    candidate=candidate,
                    position=pos,
                    pair_check=check,
                    interest_norm=interest_norm,
                    feasibility_score=feas,
                    final_score=final_score,
                    action=action,
                    rank_basis=basis,
                )
            )
        else:
            rules: list[str] = []
            objects: list[str] = []
            for check in evaluated:
                for rule in check.violation_rules:
                    if rule not in rules:
                        rules.append(rule)
                if RULE_ADJACENCY_CONFLICT in check.violation_rules:
                    for adj in check.conflict_objects:
                        obj = f"{check.position_id}|adjacent={adj}"
                        if obj not in objects:
                            objects.append(obj)
                if RULE_CAPACITY_FULL in check.violation_rules and check.position_id not in objects:
                    objects.append(check.position_id)
            summary = (
                f"候选 {candidate.product.product_id} 在贡献主题 {candidate.contributing_topics} "
                f"的 {len(eligible_ids)} 个陈列位上均无可行配对；"
                f"拦截规则={rules or ['无可用位']}；冲突对象={objects or '无'}"
            )
            excluded.append(
                ExcludedCandidate(
                    candidate=candidate,
                    rules=rules,
                    conflict_objects=objects,
                    reason_summary=summary,
                    checks=evaluated,
                )
            )

    recommendations.sort(
        key=lambda r: (-r.final_score, -r.candidate.recall_score, r.candidate.product.product_id)
    )
    for rank, rec in enumerate(recommendations, start=1):
        rec.final_rank = rank

    excluded.sort(key=lambda e: (-e.candidate.recall_score, e.candidate.product.product_id))
    return RerankResult(
        recommendations=recommendations,
        excluded=excluded,
        checks=checks,
        slot_usage=used,
        policy=policy,
    )
