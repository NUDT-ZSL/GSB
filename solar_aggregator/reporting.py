"""Stable run artifacts and per-topic diagnostic views."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .canonical import atomic_write_bytes, atomic_write_json, canonical_bytes, sha256_file
from .engine import SimulationResult


def topic_slug(topic: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", topic).strip("-")


def _topic_diagnostic(result: SimulationResult, topic: str) -> dict[str, Any]:
    summary = next(
        item for item in result.topic_summary["topics"] if item["topic"] == topic
    )
    curve: list[dict[str, Any]] = []
    ledger_by_tick: dict[int, dict[str, Any]] = {}
    for entry in result.ledger["tick_ledger"]:
        if entry["topic"] == topic:
            ledger_by_tick[entry["tick"]] = entry
    for tick_entry in result.curves["ticks"]:
        tick = int(tick_entry["tick"])
        values = tick_entry["topics"].get(topic)
        if values is None:
            continue
        ledger = ledger_by_tick[tick]
        curve.append(
            {
                "tick": tick,
                "backlog": values["backlog"],
                "lag_ticks": values["lag_ticks"],
                "oldest_pending_tick": values["oldest_pending_tick"],
                "arrivals": ledger["arrivals"],
                "consumed": ledger["consumed"],
                "dropped": ledger["dropped"],
                "concurrency": values["concurrency"],
                "batch": values["batch"],
                "processing_limit": ledger["processing_limit"],
                "net_change": ledger["net_change"],
            }
        )
    adjustments = [
        entry for entry in result.ledger["adjustments"] if entry["topic"] == topic
    ]
    drops = [entry for entry in result.ledger["drops"] if entry["topic"] == topic]
    recoveries = [
        entry for entry in result.ledger["recoveries"] if entry["topic"] == topic
    ]
    maxed_concurrency_ticks = sum(
        1
        for entry in curve
        if entry["concurrency"] >= summary["consumer_parameters"]["max_concurrency"]
    )
    limit_throttled_ticks = sum(
        1
        for entry in curve
        if entry["concurrency"] * entry["batch"] > entry["processing_limit"]
    )
    if limit_throttled_ticks > 0 and drops:
        decision_hint = (
            "processing_limit_and_inspection_reporting_strategy"
        )
    elif drops:
        decision_hint = "degradation_active_expand_or_throttle_inspection_burst"
    elif maxed_concurrency_ticks > 0:
        decision_hint = "consumer_scaling_engaged"
    else:
        decision_hint = "normal"
    return {
        "schema_version": "1.0",
        "scenario": result.scenario,
        "topic": topic,
        "summary": summary,
        "curve": curve,
        "adjustment_timeline": adjustments,
        "drop_list": drops,
        "recovery_timeline": recoveries,
        "highest_level_reconciliation": result.ledger[
            "highest_level_reconciliation"
        ][topic],
        "operator_signals": {
            "peak_backlog": max((entry["backlog"] for entry in curve), default=0),
            "peak_lag_ticks": max((entry["lag_ticks"] for entry in curve), default=0),
            "drop_events": sum(entry["count"] for entry in drops),
            "adjustment_events": len(adjustments),
            "maxed_concurrency_ticks": maxed_concurrency_ticks,
            "processing_limit_throttled_ticks": limit_throttled_ticks,
            "decision_hint": decision_hint,
        },
    }


def build_diagnostics(result: SimulationResult) -> dict[str, dict[str, Any]]:
    return {
        topic["topic"]: _topic_diagnostic(result, topic["topic"])
        for topic in result.topic_summary["topics"]
    }


def _reject_lines(rejected: list[dict[str, Any]]) -> bytes:
    return b"".join(canonical_bytes(entry) for entry in rejected)


def write_run_artifacts(
    result: SimulationResult,
    output_dir: str | Path,
    *,
    scenario_fingerprint: str,
    oracle_report: dict[str, Any],
) -> dict[str, Any]:
    output_path = Path(output_dir)
    if output_path.exists():
        shutil.rmtree(output_path)
    output_path.mkdir(parents=True)
    diagnostics_dir = output_path / "diagnostics"
    diagnostics_dir.mkdir()

    atomic_write_json(output_path / "topic_summary.json", result.topic_summary)
    atomic_write_json(output_path / "tick_curves.json", result.curves)
    atomic_write_json(output_path / "ledger.json", result.ledger)
    atomic_write_bytes(output_path / "rejects.jsonl", _reject_lines(result.rejected))
    atomic_write_json(output_path / "oracle_comparison.json", oracle_report)

    diagnostics = build_diagnostics(result)
    diagnostic_index: dict[str, Any] = {
        "schema_version": "1.0",
        "scenario": result.scenario,
        "topics": [],
    }
    for topic, diagnostic in diagnostics.items():
        slug = topic_slug(topic)
        relative = f"diagnostics/{slug}.json"
        atomic_write_json(output_path / relative, diagnostic)
        diagnostic_index["topics"].append(
            {
                "topic": topic,
                "slug": slug,
                "path": relative,
                "peak_backlog": diagnostic["operator_signals"]["peak_backlog"],
                "peak_lag_ticks": diagnostic["operator_signals"]["peak_lag_ticks"],
                "drop_events": diagnostic["operator_signals"]["drop_events"],
                "decision_hint": diagnostic["operator_signals"]["decision_hint"],
            }
        )
    diagnostic_index["topics"].sort(key=lambda entry: entry["topic"])
    atomic_write_json(diagnostics_dir / "index.json", diagnostic_index)

    file_names = [
        "topic_summary.json",
        "tick_curves.json",
        "ledger.json",
        "rejects.jsonl",
        "oracle_comparison.json",
        "diagnostics/index.json",
    ]
    for topic in sorted(diagnostics):
        file_names.append(f"diagnostics/{topic_slug(topic)}.json")
    manifest = {
        "schema_version": "1.0",
        "scenario": result.scenario,
        "scenario_fingerprint": scenario_fingerprint,
        "horizon_ticks": result.horizon_ticks,
        "next_tick": result.next_tick,
        "accepted_event_count": result.topic_summary["accepted_event_count"],
        "rejected_event_count": result.topic_summary["rejected_event_count"],
        "oracle_ok": bool(oracle_report["ok"]),
        "files": {
            name: sha256_file(output_path / name) for name in file_names
        },
    }
    atomic_write_json(output_path / "manifest.json", manifest)
    return manifest


def load_diagnostic(output_dir: str | Path, topic: str) -> dict[str, Any]:
    path = Path(output_dir) / "diagnostics" / f"{topic_slug(topic)}.json"
    if not path.exists():
        raise FileNotFoundError(f"no diagnostic for topic {topic!r}: {path}")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)

