"""无状态服务辅助：工程提交、推演触发与结果切片查询。"""

from __future__ import annotations

import uuid

from .engine import run_project
from .generator import generate_project
from .storage import AuditStore


def create_sample_project(seed: int = 42, params: dict | None = None) -> dict:
    return generate_project(seed=seed, params=params)


def submit_and_run(store: AuditStore, project: dict, run_id: str | None = None) -> dict:
    result = run_project(project)
    run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
    store.upsert_project(project, result["project_fingerprint"])
    store.save_run(run_id, result)
    return {"run_id": run_id, "result": result}


def slice_run(result: dict, section: str | None = None) -> dict:
    sections = {
        "resolution": {"resolution_map": result["resolution_map"]},
        "decisions": {"requests_decisions": result["requests_decisions"]},
        "drain": {"drain_plan": result["drain_plan"]},
        "stranded": {"stranded": result["drain_plan"]["stranded"]},
        "rollback": {"rollback": result["drain_plan"]["rollback"]},
        "baseline": {"baseline_comparison": result["baseline_comparison"]},
        "lifecycle": {"lifecycle_events": result["lifecycle_events"]},
        "summary": {"summary": result["summary"]},
    }
    if section is None:
        return result
    if section not in sections:
        raise KeyError(f"未知结果区段: {section}")
    return sections[section]
