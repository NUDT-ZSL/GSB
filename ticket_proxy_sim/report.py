"""Report assembly and incremental/full request-by-request comparison."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .aggregate import build_payload
from .engine import SimulationEngine, make_health_plan
from .model import (
    ConfigTimeline,
    OutageWindow,
    PoolConfig,
    Project,
    default_rejected_result,
    seconds_to_ticks,
)


COMPARISON_FIELDS = (
    "status",
    "status_reason",
    "connection_id",
    "connection_reused",
    "new_connection",
    "connection_reuse_count",
    "active_requests_on_connection",
    "pool_queue_position",
    "connection_queue_position",
    "allocation_order",
    "pool_wait_seconds",
    "connection_wait_seconds",
    "total_wait_seconds",
    "initial_instance_id",
    "instance_id",
    "reroutes",
    "reroute_count",
    "reroute_delay_seconds",
    "processing_delay_seconds",
    "start_time_seconds",
    "finish_time_seconds",
    "total_latency_seconds",
    "deadline_seconds",
    "timed_out",
    "deadline_met",
    "dominant_delay_component",
    "timeout_attribution",
    "delay_breakdown_seconds",
    "unreachable",
    "unreachable_reason",
)


def project_digest(project_data: Any) -> str:
    canonical = json.dumps(
        project_data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_valid_report(
    *,
    project: Project,
    project_data: dict[str, Any],
    baseline_config: PoolConfig,
    changed_config: PoolConfig,
    change_tick: int | None,
    health_overrides: dict[str, str],
    change_description: dict[str, Any],
) -> dict[str, Any]:
    baseline_engine = SimulationEngine(
        project,
        ConfigTimeline(baseline_config),
        selection_seed=project.seed,
    )
    baseline_raw = baseline_engine.run()
    baseline_payload = build_payload(
        baseline_raw["per_request"],
        connections=baseline_raw["connections"],
    )

    changed_timeline = ConfigTimeline(
        before=baseline_config,
        after=changed_config,
        change_tick=change_tick,
    )
    health_plan = make_health_plan(
        project,
        change_tick=change_tick,
        health_overrides=health_overrides,
    )
    health_restore_ticks = {
        instance_id: change_tick
        for instance_id, status in health_overrides.items()
        if status == "up" and change_tick is not None
    }
    full_engine = SimulationEngine(
        project,
        changed_timeline,
        outage_windows=health_plan,
        selection_seed=project.seed,
        health_restore_ticks=health_restore_ticks,
    )
    full_raw = full_engine.run()
    full_payload = build_payload(
        full_raw["per_request"],
        connections=full_raw["connections"],
    )

    has_change = (
        changed_config != baseline_config
        or bool(health_overrides)
        or change_tick is not None
    )
    replay_per_request = _run_incremental_replay(
        project=project,
        baseline_config=baseline_config,
        changed_config=changed_config,
        change_tick=change_tick,
        health_plan=health_plan,
        health_restore_ticks=health_restore_ticks,
        has_change=has_change,
    )
    incremental_results, preserved_ids, recomputed_ids = _merge_incremental(
        baseline_results=baseline_payload["per_request"],
        replay_results=replay_per_request,
        change_tick=change_tick,
        has_change=has_change,
    )
    incremental_payload = build_payload(incremental_results)
    incremental_payload.update(
        {
            "preserved_request_ids": preserved_ids,
            "recomputed_request_ids": recomputed_ids,
            "preserved_count": len(preserved_ids),
            "recomputed_count": len(recomputed_ids),
            "strategy": "unchanged_terminal_prefix_plus_changed_suffix",
        }
    )

    comparison = compare_per_request(
        incremental_results,
        full_payload["per_request"],
    )
    return {
        "schema_version": 1,
        "seed": project.seed,
        "project_digest": project_digest(project_data),
        "load_validation": {
            "valid": True,
            "error_count": 0,
            "errors": [],
            "requests_accounted_for": len(project.requests),
        },
        "project": project_data,
        "config": {
            "baseline": baseline_config.as_dict(),
            "changed": changed_config.as_dict(),
            "change": change_description,
            "change_at_seconds": (
                None
                if change_tick is None
                else round(change_tick / 1_000_000, 6)
            ),
            "health_overrides": dict(sorted(health_overrides.items())),
        },
        "baseline": baseline_payload,
        "incremental": incremental_payload,
        "full_recompute": full_payload,
        "comparison": comparison,
    }


def build_invalid_report(
    *,
    project_data: Any,
    errors: list[dict[str, Any]],
    raw_requests: list[dict[str, Any]],
    seed: int | None,
) -> dict[str, Any]:
    rejected: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_requests):
        request_id = (
            str(raw.get("id"))
            if isinstance(raw, dict) and raw.get("id") is not None
            else f"invalid-request-{index:04d}"
        )
        entrance_id = (
            str(raw.get("entrance_id"))
            if isinstance(raw, dict) and raw.get("entrance_id") is not None
            else "*"
        )
        rejected.append(
            default_rejected_result(request_id, index, entrance_id, errors)
        )
    return {
        "schema_version": 1,
        "seed": seed,
        "project_digest": project_digest(project_data),
        "load_validation": {
            "valid": False,
            "error_count": len(errors),
            "errors": errors,
            "requests_accounted_for": len(rejected),
            "rejected_request_count": len(rejected),
        },
        "project": project_data,
        "config": None,
        "baseline": {
            "per_request": rejected,
            "timeout_requests": [],
            "unreachable_requests": [],
            "connections": [],
            "totals": {
                "request_count": len(rejected),
                "completed_count": 0,
                "unreachable_count": 0,
                "timeout_count": 0,
                "reuse_hits": 0,
                "new_connections_created": 0,
                "rejected_count": len(rejected),
            },
            "accounting": [],
        },
        "incremental": None,
        "full_recompute": None,
        "comparison": {
            "consistent": False,
            "reason": "project_load_rejected",
            "checked_request_count": 0,
            "per_request": [],
        },
    }


def _run_incremental_replay(
    *,
    project: Project,
    baseline_config: PoolConfig,
    changed_config: PoolConfig,
    change_tick: int | None,
    health_plan: list[OutageWindow],
    health_restore_ticks: dict[str, int],
    has_change: bool,
) -> list[dict[str, Any]]:
    engine = SimulationEngine(
        project,
        ConfigTimeline(baseline_config),
        selection_seed=project.seed,
    )
    if not has_change or change_tick is None:
        return engine.run()["per_request"]
    changed_timeline = ConfigTimeline(
        before=baseline_config,
        after=changed_config,
        change_tick=change_tick,
    )
    replay = engine.run_with_change(
        change_tick=change_tick,
        changed_config=changed_timeline,
        changed_outages=health_plan,
        health_restore_ticks=health_restore_ticks,
    )
    return replay["per_request"]


def _merge_incremental(
    *,
    baseline_results: list[dict[str, Any]],
    replay_results: list[dict[str, Any]],
    change_tick: int | None,
    has_change: bool,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    replay_by_id = {item["request_id"]: item for item in replay_results}
    merged: list[dict[str, Any]] = []
    preserved_ids: list[str] = []
    recomputed_ids: list[str] = []
    for baseline in sorted(baseline_results, key=lambda item: item["input_index"]):
        request_id = baseline["request_id"]
        settled = baseline.get("settled_time_seconds")
        preserve = not has_change or (
            change_tick is not None
            and settled is not None
            and seconds_to_ticks(float(settled)) < change_tick
        )
        if preserve:
            merged.append(baseline)
            preserved_ids.append(request_id)
        else:
            merged.append(replay_by_id[request_id])
            recomputed_ids.append(request_id)
    return merged, preserved_ids, recomputed_ids


def compare_per_request(
    incremental_results: list[dict[str, Any]],
    full_results: list[dict[str, Any]],
) -> dict[str, Any]:
    full_by_id = {item["request_id"]: item for item in full_results}
    incremental_by_id = {item["request_id"]: item for item in incremental_results}
    ordered_ids = [
        item["request_id"]
        for item in sorted(full_results, key=lambda row: row["input_index"])
    ]
    rows: list[dict[str, Any]] = []
    mismatch_count = 0
    first_mismatch: dict[str, Any] | None = None

    for request_id in ordered_ids:
        incremental = incremental_by_id.get(request_id)
        full = full_by_id[request_id]
        if incremental is None:
            differences = {
                "request": {"incremental": "<missing>", "full": "present"}
            }
        else:
            differences = {}
            for field_name in COMPARISON_FIELDS:
                if incremental.get(field_name) != full.get(field_name):
                    differences[field_name] = {
                        "incremental": incremental.get(field_name),
                        "full": full.get(field_name),
                    }
        consistent = not differences
        if not consistent:
            mismatch_count += 1
        row = {
            "request_id": request_id,
            "consistent": consistent,
            "mismatched_fields": list(differences),
            "differences": differences,
        }
        rows.append(row)
        if first_mismatch is None and not consistent:
            first_mismatch = row

    missing_from_full = sorted(set(incremental_by_id) - set(full_by_id))
    for request_id in missing_from_full:
        row = {
            "request_id": request_id,
            "consistent": False,
            "mismatched_fields": ["request"],
            "differences": {
                "request": {"incremental": "present", "full": "<missing>"}
            },
        }
        rows.append(row)
        mismatch_count += 1
        if first_mismatch is None:
            first_mismatch = row

    return {
        "basis": "request_by_request",
        "compared_fields": list(COMPARISON_FIELDS),
        "checked_request_count": len(rows),
        "consistent": mismatch_count == 0,
        "mismatch_count": mismatch_count,
        "first_mismatch": first_mismatch,
        "conclusion": (
            "逐请求一致：增量结果与全量重算无差异"
            if mismatch_count == 0
            else f"逐请求不一致：首个不一致请求为 {first_mismatch['request_id']}"
        ),
        "per_request": rows,
    }

