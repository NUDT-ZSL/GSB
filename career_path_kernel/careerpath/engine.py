"""内核门面：把样本材料串成一次完整分析，并提供结果序列化。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import database as db
from .demand import build_demand_matrix
from .errors import UnknownJobError, UnknownSkillError
from .gaps import assess_gaps
from .graph import build_graph
from .history import build_history_evidence
from .model import SnapshotData, Student, load_snapshot, load_student, parse_student_spec
from .planner import build_path_plan


@dataclass
class AnalysisResult:
    data: SnapshotData
    student: Student
    job_id: str
    threshold: float
    graph_report: object
    matrix: object
    gap_report: object
    history_evidence: dict
    plan: object

    def to_dict(self) -> dict:
        return {
            "ok": True,
            "analysis": {
                "snapshot_id": self.data.config.snapshot_id,
                "version_label": self.data.config.version_label,
                "student": {
                    "student_id": self.student.student_id,
                    "name": self.student.name,
                    "skills": dict(self.student.skills),
                    "intake_note": self.student.intake_note,
                },
                "job_id": self.job_id,
                "job_name": self.data.job_name(self.job_id),
                "confidence_threshold": self.threshold,
                "config": self.data.config.__dict__,
                "graph": self.graph_report.to_dict(),
                "demand_matrix": self.matrix.to_dict(),
                "gaps": self.gap_report.to_dict(),
                "history_evidence": {
                    sid: ev.to_dict() for sid, ev in sorted(self.history_evidence.items())
                },
                "path": self.plan.to_dict(),
            },
        }


def validate_student_against_snapshot(data: SnapshotData, student: Student) -> None:
    known = set(data.skill_ids)
    unknown = [sid for sid in student.skill_ids if sid not in known]
    if unknown:
        raise UnknownSkillError(
            f"学员技能清单中存在技能关联图里没有的技能：{', '.join(unknown)}",
            {"unknown_skills": unknown, "student_id": student.student_id,
             "known_skill_count": len(known)},
        )


def analyze_snapshot(
    data: SnapshotData,
    student: Student,
    job_id: str,
    threshold: float | None = None,
) -> AnalysisResult:
    """对一个快照 + 学员 + 目标职位执行完整分析；异常输入抛 KernelError 子类。"""
    if job_id not in data.job_ids:
        raise UnknownJobError(
            f"未知职位标识：{job_id}",
            {"job_id": job_id, "known_jobs": data.job_ids},
        )
    validate_student_against_snapshot(data, student)

    if threshold is None:
        threshold = float(data.config.confidence_threshold_default)
    if not (0.0 <= threshold <= 1.0):
        from .errors import DataInvalidError
        raise DataInvalidError(f"置信度阈值必须在 0..1 之间，实际 {threshold}")

    graph_report = build_graph(data.skill_ids, data.dep_edges, data.config)
    matrix = build_demand_matrix(data)
    gap_report = assess_gaps(data, matrix, graph_report.dag, student, job_id, data.config)
    history_evidence = build_history_evidence(data, job_id, data.config)
    plan = build_path_plan(
        data, matrix, graph_report, gap_report, history_evidence, student,
        job_id, data.config, float(threshold),
    )
    return AnalysisResult(
        data=data, student=student, job_id=job_id, threshold=float(threshold),
        graph_report=graph_report, matrix=matrix, gap_report=gap_report,
        history_evidence=history_evidence, plan=plan,
    )


class Kernel:
    """研究员使用的本地内核门面：样本目录 → SQLite 快照 → 分析/对比。"""

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = str(db_path) if db_path else None

    def import_samples(self, samples_dir: str | Path) -> dict:
        if self.db_path is None:
            raise ValueError("Kernel 未配置 db_path")
        data = load_snapshot(samples_dir)
        return db.import_snapshot(self.db_path, data)

    def load_data(self, samples_dir: str | Path | None = None,
                  seq: int | None = None, snapshot_id: str | None = None) -> SnapshotData:
        if samples_dir is not None:
            return load_snapshot(samples_dir)
        if self.db_path is None:
            raise ValueError("Kernel 未配置 db_path，且未提供 samples_dir")
        return db.load_snapshot_from_db(self.db_path, seq=seq, snapshot_id=snapshot_id)

    def analyze(
        self,
        *,
        job_id: str,
        student: Student | None = None,
        student_file: str | Path | None = None,
        student_spec: str | None = None,
        samples_dir: str | Path | None = None,
        seq: int | None = None,
        snapshot_id: str | None = None,
        threshold: float | None = None,
        import_first: bool = False,
    ) -> AnalysisResult:
        if import_first and samples_dir is not None and self.db_path is not None:
            self.import_samples(samples_dir)
        data = self.load_data(samples_dir=samples_dir, seq=seq, snapshot_id=snapshot_id)
        if student is None:
            if student_file is not None:
                student = load_student(student_file, data)
            elif student_spec is not None:
                student = parse_student_spec(student_spec, data)
            else:
                raise ValueError("必须提供 student / student_file / student_spec 之一")
        return analyze_snapshot(data, student, job_id, threshold)

    def snapshots(self) -> list[dict]:
        if self.db_path is None:
            return []
        return db.list_snapshots(self.db_path)
