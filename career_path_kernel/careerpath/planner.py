"""带前置约束的学习路径生成与逐条路径证据组装。

路径算法（确定性）：
1. 以缺口排序中的每个可路径化缺口为“锚点”，取其在破环 DAG 上的传递前置闭包，
   与缺口本身合并为待排技能集合 V（已掌握的前置不进入 V）。
2. 若某缺口的前置闭包中存在“不在任何职位要求清单中且学员未掌握”的技能，
   该缺口标记为 blocked 并给出原因与依赖链，绝不静默丢弃。
3. 对 V 做拓扑调度：每一步在“全部直接前置已掌握或已入路径”的就绪技能中，
   按 ``(锚点最高严重度降序, 支撑锚点数量降序, 技能 id 升序)`` 选择，
   既满足硬前置约束，又让高严重度缺口的关键链尽量先行。
4. 逐条组装前置满足证据、目标职位需求强度分值、历史案例证据与置信度因子。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .confidence import ConfidenceResult, evaluate_confidence
from .config import Config
from .demand import DemandMatrix
from .gaps import GapReport
from .graph import GraphBuildResult
from .history import SkillHistoryEvidence
from .model import SnapshotData, Student


@dataclass
class PrereqEvidence:
    skill_id: str
    skill_name: str
    status: str  # mastered | planned_earlier | unsatisfied
    self_level: int | None
    position: int | None
    edge_id: str | None
    edge_source: str | None

    def to_dict(self) -> dict:
        return {
            "prerequisite_skill_id": self.skill_id,
            "prerequisite_skill_name": self.skill_name,
            "satisfaction_status": self.status,
            "status_label": {
                "mastered": "学员已掌握",
                "planned_earlier": f"计划在路径第 {self.position} 位学习",
                "unsatisfied": "未满足且不在路径中",
            }.get(self.status, self.status),
            "self_level": self.self_level,
            "path_position": self.position,
            "dependency_edge_id": self.edge_id,
            "dependency_edge_source": self.edge_source,
        }


@dataclass
class PathItem:
    position: int
    skill_id: str
    skill_name: str
    category: str
    is_target_gap: bool
    gap_rank: int | None
    anchor_gap_ids: list[str]
    anchor_severity: float
    prereq_evidence: list[PrereqEvidence]
    prereq_total: int
    prereq_satisfied: int
    prereq_mastered_count: int
    prereq_planned_count: int
    demand_evidence: dict
    history_evidence: dict
    confidence: ConfidenceResult
    constraint_ok: bool

    def to_dict(self) -> dict:
        return {
            "position": self.position,
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "category": self.category,
            "is_target_job_gap": self.is_target_gap,
            "gap_rank_in_severity": self.gap_rank,
            "anchor_gap_ids": list(self.anchor_gap_ids),
            "anchor_severity": round(self.anchor_severity, 8),
            "path_evidence": {
                "prerequisite_satisfaction": [p.to_dict() for p in self.prereq_evidence],
                "prereq_counts": {
                    "total_direct_prerequisites": self.prereq_total,
                    "satisfied": self.prereq_satisfied,
                    "satisfied_by_mastery": self.prereq_mastered_count,
                    "satisfied_by_earlier_path": self.prereq_planned_count,
                },
                "target_job_demand": self.demand_evidence,
                "history_cases": self.history_evidence,
            },
            "confidence": self.confidence.to_dict(),
            "constraint_check_ok": self.constraint_ok,
        }


@dataclass
class BlockedGap:
    skill_id: str
    skill_name: str
    severity: float
    gap_rank: int
    reason: str
    blocking_prerequisites: list[dict]
    dependency_chains: list[list[str]]

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "severity": round(self.severity, 8),
            "gap_rank_in_severity": self.gap_rank,
            "pathable": False,
            "block_reason": self.reason,
            "blocking_prerequisites": self.blocking_prerequisites,
            "dependency_chains": self.dependency_chains,
        }


@dataclass
class PathPlan:
    job_id: str
    student_id: str
    confidence_threshold: float
    sequence: list[str]
    items: list[PathItem]
    blocked_gaps: list[BlockedGap]
    constraint_verification: dict

    def item_by_skill(self, skill_id: str) -> PathItem | None:
        for item in self.items:
            if item.skill_id == skill_id:
                return item
        return None

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "student_id": self.student_id,
            "confidence_threshold": self.confidence_threshold,
            "path_length": len(self.items),
            "sequence": list(self.sequence),
            "items": [i.to_dict() for i in self.items],
            "blocked_gaps": [b.to_dict() for b in self.blocked_gaps],
            "constraint_verification": self.constraint_verification,
        }


def _find_chain(graph, src: str, dst: str) -> list[str] | None:
    """在 DAG 上找一条 src -> ... -> dst 的有向路径（BFS，确定性）。"""
    if src == dst:
        return [src]
    prev: dict[str, str] = {}
    seen = {src}
    queue = [src]
    while queue:
        cur = queue.pop(0)
        for nxt in sorted(graph.out.get(cur, [])):
            if nxt in seen:
                continue
            seen.add(nxt)
            prev[nxt] = cur
            if nxt == dst:
                chain = [dst]
                while chain[-1] != src:
                    chain.append(prev[chain[-1]])
                return list(reversed(chain))
            queue.append(nxt)
    return None


def build_path_plan(
    data: SnapshotData,
    matrix: DemandMatrix,
    graph_result: GraphBuildResult,
    gap_report: GapReport,
    history_evidence: dict[str, SkillHistoryEvidence],
    student: Student,
    job_id: str,
    config: Config,
    threshold: float,
) -> PathPlan:
    dag = graph_result.dag
    mastered = gap_report.mastered
    universe = data.all_required_skill_ids()
    gap_by_id = {g.skill_id: g for g in gap_report.gaps}

    # ---- 1. 区分可路径化缺口与阻塞缺口 ----
    blocked: list[BlockedGap] = []
    pathable_gaps: list = []
    for gap in gap_report.gaps:
        ancestors = dag.ancestor_closure(gap.skill_id)
        blockers = sorted(a for a in ancestors if a not in mastered and a not in universe)
        if not blockers:
            pathable_gaps.append(gap)
            continue
        blocker_details = []
        chains: list[list[str]] = []
        for blocker in blockers:
            level = student.skills.get(blocker)
            blocker_details.append({
                "skill_id": blocker,
                "skill_name": data.skill_name(blocker),
                "self_level": level,
                "status": "not_mastered",
                "why_blocking": "该前置技能不在任何职位的技能要求清单中，且学员未达到掌握阈值",
            })
            chain = _find_chain(dag, blocker, gap.skill_id)
            if chain:
                chains.append(chain)
        blocked.append(BlockedGap(
            skill_id=gap.skill_id, skill_name=gap.skill_name, severity=gap.severity,
            gap_rank=gap.rank,
            reason=(
                f"缺口 {gap.skill_id}（{gap.skill_name}，严重度 {gap.severity:.4f}，"
                f"缺口排序第 {gap.rank}）存在无法满足的前置：{', '.join(blockers)}"
                f"（{', '.join(data.skill_name(b) for b in blockers)}）。"
                f"这些前置技能不在任何职位的技能要求清单中，且学员自评未达掌握阈值 "
                f"{config.mastery_level_threshold}；按内核规则该缺口不能进入学习路径，"
                f"需研究员人工决定是否补充通识基础或调整图边。"
            ),
            blocking_prerequisites=blocker_details,
            dependency_chains=chains,
        ))

    # ---- 2. 待排集合 V 与锚点映射 ----
    vertex_set: set[str] = set()
    anchors: dict[str, list[str]] = {}
    for gap in pathable_gaps:
        anchor_ids = [gap.skill_id] + sorted(dag.ancestor_closure(gap.skill_id) - set(mastered.keys()))
        for node in anchor_ids:
            vertex_set.add(node)
            anchors.setdefault(node, []).append(gap.skill_id)

    anchor_severity: dict[str, float] = {}
    for node, gids in anchors.items():
        anchor_severity[node] = max(gap_by_id[gid].severity for gid in gids)

    # ---- 3. 带优先级的拓扑调度 ----
    remaining = set(vertex_set)
    placed: list[str] = []
    position: dict[str, int] = {}
    while remaining:
        ready = []
        for node in remaining:
            prereqs = dag.prerequisites(node)
            if all(p in mastered or p in position for p in prereqs):
                ready.append(node)
        if not ready:
            # 理论上不会发生（DAG + 闭包构造）；作为安全网报告为数据/图异常
            raise RuntimeError(f"路径调度在剩余节点 {sorted(remaining)} 上无就绪节点，图可能非 DAG")
        chosen = sorted(
            ready,
            key=lambda v: (-anchor_severity.get(v, 0.0), -len(anchors.get(v, [])), v),
        )[0]
        position[chosen] = len(placed) + 1
        placed.append(chosen)
        remaining.discard(chosen)

    # ---- 4. 显式前置约束校验 ----
    checks = []
    all_ok = True
    for idx, skill_id in enumerate(placed, start=1):
        item_checks = []
        ok = True
        for pre in dag.prerequisites(skill_id):
            if pre in mastered:
                status = "mastered"
                pre_pos = None
            elif pre in position and position[pre] < idx:
                status = "planned_earlier"
                pre_pos = position[pre]
            else:
                status = "unsatisfied"
                pre_pos = position.get(pre)
                ok = False
                all_ok = False
            item_checks.append({"prerequisite": pre, "status": status, "position": pre_pos})
        checks.append({"position": idx, "skill_id": skill_id, "ok": ok, "prereq_checks": item_checks})

    # ---- 5. 组装逐条证据与置信度 ----
    items: list[PathItem] = []
    for idx, skill_id in enumerate(placed, start=1):
        prereq_evidence: list[PrereqEvidence] = []
        mastered_count = 0
        planned_count = 0
        satisfied_count = 0
        for pre in dag.prerequisites(skill_id):
            edge = dag.pair_edges.get((pre, skill_id), [None])[0]
            if pre in mastered:
                status = "mastered"
                level = student.skills.get(pre)
                pos = None
                mastered_count += 1
                satisfied_count += 1
            elif position.get(pre, 0) < idx:
                status = "planned_earlier"
                level = student.skills.get(pre)
                pos = position[pre]
                planned_count += 1
                satisfied_count += 1
            else:
                status = "unsatisfied"
                level = student.skills.get(pre)
                pos = position.get(pre)
            prereq_evidence.append(PrereqEvidence(
                skill_id=pre, skill_name=data.skill_name(pre), status=status,
                self_level=level, position=pos,
                edge_id=edge.id if edge else None, edge_source=edge.source if edge else None,
            ))

        edge = matrix.edge(job_id, skill_id)
        directly_required = edge is not None
        if directly_required:
            demand_evidence = {
                "directly_required_by_target_job": True,
                "edge_id": edge.id,
                "raw_count": edge.raw_count,
                "adjusted_count": matrix.adjusted_count(job_id, skill_id),
                "raw_share": round(matrix.raw_share_of(job_id, skill_id), 8),
                "demand_strength_score": round(matrix.weight_of(job_id, skill_id), 8),
                "demand_percentile": round(matrix.demand_percentile(job_id, skill_id), 6),
                "downweighted": any(d.edge_id == edge.id for d in matrix.downgrades),
                "demand_source": edge.source,
                "note": "需求强度分值=降权后按职位行归一的需求矩阵权重。",
            }
            demand_weight = matrix.weight_of(job_id, skill_id)
            demand_pct = matrix.demand_percentile(job_id, skill_id)
            raw_count = edge.raw_count
        else:
            demand_evidence = {
                "directly_required_by_target_job": False,
                "edge_id": None,
                "raw_count": 0,
                "adjusted_count": 0.0,
                "raw_share": 0.0,
                "demand_strength_score": 0.0,
                "demand_percentile": 0.0,
                "downweighted": False,
                "demand_source": None,
                "note": "该技能不是目标职位需求边，因是某目标缺口的前置技能而进入路径；"
                        "其推荐由前置依赖证据支持，目标职位需求强度分值记 0。",
            }
            demand_weight = 0.0
            demand_pct = 0.0
            raw_count = 0

        hist_ev = history_evidence.get(skill_id) or SkillHistoryEvidence(skill_id=skill_id,
                                                                        saturation_k=config.history_saturation_k)
        gap = gap_by_id.get(skill_id)
        confidence = evaluate_confidence(
            skill_id=skill_id, config=config, threshold=threshold,
            prereq_total=len(prereq_evidence), prereq_satisfied=satisfied_count,
            prereq_mastered=mastered_count, prereq_planned=planned_count,
            history_evidence=hist_ev, demand_weight=demand_weight,
            demand_percentile=demand_pct, directly_required=directly_required,
            raw_count=raw_count,
        )
        category = next((s.category for s in data.skills if s.id == skill_id), "")
        items.append(PathItem(
            position=idx, skill_id=skill_id, skill_name=data.skill_name(skill_id),
            category=category, is_target_gap=gap is not None,
            gap_rank=gap.rank if gap else None,
            anchor_gap_ids=sorted(anchors.get(skill_id, [])),
            anchor_severity=anchor_severity.get(skill_id, gap.severity if gap else 0.0),
            prereq_evidence=prereq_evidence, prereq_total=len(prereq_evidence),
            prereq_satisfied=satisfied_count, prereq_mastered_count=mastered_count,
            prereq_planned_count=planned_count, demand_evidence=demand_evidence,
            history_evidence=hist_ev.to_dict(), confidence=confidence,
            constraint_ok=checks[idx - 1]["ok"] if checks else True,
        ))

    verification = {
        "all_path_constraints_satisfied": all_ok and all(item.constraint_ok for item in items),
        "rule": "路径中任一技能的全部直接前置必须已掌握（自评>=阈值）或出现在更早位置",
        "per_position": checks,
        "blocked_gap_count": len(blocked),
        "pathable_gap_count": len(pathable_gaps),
    }

    return PathPlan(
        job_id=job_id, student_id=student.student_id, confidence_threshold=threshold,
        sequence=placed, items=items, blocked_gaps=sorted(blocked, key=lambda b: -b.severity),
        constraint_verification=verification,
    )
