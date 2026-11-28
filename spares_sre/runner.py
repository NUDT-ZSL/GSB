"""Top-level orchestration for one scenario run."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .analysis import build_analysis
from .engine import simulate
from .normalize import load_scenario, scenario_summary_inputs


def deterministic_run_id(scenario_id: str, fingerprint: str) -> str:
    value = hashlib.sha256(f"{scenario_id}\0{fingerprint}".encode("utf-8")).hexdigest()
    return f"run-{value[:16]}"


def build_run(input_dir: str | Path) -> dict[str, Any]:
    scenario = load_scenario(input_dir)
    baseline = simulate(scenario, include_trace=True)
    analysis = build_analysis(scenario, baseline)
    run_id = deterministic_run_id(scenario["scenario_id"], scenario["input_fingerprint"])
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    result = {
        "schema_version": 1,
        "run_id": run_id,
        "generated_at": generated_at,
        "scenario_id": scenario["scenario_id"],
        "input_fingerprint": scenario["input_fingerprint"],
        "input_dir": str(Path(input_dir)),
        "inputs": scenario_summary_inputs(scenario),
        "normalization": {
            "error_count": len(scenario["errors"]),
            "errors": scenario["errors"],
        },
        "event_count": baseline["event_count"],
        "trace": baseline["trace"],
        "affected_services": baseline["affected_services"],
        "affected_count": baseline["affected_count"],
        "direct_fault_services": baseline["direct_fault_services"],
        "first_failure_paths": baseline["first_failure_paths"],
        "blocked_edges": baseline["blocked_edges"],
        "stage_summary": baseline["stage_summary"],
        "station_summary": baseline["station_summary"],
        "affected_station_count": baseline["affected_station_count"],
        "affected_stations": baseline["affected_stations"],
        "total_stage_availability_loss": baseline[
            "total_stage_availability_loss"
        ],
        "failure_timetable": baseline["failure_timetable"],
        "recovery_checks": baseline["recovery_checks"],
        "recovery_state": baseline["recovery_state"],
        "baseline": {
            key: value
            for key, value in baseline.items()
            if key != "trace"
        },
        "analysis": analysis,
    }
    return result


def run_summary(result: dict[str, Any]) -> dict[str, Any]:
    analysis = result["analysis"]
    return {
        "run_id": result["run_id"],
        "scenario_id": result["scenario_id"],
        "input_fingerprint": result["input_fingerprint"],
        "event_count": result["event_count"],
        "normalization_error_count": result["normalization"]["error_count"],
        "affected_service_count": result["affected_count"],
        "affected_station_count": result["affected_station_count"],
        "direct_fault_services": result["direct_fault_services"],
        "candidate_roots": analysis["candidate_roots"],
        "isolation_nonincrease_ok": analysis["isolation_nonincrease_ok"],
        "recovery_state": result["recovery_state"],
        "repair_actions": [
            {
                "rank": action["rank"],
                "service_id": action["service_id"],
                "action_type": action["action_type"],
                "action_label": action["action_label"],
                "score": action["score"],
            }
            for action in analysis["repair_actions"]
        ],
    }
