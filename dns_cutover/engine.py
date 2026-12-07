"""裁决内核编排：同一工程可反复运行，输出全部结论与审计依据。"""

from __future__ import annotations

import hashlib
import json

from .baseline import build_baseline_comparison
from .drain import build_drain_plan
from .models import validate_project
from .resolution import build_resolution_map, cache_descriptors
from .simulator import simulate


def project_fingerprint(project: dict) -> str:
    payload = json.dumps(project, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def run_project(project: dict) -> dict:
    """对单个工程执行完整裁决；纯计算，重复运行得到逐字段一致结果。"""
    validate_project(project)
    resolution_map = build_resolution_map(project)
    cache_rows = cache_descriptors(project, resolution_map)

    cutover = simulate(project, mode="cutover", cache_rows=cache_rows)
    baseline = simulate(project, mode="baseline", cache_rows=cache_rows)
    drain = build_drain_plan(project, cutover, cache_rows)
    comparison = build_baseline_comparison(project, cutover, baseline)

    summary = {
        "terminals_total": len(project["terminals"]),
        "terminals_flagged": sum(1 for row in resolution_map if row["flag"] != "ok"),
        "requests_total": len(project["requests"]),
        "decision_counts": {},
        "stranded_connections": len(drain["stranded"]),
        "rollback_triggered": drain["rollback"]["trigger_rollback"],
        "first_divergence": comparison["first_divergence"],
    }
    for decision in cutover.decisions:
        summary["decision_counts"][decision["decision"]] = (
            summary["decision_counts"].get(decision["decision"], 0) + 1
        )

    return {
        "project_id": project["project_id"],
        "project_fingerprint": project_fingerprint(project),
        "resolution_map": resolution_map,
        "requests_decisions": cutover.decisions,
        "lifecycle_events": cutover.lifecycle_events,
        "baseline_decisions": baseline.decisions,
        "drain_plan": drain,
        "baseline_comparison": comparison,
        "summary": summary,
    }
