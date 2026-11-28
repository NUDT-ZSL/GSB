"""End-to-end run orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .generator import load_events
from .persistence import SQLiteStore
from .pipeline import (
    finalize_result,
    mapping_payload,
    process_incremental,
)
from .report import build_trace_report
from .topology import load_topology
from .validation import validate_input, validate_plan_result


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def execute_run(
    events_path: str | Path,
    topology_path: str | Path,
    out_dir: str | Path,
    *,
    seed: int = 42,
    variant: str = "",
    window_width: float | None = None,
    threshold: float | None = None,
) -> dict[str, Any]:
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    events = load_events(events_path)
    topology = load_topology(topology_path)
    input_validation = validate_input(events, topology, variant=variant or topology.raw.get("variant", ""))

    incremental = process_incremental(
        events,
        topology,
        window_width=window_width,
        threshold=threshold,
    )
    result = finalize_result(
        incremental,
        topology,
        event_count=len(events),
        seed=seed,
        variant=variant or topology.raw.get("variant", ""),
        window_width=window_width,
        threshold=threshold,
    )

    db_path = out_path / "analysis.sqlite"
    with SQLiteStore(db_path) as store:
        store.persist(
            events,
            incremental["clusters"],
            meta=result["meta"],
            late_records=result["late_records"],
            split_records=result["splits"],
        )
        coverage = store.coverage_report()
        plan_validation = validate_plan_result(result, events, topology, coverage=coverage)
        trace_report = build_trace_report(
            result,
            store,
            input_validation=input_validation,
            plan_validation=plan_validation,
            coverage=coverage,
        )

    _write_json(out_path / "analysis.json", result)
    _write_json(out_path / "timeline.json", result["timeline"])
    _write_json(out_path / "timeline_lanes.json", result["timeline_index"])
    _write_json(out_path / "mapping.json", mapping_payload(incremental["clusters"]))
    _write_json(out_path / "splits.json", result["splits"])
    _write_json(out_path / "late_records.json", result["late_records"])
    _write_json(out_path / "input_validation.json", input_validation)
    _write_json(out_path / "run_validation.json", plan_validation)
    _write_json(out_path / "coverage.json", coverage)
    (out_path / "trace_report.txt").write_text(trace_report, encoding="utf-8")

    return {
        "result": result,
        "input_validation": input_validation,
        "run_validation": plan_validation,
        "coverage": coverage,
        "trace_report": trace_report,
        "paths": {
            "out_dir": str(out_path),
            "analysis": str(out_path / "analysis.json"),
            "timeline": str(out_path / "timeline.json"),
            "timeline_lanes": str(out_path / "timeline_lanes.json"),
            "mapping": str(out_path / "mapping.json"),
            "database": str(db_path),
            "trace_report": str(out_path / "trace_report.txt"),
            "input_validation": str(out_path / "input_validation.json"),
            "run_validation": str(out_path / "run_validation.json"),
        },
    }
