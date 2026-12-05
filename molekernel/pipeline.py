"""端到端编排：校验、驻留核算、装载模拟、路由与记录落盘。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .jsonio import write_json
from .records import RecordStore, utc_now
from .residency import budget_from_workspace, plan_residency, simulate_lineage_loading
from .router import route_requests
from .validation import load_readiness, load_requests, validate_workspace


def run_pipeline(
    workspace: str | Path,
    records_dir: str | Path,
    *,
    budget_bytes: int | None = None,
    failure_predicate: Callable[[str], bool] | None = None,
) -> dict:
    """运行完整内核并把所有裁决依据持久化到 ``records_dir``。"""

    workspace = Path(workspace)
    records = RecordStore(records_dir)

    report = validate_workspace(workspace)
    write_json(records.directory / "validation_report.json", report)

    budget = budget_from_workspace(workspace, budget_bytes)
    plan = plan_residency(
        loadable_versions=report["loadable_versions"],
        version_sizes=report["version_sizes_bytes"],
        lineage=report["lineage"],
        budget_bytes=budget,
    )
    records.save_residency_plan(plan)

    load_simulation = simulate_lineage_loading(
        plan, report["version_sizes_bytes"], failure_predicate
    )
    for event in load_simulation["events"]:
        records.append_load_event(event)
    effective_resident = load_simulation["resident_versions"]

    routing = route_requests(
        requests=load_requests(workspace),
        lineage=report["lineage"],
        unloadable_versions=report["unloadable_versions"],
        readiness=load_readiness(workspace),
        resident_versions=effective_resident,
    )

    # 逐请求追加并 fsync：即使后续处理崩溃，已完成请求也能读回。
    for route in routing["routes"]:
        route.setdefault("recorded_at", utc_now())
        records.append_route(route)
    for decision in routing["fallback_decisions"]:
        decision.setdefault("recorded_at", utc_now())
        records.append_fallback(decision)

    summary = {
        "workspace": str(workspace),
        "records_dir": str(records.directory),
        "loadable_versions": report["loadable_versions"],
        "unloadable_versions": report["unloadable_versions"],
        "resident_versions": effective_resident,
        "route_counts": {
            basis: sum(
                1
                for route in routing["routes"]
                if route["route_basis"] == basis
            )
            for basis in ("DIRECT", "FALLBACK", "WAIT", "UNSERVICEABLE")
        },
        "waiting": routing["waiting"],
        "unserviceable": routing["unserviceable"],
    }
    records.save_summary(summary)
    return {
        "validation": report,
        "residency_plan": plan,
        "load_simulation": load_simulation,
        "routing": routing,
        "summary": summary,
    }
