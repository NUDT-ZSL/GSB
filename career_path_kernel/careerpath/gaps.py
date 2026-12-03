"""缺口识别与严重度排序。

严重度由三个可核对的构成项加权决定（权重在 config.severity_weights，和为 1）：

    severity = w_demand * demand_weight                       # 目标职位需求权重（降权后行归一）
             + w_prof  * (1 - proficiency_ceiling)            # 自评熟练度上限折算的缺口空间
             + w_pre   * min(unmet_prereq_count, cap) / cap  # 未满足前置数量压力

其中 ``proficiency_ceiling = self_level / proficiency_scale_max``；学员未登记该技能时为 0。
掌握判定：自评 ``self_level >= mastery_level_threshold`` 才计入“已掌握”；
低于阈值的登记技能仍算缺口，但用自评上限降低严重度。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .demand import DemandMatrix
from .graph import DependencyGraph
from .model import SnapshotData, Student


@dataclass
class PrereqStatus:
    skill_id: str
    skill_name: str
    status: str  # mastered | partial_self_rating | not_mastered
    self_level: int | None
    required_by_any_job: bool

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "status": self.status,
            "self_level": self.self_level,
            "required_by_any_job": self.required_by_any_job,
        }


@dataclass
class GapAssessment:
    rank: int
    skill_id: str
    skill_name: str
    severity: float
    demand_weight: float
    demand_contribution: float
    raw_count: int
    downweighted: bool
    demand_percentile: float
    self_level: int | None
    proficiency_ceiling: float
    proficiency_gap: float
    proficiency_contribution: float
    unmet_prereq_count: int
    prereq_pressure: float
    prereq_contribution: float
    prereq_cap: int = 4
    unmet_prereqs: list[PrereqStatus] = field(default_factory=list)

    def components(self) -> dict:
        return {
            "demand_weight": round(self.demand_weight, 8),
            "demand_contribution": round(self.demand_contribution, 8),
            "proficiency_ceiling": round(self.proficiency_ceiling, 8),
            "proficiency_gap": round(self.proficiency_gap, 8),
            "proficiency_contribution": round(self.proficiency_contribution, 8),
            "unmet_prereq_count": self.unmet_prereq_count,
            "prereq_cap": self.prereq_cap,
            "prereq_pressure": round(self.prereq_pressure, 8),
            "prereq_contribution": round(self.prereq_contribution, 8),
        }

    def to_dict(self) -> dict:
        return {
            "rank": self.rank,
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "severity": round(self.severity, 8),
            "components": self.components(),
            "raw_count": self.raw_count,
            "downweighted": self.downweighted,
            "demand_percentile": round(self.demand_percentile, 6),
            "self_level": self.self_level,
            "unmet_prereqs": [p.to_dict() for p in self.unmet_prereqs],
        }


@dataclass
class CoveredSkill:
    skill_id: str
    skill_name: str
    self_level: int
    required_level: int

    def to_dict(self) -> dict:
        return {
            "skill_id": self.skill_id,
            "skill_name": self.skill_name,
            "self_level": self.self_level,
            "required_level": self.required_level,
            "mastered": True,
        }


@dataclass
class GapReport:
    job_id: str
    job_name: str
    student_id: str
    mastery_threshold: int
    mastered: dict[str, int]
    required_skills: list[str]
    covered: list[CoveredSkill]
    gaps: list[GapAssessment]
    severity_weights: dict

    def gap_by_id(self, skill_id: str) -> GapAssessment | None:
        for gap in self.gaps:
            if gap.skill_id == skill_id:
                return gap
        return None

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "job_name": self.job_name,
            "student_id": self.student_id,
            "mastery_level_threshold": self.mastery_threshold,
            "mastered_skills": dict(self.mastered),
            "required_skills": list(self.required_skills),
            "covered": [c.to_dict() for c in self.covered],
            "gap_count": len(self.gaps),
            "severity_weights": dict(self.severity_weights),
            "gaps": [g.to_dict() for g in self.gaps],
        }


def mastered_map(student: Student, config: Config) -> dict[str, int]:
    return {sid: level for sid, level in student.skills.items()
            if level >= config.mastery_level_threshold}


def assess_gaps(data: SnapshotData, matrix: DemandMatrix, dag: DependencyGraph,
                student: Student, job_id: str, config: Config) -> GapReport:
    config.validate_weights()
    if job_id not in data.job_ids:
        from .errors import UnknownJobError
        raise UnknownJobError(
            f"未知职位标识：{job_id}",
            {"job_id": job_id, "known_jobs": data.job_ids},
        )

    mastered = mastered_map(student, config)
    requirement_levels = {r.skill: r.required_level
                          for r in data.requirements if r.job == job_id}
    required = data.required_skills(job_id)
    universe = data.all_required_skill_ids()

    covered: list[CoveredSkill] = []
    gap_ids: list[str] = []
    for skill_id in required:
        level = student.skills.get(skill_id)
        if level is not None and level >= config.mastery_level_threshold:
            covered.append(CoveredSkill(
                skill_id=skill_id, skill_name=data.skill_name(skill_id),
                self_level=level, required_level=requirement_levels.get(skill_id, 0),
            ))
        else:
            gap_ids.append(skill_id)

    w_demand = float(config.severity_weights["demand"])
    w_prof = float(config.severity_weights["proficiency_gap"])
    w_pre = float(config.severity_weights["prereq_pressure"])

    gaps: list[GapAssessment] = []
    for skill_id in gap_ids:
        weight = matrix.weight_of(job_id, skill_id)
        raw_count = matrix.raw_count(job_id, skill_id)
        edge = matrix.edge(job_id, skill_id)
        downweighted = bool(edge and any(d.edge_id == edge.id for d in matrix.downgrades))
        percentile = matrix.demand_percentile(job_id, skill_id)

        self_level = student.skills.get(skill_id)
        ceiling = (self_level / config.proficiency_scale_max) if self_level is not None else 0.0
        proficiency_gap = 1.0 - ceiling

        ancestors = dag.ancestor_closure(skill_id)
        unmet: list[PrereqStatus] = []
        for pre in sorted(ancestors):
            pre_level = student.skills.get(pre)
            if pre in mastered:
                status = "mastered"
            elif pre_level is not None:
                status = "partial_self_rating"
            else:
                status = "not_mastered"
            if status != "mastered":
                unmet.append(PrereqStatus(
                    skill_id=pre, skill_name=data.skill_name(pre), status=status,
                    self_level=pre_level, required_by_any_job=pre in universe,
                ))
        u = len(unmet)
        pressure = min(u, config.prereq_cap) / config.prereq_cap if config.prereq_cap > 0 else 0.0

        demand_contrib = w_demand * weight
        prof_contrib = w_prof * proficiency_gap
        pre_contrib = w_pre * pressure
        severity = demand_contrib + prof_contrib + pre_contrib

        gaps.append(GapAssessment(
            rank=0, skill_id=skill_id, skill_name=data.skill_name(skill_id),
            severity=severity, demand_weight=weight, demand_contribution=demand_contrib,
            raw_count=raw_count, downweighted=downweighted, demand_percentile=percentile,
            self_level=self_level, proficiency_ceiling=ceiling, proficiency_gap=proficiency_gap,
            proficiency_contribution=prof_contrib, unmet_prereq_count=u,
            prereq_pressure=pressure, prereq_contribution=pre_contrib, unmet_prereqs=unmet,
            prereq_cap=config.prereq_cap,
        ))

    gaps.sort(key=lambda g: (-g.severity, g.skill_id))
    for idx, gap in enumerate(gaps, start=1):
        gap.rank = idx

    return GapReport(
        job_id=job_id, job_name=data.job_name(job_id), student_id=student.student_id,
        mastery_threshold=config.mastery_level_threshold, mastered=mastered,
        required_skills=required, covered=covered, gaps=gaps,
        severity_weights=dict(config.severity_weights),
    )
