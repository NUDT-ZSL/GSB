"""Structured decision report and companion output assembly."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import ENGINE_VERSION
from .estimator import source_label
from .util import atomic_write_json, atomic_write_text, canonical_json


SOURCE_LEGEND = {
    "measured": {
        "label": "实测",
        "meaning": "逻辑时刻存在遥测记录；重复记录中取采集端时钟较晚者",
    },
    "same_station_relation": {
        "label": "同站关系估计",
        "meaning": "目标指标未观测，使用同站水位—开度—流量门限关系反推",
    },
    "neighbor_propagation": {
        "label": "邻站传播估计",
        "meaning": "同站关系输入不可用，使用上下游相邻闸站同一时刻传播关系插补",
    },
    "unestimated": {
        "label": "不可估计",
        "meaning": "没有同站关系输入，也没有可用的相邻站同刻观测",
    },
}


def _compact_interval(interval: dict[str, Any]) -> dict[str, Any]:
    return {
        "missing_interval_id": interval["missing_interval_id"],
        "station_id": interval["station_id"],
        "metric": interval["metric"],
        "endpoint": interval["endpoint"],
        "start_tick": interval["start_tick"],
        "end_tick": interval["end_tick"],
        "start_time": interval.get("start_time"),
        "end_time": interval.get("end_time"),
        "duration_ticks": interval["duration_ticks"],
        "duration_minutes": interval.get("duration_minutes"),
        "observed_state": "unobserved",
        "representation": interval.get("representation"),
        "estimation_summary": interval.get("estimation_summary"),
    }


def build_report(
    *,
    run_id: str,
    events_hash: str,
    scaling_hash: str,
    aligned: dict[str, Any],
    estimation: dict[str, Any],
    decision_result: dict[str, Any],
    blindspots: dict[str, Any],
    scaling: dict[str, Any],
    scenarios: dict[str, Any] | None = None,
) -> dict[str, Any]:
    decisions = decision_result["decisions"]
    control_protection = decision_result["control_protection"]
    control_services = decision_result["control_services"]
    control_shortfall_ticks = sum(
        not row["capacity_satisfied"] for row in control_protection
    )
    control_floor_violations = sum(
        not row["protected"] for row in control_protection
    )
    source_usage = {
        source: sum(
            indicator["source"] == source
            for decision in decisions
            for indicator in decision["indicators"]
        )
        for source in SOURCE_LEGEND
    }
    summary = {
        "decision_rows": len(decisions),
        "adjustment_count": len(decision_result["adjustments"]),
        "hold_count": sum(decision["direction"] == "hold" for decision in decisions),
        "estimated_metric_rows": sum(
            decision["estimated_metric_used"] for decision in decisions
        ),
        "blind_spot_hold_rows": sum(
            decision["blind_spot_hold"] for decision in decisions
        ),
        "low_confidence_hold_rows": sum(
            decision["low_confidence_hold"] for decision in decisions
        ),
        "cool_down_suppressed_rows": sum(
            decision["cool_down"]["blocked"] for decision in decisions
        ),
        "step_limited_rows": sum(
            decision["step_control"]["limited"] for decision in decisions
        ),
        "indicator_source_usage": source_usage,
        "missing_interval_count": len(aligned["missing_intervals"]),
        "estimated_tick_count": estimation["estimated_tick_count"],
        "unestimated_tick_count": estimation["unestimated_tick_count"],
        "duplicate_group_count": len(aligned["duplicates"]),
        "control_services": control_services,
        "control_floor_violations": control_floor_violations,
        "control_shortfall_tick_count": control_shortfall_ticks,
        "priority_blind_spot_endpoint_count": blindspots["totals"][
            "priority_endpoint_count"
        ],
    }

    compact_intervals = [
        _compact_interval(interval) for interval in aligned["missing_intervals"]
    ]
    endpoint_summary = [
        {
            "rank": endpoint["rank"],
            "station_id": endpoint["station_id"],
            "metric": endpoint["metric"],
            "endpoint": endpoint["endpoint"],
            "cumulative_missing_ticks": endpoint["cumulative_missing_ticks"],
            "priority_inspection": endpoint["priority_inspection"],
            "priority_codes": endpoint["priority_codes"],
            "priority_reasons": endpoint["priority_reasons"],
        }
        for endpoint in blindspots["endpoints"]
    ]
    alerts = [
        {
            "event_id": alert["event_id"],
            "logical_tick": alert["logical_tick"],
            "logical_time": alert["logical_time"],
            "station_id": alert["station_id"],
            "alert_type": alert["alert_type"],
            "severity": alert["severity"],
            "message": alert["message"],
        }
        for alert in aligned["alerts"]
    ]
    return {
        "schema_version": 1,
        "engine_version": ENGINE_VERSION,
        "run_id": run_id,
        "inputs": {
            "events_sha256": events_hash,
            "scaling_sha256": scaling_hash,
            "scenario": scaling.get("scenario"),
        },
        "source_legend": SOURCE_LEGEND,
        "summary": summary,
        "scenarios_checked": scenarios or {},
        "timeline": {
            "start_tick": aligned["timeline"]["start_tick"],
            "end_tick": aligned["timeline"]["end_tick"],
            "step_seconds": aligned["timeline"]["step_seconds"],
            "start_time": aligned["timeline"].get("start_time"),
            "times": aligned["timeline"]["times"],
        },
        "stations": {
            "chain": aligned["station_chain"],
            "endpoints": aligned["endpoints"],
            "metrics": aligned["station_metrics"],
        },
        "services": decision_result["services"],
        "threshold_relations": scaling.get("relations", []),
        "missing_intervals": compact_intervals,
        "blind_spot_endpoint_summary": endpoint_summary,
        "alerts": alerts,
        "decisions": decisions,
        "adjustments": decision_result["adjustments"],
        "control_protection": control_protection,
        "capacity": {
            "service_states": decision_result["states"],
            "control_shortfall_tick_count": control_shortfall_ticks,
            "control_floor_violations": control_floor_violations,
        },
        "audit_ledger": {
            "append_only": True,
            "dedup_key": "ledger_id = hash(run_id, service_id, logical_tick)",
            "run_id": run_id,
        },
    }


def write_outputs(
    out_dir: str | Path,
    *,
    report: dict[str, Any],
    estimates: list[dict[str, Any]],
    missing_intervals: list[dict[str, Any]],
    blindspots: dict[str, Any],
    control_protection: list[dict[str, Any]],
    duplicates: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    run_summary: dict[str, Any],
) -> dict[str, str]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        "decision_report": output / "decision_report.json",
        "estimates": output / "estimates.jsonl",
        "missing_intervals": output / "missing_intervals.json",
        "blind_spots": output / "blind_spots.json",
        "control_protection": output / "control_protection.json",
        "duplicates": output / "duplicates.json",
        "alerts": output / "alerts.json",
        "run_summary": output / "run_summary.json",
    }
    atomic_write_json(paths["decision_report"], report)
    estimate_text = "".join(canonical_json(estimate) + "\n" for estimate in estimates)
    atomic_write_text(paths["estimates"], estimate_text)
    atomic_write_json(
        paths["missing_intervals"],
        {
            "schema_version": 1,
            "run_id": report["run_id"],
            "intervals": missing_intervals,
        },
    )
    atomic_write_json(
        paths["blind_spots"],
        dict(blindspots, run_id=report["run_id"], schema_version=1),
    )
    atomic_write_json(
        paths["control_protection"],
        {
            "schema_version": 1,
            "run_id": report["run_id"],
            "protections": control_protection,
        },
    )
    atomic_write_json(
        paths["duplicates"],
        {
            "schema_version": 1,
            "run_id": report["run_id"],
            "duplicates": duplicates,
        },
    )
    atomic_write_json(
        paths["alerts"],
        {
            "schema_version": 1,
            "run_id": report["run_id"],
            "alerts": alerts,
        },
    )
    atomic_write_json(paths["run_summary"], run_summary)
    return {name: str(path) for name, path in paths.items()}


def source_usage_text(source_counts: dict[str, int]) -> str:
    return "，".join(
        f"{source_label(source)} {count}"
        for source, count in sorted(source_counts.items())
    )

