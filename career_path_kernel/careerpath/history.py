"""历史匹配记录 → 推荐技能的证据采纳。

采纳规则（对目标职位 ``job_id`` 与技能 ``skill_id``）：
- ``same_job``：案例最终匹配职位就是目标职位，且该往期学员技能集合包含该技能——
  最强证据，说明“具备该技能的学员确实匹配到了目标职位”。
- ``cross_job``：案例匹配的是其他职位，但该其他职位的正式要求清单包含该技能，
  且学员具备该技能——跨职位旁证（受 ``config.include_cross_job_cases`` 开关控制）。

每个技能显式输出采纳的案例标识列表；没有任何案例时 ``adopted_cases=[]`` 且
``has_history_evidence=False``（输出“无历史证据”标记，而不是省略字段）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .model import SnapshotData


@dataclass
class CaseEvidence:
    case_id: str
    tier: str  # same_job | cross_job
    matched_job: str
    matched_job_name: str
    case_skill_level: int | None
    matched_at: str
    outcome: str
    note: str

    def to_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "tier": self.tier,
            "tier_label": "同职位案例" if self.tier == "same_job" else "跨职位旁证",
            "matched_job": self.matched_job,
            "matched_job_name": self.matched_job_name,
            "case_skill_level": self.case_skill_level,
            "matched_at": self.matched_at,
            "outcome": self.outcome,
            "note": self.note,
        }


@dataclass
class SkillHistoryEvidence:
    skill_id: str
    adopted_cases: list[CaseEvidence] = field(default_factory=list)
    same_job_count: int = 0
    cross_job_count: int = 0
    history_score: float = 0.0
    saturation_k: int = 3

    @property
    def has_history_evidence(self) -> bool:
        return bool(self.adopted_cases)

    @property
    def case_ids(self) -> list[str]:
        return [c.case_id for c in self.adopted_cases]

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "has_history_evidence": self.has_history_evidence,
            "history_evidence_status": "有历史案例支持" if self.has_history_evidence else "无历史证据",
            "adopted_case_ids": self.case_ids,
            "adopted_cases": [c.to_dict() for c in self.adopted_cases],
            "same_job_case_count": self.same_job_count,
            "cross_job_case_count": self.cross_job_count,
            "adopted_case_count": len(self.adopted_cases),
            "history_saturation_k": self.saturation_k,
            "history_score": round(self.history_score, 8),
        }


def build_history_evidence(data: SnapshotData, job_id: str, config: Config,
                           skill_ids: list[str] | None = None) -> dict[str, SkillHistoryEvidence]:
    """为（默认全部）技能构建历史证据索引。"""
    target_skills = set(skill_ids) if skill_ids is not None else set(data.skill_ids)
    evidence: dict[str, SkillHistoryEvidence] = {
        sid: SkillHistoryEvidence(skill_id=sid, saturation_k=config.history_saturation_k)
        for sid in target_skills
    }
    required_by_job: dict[str, set[str]] = {
        j.id: set(data.required_skills(j.id)) for j in data.jobs
    }

    for case in sorted(data.cases, key=lambda c: c.case_id):
        for skill_id, level in case.skills.items():
            if skill_id not in evidence:
                continue
            tier: str | None = None
            if case.matched_job == job_id:
                tier = "same_job"
            elif (config.include_cross_job_cases
                  and skill_id in required_by_job.get(case.matched_job, set())):
                tier = "cross_job"
            if tier is None:
                continue
            evidence[skill_id].adopted_cases.append(CaseEvidence(
                case_id=case.case_id, tier=tier, matched_job=case.matched_job,
                matched_job_name=data.job_name(case.matched_job),
                case_skill_level=level, matched_at=case.matched_at,
                outcome=case.outcome, note=case.note,
            ))

    for ev in evidence.values():
        ev.adopted_cases.sort(key=lambda c: (c.tier != "same_job", c.case_id))
        ev.same_job_count = sum(1 for c in ev.adopted_cases if c.tier == "same_job")
        ev.cross_job_count = sum(1 for c in ev.adopted_cases if c.tier == "cross_job")
        k = max(1, config.history_saturation_k)
        ev.history_score = min(1.0, len(ev.adopted_cases) / k)
    return evidence
