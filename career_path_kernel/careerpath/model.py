"""样本材料的数据结构、JSON 解析与引用完整性校验。

样本目录固定包含：
    config.json             可配置参数
    skills.json             技能目录
    jobs.json               职位目录
    dependency_edges.json   技能前置依赖边（含边来源）
    demand_edges.json       职位-技能需求边（含需求强度原始计数）
    job_requirements.json   每个职位的技能要求清单（含要求熟练度）
    history_cases.json      往期学员技能集合与最终匹配职位
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config
from .errors import DataInvalidError, UnknownSkillError


@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    category: str = ""
    description: str = ""


@dataclass(frozen=True)
class Job:
    id: str
    name: str
    family: str = ""
    description: str = ""


@dataclass(frozen=True)
class DepEdge:
    id: str
    prerequisite: str
    successor: str
    source: str
    note: str = ""
    locked: bool = False


@dataclass(frozen=True)
class DemandEdge:
    id: str
    job: str
    skill: str
    raw_count: int
    source: str = ""
    note: str = ""


@dataclass(frozen=True)
class Requirement:
    job: str
    skill: str
    required_level: int
    source: str = ""
    note: str = ""


@dataclass(frozen=True)
class HistoryCase:
    case_id: str
    matched_job: str
    matched_at: str
    outcome: str
    skills: dict[str, int]
    note: str = ""


@dataclass(frozen=True)
class Student:
    student_id: str
    name: str
    skills: dict[str, int]
    intake_note: str = ""

    @property
    def skill_ids(self) -> tuple[str, ...]:
        return tuple(self.skills.keys())


@dataclass
class SnapshotData:
    """一个版本快照的全部材料；可整体序列化为快照载荷。"""

    samples_dir: str
    config: Config
    skills: list[Skill] = field(default_factory=list)
    jobs: list[Job] = field(default_factory=list)
    dep_edges: list[DepEdge] = field(default_factory=list)
    demand_edges: list[DemandEdge] = field(default_factory=list)
    requirements: list[Requirement] = field(default_factory=list)
    cases: list[HistoryCase] = field(default_factory=list)

    @property
    def skill_ids(self) -> list[str]:
        return [s.id for s in self.skills]

    @property
    def job_ids(self) -> list[str]:
        return [j.id for j in self.jobs]

    def skill_name(self, skill_id: str) -> str:
        for skill in self.skills:
            if skill.id == skill_id:
                return skill.name
        return skill_id

    def job_name(self, job_id: str) -> str:
        for job in self.jobs:
            if job.id == job_id:
                return job.name
        return job_id

    def required_skills(self, job_id: str) -> list[str]:
        return [r.skill for r in self.requirements if r.job == job_id]

    def all_required_skill_ids(self) -> set[str]:
        return {r.skill for r in self.requirements}

    def to_payload(self) -> dict[str, Any]:
        """快照整体载荷（用于 version_snapshots 与跨版本对比）。"""
        return {
            "config": self.config.__dict__,
            "skills": [s.__dict__ for s in self.skills],
            "jobs": [j.__dict__ for j in self.jobs],
            "dependency_edges": [e.__dict__ for e in self.dep_edges],
            "demand_edges": [e.__dict__ for e in self.demand_edges],
            "job_requirements": [r.__dict__ for r in self.requirements],
            "history_cases": [
                {"case_id": c.case_id, "matched_job": c.matched_job, "matched_at": c.matched_at,
                 "outcome": c.outcome, "skills": dict(c.skills), "note": c.note}
                for c in self.cases
            ],
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any], samples_dir: str = "<snapshot>") -> "SnapshotData":
        config = Config(**{k: v for k, v in payload["config"].items() if k in Config.__dataclass_fields__})  # type: ignore[attr-defined]
        return cls(
            samples_dir=samples_dir,
            config=config,
            skills=[Skill(**s) for s in payload["skills"]],
            jobs=[Job(**j) for j in payload["jobs"]],
            dep_edges=[DepEdge(**e) for e in payload["dependency_edges"]],
            demand_edges=[DemandEdge(**e) for e in payload["demand_edges"]],
            requirements=[Requirement(**r) for r in payload["job_requirements"]],
            cases=[HistoryCase(skills=dict(c.pop("skills")), **c) for c in payload["history_cases"]],
        )


def _read_json(path: Path, what: str) -> Any:
    if not path.exists():
        raise DataInvalidError(
            f"样本文件缺失：{what}（{path}）",
            {"file": str(path), "dataset": what},
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DataInvalidError(
            f"样本 JSON 解析失败：{what}（{path}）第 {exc.lineno} 行：{exc.msg}",
            {"file": str(path), "line": exc.lineno},
        ) from exc


def _require_list(raw: dict, key: str, what: str, path: Path) -> list:
    if key not in raw or not isinstance(raw[key], list):
        raise DataInvalidError(
            f"样本文件 {path.name} 缺少数组字段 `{key}`（{what}）",
            {"file": str(path), "field": key},
        )
    return raw[key]


def load_snapshot(samples_dir: str | Path) -> SnapshotData:
    """解析并校验一个完整样本快照目录；任何引用完整性问题都抛 DataInvalidError。"""
    root = Path(samples_dir)
    if not root.is_dir():
        raise DataInvalidError(f"样本目录不存在或不是目录：{root}", {"samples_dir": str(root)})

    config = Config.load(root)
    config.validate_weights()

    skills_raw = _read_json(root / "skills.json", "技能目录")
    jobs_raw = _read_json(root / "jobs.json", "职位目录")
    deps_raw = _read_json(root / "dependency_edges.json", "依赖边")
    demand_raw = _read_json(root / "demand_edges.json", "需求边")
    req_raw = _read_json(root / "job_requirements.json", "职位要求清单")
    cases_raw = _read_json(root / "history_cases.json", "历史匹配记录")

    skill_rows = _require_list(skills_raw, "skills", "技能", root / "skills.json")
    job_rows = _require_list(jobs_raw, "jobs", "职位", root / "jobs.json")
    dep_rows = _require_list(deps_raw, "edges", "依赖边", root / "dependency_edges.json")
    demand_rows = _require_list(demand_raw, "edges", "需求边", root / "demand_edges.json")
    req_rows = _require_list(req_raw, "requirements", "要求清单", root / "job_requirements.json")
    case_rows = _require_list(cases_raw, "cases", "历史案例", root / "history_cases.json")

    errors: list[str] = []

    skills: list[Skill] = []
    skill_ids: set[str] = set()
    for i, row in enumerate(skill_rows):
        sid = str(row.get("id", "")).strip()
        if not sid:
            errors.append(f"skills.json[{i}] 缺少 id")
            continue
        if sid in skill_ids:
            errors.append(f"skills.json 技能 id 重复：{sid}")
        skill_ids.add(sid)
        skills.append(Skill(
            id=sid, name=str(row.get("name", sid)), category=str(row.get("category", "")),
            description=str(row.get("description", "")),
        ))

    jobs: list[Job] = []
    job_ids: set[str] = set()
    for i, row in enumerate(job_rows):
        jid = str(row.get("id", "")).strip()
        if not jid:
            errors.append(f"jobs.json[{i}] 缺少 id")
            continue
        if jid in job_ids:
            errors.append(f"jobs.json 职位 id 重复：{jid}")
        job_ids.add(jid)
        jobs.append(Job(
            id=jid, name=str(row.get("name", jid)), family=str(row.get("family", "")),
            description=str(row.get("description", "")),
        ))

    dep_edges: list[DepEdge] = []
    dep_ids: set[str] = set()
    for i, row in enumerate(dep_rows):
        eid = str(row.get("id", "")).strip() or f"DE-AUTO-{i + 1}"
        pre = str(row.get("prerequisite", "")).strip()
        suc = str(row.get("successor", "")).strip()
        source = str(row.get("source", "")).strip()
        if eid in dep_ids:
            errors.append(f"dependency_edges.json 边 id 重复：{eid}")
        dep_ids.add(eid)
        if not pre or not suc:
            errors.append(f"dependency_edges.json[{i}] {eid} 缺少 prerequisite/successor")
        if pre and pre not in skill_ids:
            errors.append(f"依赖边 {eid} 的前置技能 {pre} 不在技能目录中")
        if suc and suc not in skill_ids:
            errors.append(f"依赖边 {eid} 的后继技能 {suc} 不在技能目录中")
        if not source:
            errors.append(f"依赖边 {eid} 缺少边来源 source")
        dep_edges.append(DepEdge(id=eid, prerequisite=pre, successor=suc, source=source,
                                 note=str(row.get("note", "")),
                                 locked=bool(row.get("locked", False)) or row.get("breakable") is False))

    demand_edges: list[DemandEdge] = []
    demand_ids: set[str] = set()
    demand_pairs: set[tuple[str, str]] = set()
    for i, row in enumerate(demand_rows):
        eid = str(row.get("id", "")).strip() or f"QE-AUTO-{i + 1}"
        job = str(row.get("job", "")).strip()
        skill = str(row.get("skill", "")).strip()
        raw = row.get("raw_count")
        if eid in demand_ids:
            errors.append(f"demand_edges.json 边 id 重复：{eid}")
        demand_ids.add(eid)
        if job not in job_ids:
            errors.append(f"需求边 {eid} 的职位 {job} 不在职位目录中")
        if skill not in skill_ids:
            errors.append(f"需求边 {eid} 的技能 {skill} 不在技能目录中")
        if not isinstance(raw, int) or isinstance(raw, bool) or raw < 0:
            errors.append(f"需求边 {eid} 的 raw_count 必须是非负整数，实际为 {raw!r}")
        pair = (job, skill)
        if pair in demand_pairs:
            errors.append(f"需求边存在重复 (job, skill)：{job}/{skill}")
        demand_pairs.add(pair)
        demand_edges.append(DemandEdge(
            id=eid, job=job, skill=skill, raw_count=int(raw) if isinstance(raw, int) else -1,
            source=str(row.get("source", "")), note=str(row.get("note", "")),
        ))

    requirements: list[Requirement] = []
    req_pairs: set[tuple[str, str]] = set()
    for i, row in enumerate(req_rows):
        job = str(row.get("job", "")).strip()
        skill = str(row.get("skill", "")).strip()
        level = row.get("required_level", 0)
        if job not in job_ids:
            errors.append(f"job_requirements.json[{i}] 职位 {job} 不在职位目录中")
        if skill not in skill_ids:
            errors.append(f"job_requirements.json[{i}] 技能 {skill} 不在技能目录中")
        if not isinstance(level, int) or isinstance(level, bool) or not (0 <= level <= 5):
            errors.append(f"要求清单 {job}/{skill} 的 required_level 必须在 0..5，实际 {level!r}")
        pair = (job, skill)
        if pair in req_pairs:
            errors.append(f"职位要求清单存在重复 (job, skill)：{job}/{skill}")
        req_pairs.add(pair)
        requirements.append(Requirement(
            job=job, skill=skill, required_level=int(level) if isinstance(level, int) else 0,
            source=str(row.get("source", "")), note=str(row.get("note", "")),
        ))

    # 需求边与职位要求清单按 (job, skill) 一一对应
    if demand_pairs != req_pairs:
        missing_demand = sorted(req_pairs - demand_pairs)
        missing_req = sorted(demand_pairs - req_pairs)
        for job, skill in missing_demand:
            errors.append(f"要求清单 {job}/{skill} 缺少对应的需求强度边")
        for job, skill in missing_req:
            errors.append(f"需求边 {job}/{skill} 缺少职位要求清单条目")

    cases: list[HistoryCase] = []
    case_ids: set[str] = set()
    for i, row in enumerate(case_rows):
        cid = str(row.get("case_id", "")).strip()
        job = str(row.get("matched_job", "")).strip()
        if not cid:
            errors.append(f"history_cases.json[{i}] 缺少 case_id")
            continue
        if cid in case_ids:
            errors.append(f"历史案例 id 重复：{cid}")
        case_ids.add(cid)
        if job not in job_ids:
            errors.append(f"历史案例 {cid} 的匹配职位 {job} 不在职位目录中")
        raw_skills = row.get("skills", {})
        if not isinstance(raw_skills, dict):
            errors.append(f"历史案例 {cid} 的 skills 必须是对象")
            raw_skills = {}
        skills_map: dict[str, int] = {}
        for sid, level in raw_skills.items():
            if sid not in skill_ids:
                errors.append(f"历史案例 {cid} 包含图中不存在的技能 {sid}")
            if not isinstance(level, int) or isinstance(level, bool) or not (0 <= level <= 5):
                errors.append(f"历史案例 {cid} 的技能 {sid} 熟练度必须在 0..5，实际 {level!r}")
            skills_map[str(sid)] = int(level) if isinstance(level, int) else 0
        cases.append(HistoryCase(
            case_id=cid, matched_job=job, matched_at=str(row.get("matched_at", "")),
            outcome=str(row.get("outcome", "")), skills=skills_map, note=str(row.get("note", "")),
        ))

    if errors:
        raise DataInvalidError(
            f"样本快照校验失败，共 {len(errors)} 个问题；未导入任何数据。",
            {"samples_dir": str(root), "validation_errors": errors},
        )

    return SnapshotData(
        samples_dir=str(root), config=config, skills=skills, jobs=jobs,
        dep_edges=dep_edges, demand_edges=demand_edges, requirements=requirements, cases=cases,
    )


def load_student(path: str | Path, snapshot: SnapshotData | None = None) -> Student:
    """解析学员技能清单；若给出 snapshot 则校验技能均在图中（否则 UnknownSkillError）。"""
    path = Path(path)
    raw = _read_json(path, "学员技能清单")
    if not isinstance(raw, dict) or not isinstance(raw.get("skills"), list):
        raise DataInvalidError(f"学员文件 {path} 必须包含 skills 数组", {"file": str(path)})
    skills_map: dict[str, int] = {}
    for i, row in enumerate(raw["skills"]):
        if not isinstance(row, dict):
            raise DataInvalidError(f"学员文件 skills[{i}] 必须是对象", {"file": str(path)})
        sid = str(row.get("skill_id", "")).strip()
        level = row.get("self_level")
        if not sid:
            raise DataInvalidError(f"学员文件 skills[{i}] 缺少 skill_id", {"file": str(path)})
        if not isinstance(level, int) or isinstance(level, bool) or not (0 <= level <= 5):
            raise DataInvalidError(
                f"学员技能 {sid} 的自评熟练度 self_level 必须在 0..5，实际 {level!r}",
                {"file": str(path), "skill_id": sid},
            )
        skills_map[sid] = int(level)
    student = Student(
        student_id=str(raw.get("student_id", "STU-UNKNOWN")),
        name=str(raw.get("name", "")),
        skills=skills_map,
        intake_note=str(raw.get("intake_note", "")),
    )
    if snapshot is not None:
        known = set(snapshot.skill_ids)
        unknown = [sid for sid in student.skill_ids if sid not in known]
        if unknown:
            raise UnknownSkillError(
                f"学员技能清单中存在技能关联图里没有的技能：{', '.join(unknown)}",
                {"unknown_skills": unknown, "student_id": student.student_id},
            )
    return student


def parse_student_spec(spec: str, snapshot: SnapshotData) -> Student:
    """解析命令行内联学员清单，格式 `S_PY:4,S_SQL:2`；同样校验技能在图中。"""
    skills_map: dict[str, int] = {}
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            raise DataInvalidError(
                f"内联学员技能格式应为 `技能ID:熟练度(0-5)`，收到 {chunk!r}",
                {"spec": spec},
            )
        sid, _, level_text = chunk.rpartition(":")
        sid = sid.strip()
        try:
            level = int(level_text.strip())
        except ValueError as exc:
            raise DataInvalidError(f"技能 {sid} 的熟练度不是整数：{level_text!r}") from exc
        if not (0 <= level <= 5):
            raise DataInvalidError(f"技能 {sid} 的熟练度必须在 0..5，实际 {level}")
        skills_map[sid] = level
    student = Student(student_id="STU-CLI", name="命令行学员", skills=skills_map)
    unknown = [sid for sid in student.skill_ids if sid not in set(snapshot.skill_ids)]
    if unknown:
        raise UnknownSkillError(
            f"学员技能清单中存在技能关联图里没有的技能：{', '.join(unknown)}",
            {"unknown_skills": unknown, "student_id": student.student_id},
        )
    return student
