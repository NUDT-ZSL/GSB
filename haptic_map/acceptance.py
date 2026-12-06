"""Constructed branch acceptance cases and conservation checks."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .engine import run_scenario
from .replay import compare_traces, simulate_scenario
from .reporting import build_occupancy_curves, write_all
from .scenario import write_json, write_jsonl

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONSTRUCTED_ROOT = PROJECT_ROOT / "scenarios" / "constructed"
ACCEPTANCE_OUTPUT = PROJECT_ROOT / "outputs" / "acceptance_report.json"


def model_spec(
    version: str,
    base_memory_mib: float,
    tile_scale_mib_per_tile: float,
    degrade_to: str | None = None,
) -> dict[str, Any]:
    return {
        "model_version": version,
        "base_memory_mib": base_memory_mib,
        "tile_scale_mib_per_tile": tile_scale_mib_per_tile,
        "memory_unit": "MiB",
        "duration_base_s": 1,
        "duration_tile_divisor": 16,
        "degrade_to": degrade_to,
    }


def request(row_id: str, time_s: int, device_id: str, model_version: str, tiles: int, priority: int,
            duration_s: int | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "request_id": row_id,
        "arrival_time_s": time_s,
        "device_id": device_id,
        "model_version": model_version,
        "tile_count": tiles,
        "priority": priority,
        "memory_unit": "MiB",
    }
    if duration_s is not None:
        row["inference_duration_s"] = duration_s
    return row


def config_event(event_id: str, time_s: int, versions: list[str], device_id: str | None = None) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "time_s": time_s,
        "event_type": "device_config_change",
        "device_id": device_id,
        "affected_model_versions": versions,
        "reason": f"构造验收事件 {event_id}",
    }


def write_case(
    name: str,
    *,
    capacity_mib: float,
    models: list[dict[str, Any]],
    requests: list[dict[str, Any]],
    events: list[dict[str, Any]] | None = None,
    timeout_s: int = 3,
    end_time_s: int = 8,
    base_dir: Path = CONSTRUCTED_ROOT,
) -> Path:
    case_dir = base_dir / name
    case_dir.mkdir(parents=True, exist_ok=True)
    catalog = {
        "schema_version": "1.0",
        "memory_unit": "MiB",
        "service_memory_mib": capacity_mib,
        "models": models,
    }
    config = {
        "schema_version": "1.0",
        "seed": 101,
        "time_unit": "s",
        "memory_unit": "MiB",
        "queue_timeout_s": timeout_s,
        "queue_order_policy": "priority_then_age",
        "queue_order_rule": "priority DESC; waited_s DESC; enqueue_sequence ASC",
        "timeout_comparison": ">=",
        "simulation_end_s": end_time_s,
    }
    write_json(case_dir / "model_declarations.json", catalog)
    write_json(case_dir / "simulation_config.json", config)
    write_jsonl(case_dir / "requests.jsonl", requests)
    write_jsonl(case_dir / "config_events.jsonl", events or [])
    return case_dir


def build_constructed_scenarios(base_dir: Path = CONSTRUCTED_ROOT) -> dict[str, Path]:
    paths: dict[str, Path] = {}

    paths["admission"] = write_case(
        "admission",
        capacity_mib=512,
        models=[model_spec("m-a", 100, 10, "m-lite"), model_spec("m-lite", 16, 1)],
        requests=[request("C1-ADMIT", 1, "DEV-C1", "m-a", 2, 5, duration_s=3)],
        timeout_s=3,
        end_time_s=6,
        base_dir=base_dir,
    )

    paths["oversized_reject"] = write_case(
        "oversized_reject",
        capacity_mib=512,
        models=[model_spec("m-a", 100, 10, "m-lite"), model_spec("m-lite", 16, 1)],
        requests=[request("C6-OVERSIZED", 1, "DEV-C6", "m-a", 100, 9)],
        timeout_s=3,
        end_time_s=4,
        base_dir=base_dir,
    )

    paths["queue_timeout_degrade"] = write_case(
        "queue_timeout_degrade",
        capacity_mib=256,
        models=[model_spec("m-a", 64, 4, "m-lite"), model_spec("m-lite", 16, 1)],
        requests=[
            request("C2-HOLDER", 0, "DEV-C2", "m-a", 40, 5, duration_s=10),
            request("C2-QUEUE", 1, "DEV-C2", "m-a", 10, 7),
        ],
        timeout_s=3,
        end_time_s=12,
        base_dir=base_dir,
    )

    paths["config_reclaim"] = write_case(
        "config_reclaim",
        capacity_mib=1024,
        models=[model_spec("m-a", 300, 20, "m-lite"), model_spec("m-lite", 16, 1)],
        requests=[
            request("C3-ACTIVE", 0, "DEV-C3", "m-a", 20, 5, duration_s=20),
            request("C3-QUEUE", 1, "DEV-C3", "m-a", 10, 7),
        ],
        events=[config_event("CFG-C3", 5, ["m-a"], "DEV-C3")],
        timeout_s=10,
        end_time_s=8,
        base_dir=base_dir,
    )

    paths["threshold_too_strict"] = write_case(
        "threshold_too_strict",
        capacity_mib=1024,
        models=[model_spec("m-a", 192, 8, "m-lite"), model_spec("m-lite", 16, 1)],
        requests=[
            request("C4-H1", 0, "DEV-C4", "m-a", 40, 5, duration_s=7),
            request("C4-H2", 1, "DEV-C4", "m-a", 32, 8, duration_s=8),
            request("C4-THRESH", 1, "DEV-C4", "m-a", 46, 6),
        ],
        timeout_s=6,
        end_time_s=10,
        base_dir=base_dir,
    )

    paths["queue_order_priority"] = write_case(
        "queue_order_priority",
        capacity_mib=1000,
        models=[model_spec("m-block", 900, 0), model_spec("m-q", 0, 10)],
        requests=[
            request("C5-BLOCK", 0, "DEV-C5", "m-block", 1, 5, duration_s=4),
            request("C5-OLD-LOW", 1, "DEV-C5", "m-q", 20, 1),
            request("C5-NEW-HIGH", 3, "DEV-C5", "m-q", 20, 10),
        ],
        timeout_s=20,
        end_time_s=6,
        base_dir=base_dir,
    )
    return paths


def _row(result: Any, request_id: str) -> dict[str, Any]:
    rows = {row["request_id"]: row for row in result.request_results}
    return rows[request_id]


def verify_case(name: str, case_dir: Path) -> dict[str, Any]:
    result = run_scenario(case_dir)
    output_dir = PROJECT_ROOT / "outputs" / "constructed" / name
    write_all(result, output_dir)
    replay_trace = simulate_scenario(case_dir)
    comparison = compare_traces(result.trace, replay_trace)
    occupancy = build_occupancy_curves(result)
    conservation = occupancy["conservation"]
    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}

    if name == "admission":
        row = _row(result, "C1-ADMIT")
        checks["initial_admit"] = row["initial_decision"] == "ADMIT"
        checks["completed_after_duration"] = row["final_state"] == "COMPLETED" and row["completed_at_s"] == 4
        checks["memory_estimate_120"] = row["memory_estimate"]["required_memory_mib"] == 120
        checks["peak_120"] = conservation["global_peak_reserved_mib"] == 120
        checks["final_ledger_zero"] = result.trace["final_total_reserved_mib"] == 0
        details["row"] = {"decision": row["initial_decision"], "final_state": row["final_state"], "completed_at_s": row["completed_at_s"]}

    elif name == "oversized_reject":
        row = _row(result, "C6-OVERSIZED")
        checks["initial_reject"] = row["initial_decision"] == "REJECT"
        checks["final_oversized"] = row["final_state"] == "REJECTED_OVERSIZED"
        checks["estimate_1100_exceeds_capacity"] = row["memory_estimate"]["required_memory_mib"] == 1100
        checks["no_reservation"] = row["reserved_memory_mib"] is None
        checks["ledger_remains_zero"] = result.trace["final_total_reserved_mib"] == 0
        checks["decision_event"] = any(
            event["action"] == "REJECT_OVERSIZED" and event["request_id"] == "C6-OVERSIZED"
            for event in result.trace["decision_sequence"]
        )
        details["row"] = {"decision": row["initial_decision"], "reason": row["decision_reason_code"]}

    elif name == "queue_timeout_degrade":
        holder = _row(result, "C2-HOLDER")
        queued = _row(result, "C2-QUEUE")
        suggestion = queued.get("degradation_suggestion") or {}
        checks["holder_admitted"] = holder["initial_decision"] == "ADMIT" and holder["reserved_memory_mib"] == 224
        checks["request_queued"] = queued["initial_decision"] == "QUEUE"
        checks["timeout_capacity_category"] = (
            queued["final_state"] == "REJECTED_TIMEOUT"
            and queued["timeout"]["category"] == "CAPACITY_INSUFFICIENT"
            and queued["timeout"]["timed_out_at_s"] == 4
        )
        checks["degradation_to_lite_26"] = (
            suggestion.get("to_model_version") == "m-lite"
            and suggestion.get("degraded_required_memory_mib") == 26
        )
        checks["holder_completes_and_releases"] = holder["final_state"] == "COMPLETED" and holder["completed_at_s"] == 10
        checks["peak_within_capacity"] = conservation["global_peak_reserved_mib"] <= 256 + 1e-9
        details["queued_timeout"] = queued["timeout"]
        details["suggestion"] = suggestion

    elif name == "config_reclaim":
        active = _row(result, "C3-ACTIVE")
        queued = _row(result, "C3-QUEUE")
        impact = result.trace["config_impacts"][0]
        checks["active_config_rejected"] = active["final_state"] == "REJECTED_CONFIG_RECLAIM"
        checks["queue_config_rejected"] = queued["final_state"] == "REJECTED_CONFIG_RECLAIM"
        checks["active_release_700"] = impact["released_memory_mib"] == 700
        checks["affected_request_ids"] = [item["request_id"] for item in impact["affected_active_requests"]] == ["C3-ACTIVE"]
        checks["queue_reclaimed_ids"] = [item["request_id"] for item in impact["reclaimed_queue_requests"]] == ["C3-QUEUE"]
        checks["ledger_after_config_zero"] = impact["ledger_after_total_mib"] == 0
        checks["config_reconciled"] = impact["reconciled"]
        checks["final_ledger_zero"] = result.trace["final_total_reserved_mib"] == 0
        details["impact"] = impact

    elif name == "threshold_too_strict":
        queued = _row(result, "C4-THRESH")
        checks["threshold_category"] = (
            queued["final_state"] == "REJECTED_TIMEOUT"
            and queued["timeout"]["category"] == "THRESHOLD_TOO_STRICT"
            and queued["timeout"]["timed_out_at_s"] == 7
            and queued["timeout"]["current_free_memory_mib"] >= queued["timeout"]["required_memory_mib"]
        )
        checks["degradation_suggested"] = bool(queued.get("degradation_suggestion"))
        checks["h1_completes_at_deadline"] = _row(result, "C4-H1")["completed_at_s"] == 7
        details["timeout"] = queued["timeout"]
        details["suggestion"] = queued.get("degradation_suggestion")

    elif name == "queue_order_priority":
        promoted_actions = [
            event["request_id"]
            for event in result.trace["decision_sequence"]
            if event["action"] == "PROMOTE_QUEUE"
        ]
        tick_t3 = next(tick for tick in result.trace["ticks"] if tick["time_s"] == 3)
        queue_order_t3 = [item["request_id"] for item in tick_t3["queue_snapshot"]]
        checks["priority_before_age_promotion_order"] = promoted_actions == ["C5-NEW-HIGH", "C5-OLD-LOW"]
        checks["priority_queue_snapshot_order"] = queue_order_t3 == ["C5-NEW-HIGH", "C5-OLD-LOW"]
        details["promoted_actions"] = promoted_actions
        details["queue_order_t3"] = queue_order_t3

    checks["independent_replay_matches"] = comparison["match"] is True
    checks["ledger_invariant_holds"] = bool(conservation["ledger_invariant_holds"])

    return {
        "case": name,
        "scenario_dir": str(case_dir),
        "output_dir": str(output_dir),
        "passed": all(checks.values()),
        "checks": checks,
        "comparison": comparison,
        "conservation": {
            key: conservation[key]
            for key in (
                "global_peak_reserved_mib",
                "global_peak_time_s",
                "never_exceeded_capacity",
                "model_sum_matches_global",
                "event_ledger_conserved",
                "all_config_reconciliations_passed",
                "ledger_invariant_holds",
            )
        },
        "details": details,
    }


def run_acceptance(base_dir: Path = CONSTRUCTED_ROOT, output_path: Path = ACCEPTANCE_OUTPUT) -> dict[str, Any]:
    paths = build_constructed_scenarios(base_dir)
    cases = [verify_case(name, path) for name, path in paths.items()]
    core_branch_names = ["admission", "queue_timeout_degrade", "config_reclaim"]
    report = {
        "schema_version": "1.0",
        "all_passed": all(case["passed"] for case in cases),
        "core_branches": core_branch_names,
        "core_branches_passed": all(
            next(case for case in cases if case["case"] == name)["passed"] for name in core_branch_names
        ),
        "case_count": len(cases),
        "cases": cases,
        "acceptance_statement": (
            "独立重放逐时刻核对准入序列与逐版本账本一致；准入、排队超时/降级、配置变更回收三类核心分支正确且账本守恒。"
        ),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(output_path, report)
    return report
