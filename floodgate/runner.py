"""End-to-end adjudication orchestration."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .align import align_events, load_events
from .blindspots import summarize_blindspots
from .estimator import estimate_all
from .ledger import append_ledger, compute_run_id
from .report import build_report, write_outputs
from .scaler import adjudicate
from .util import sha256_file


def load_scaling(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: scaling declaration must be a JSON object")
    return value


def adjudicate_files(
    *,
    events_path: str | Path,
    scaling_path: str | Path,
    ledger_path: str | Path,
    out_dir: str | Path,
    append_ledger_entries: bool = True,
) -> dict[str, Any]:
    events_path = Path(events_path)
    scaling_path = Path(scaling_path)
    out_dir = Path(out_dir)
    scaling = load_scaling(scaling_path)
    events, alerts, load_info = load_events(events_path, scaling)
    aligned = align_events(events, alerts, scaling)
    estimation = estimate_all(aligned, scaling)
    decision_result = adjudicate(aligned, estimation, scaling)
    blindspots = summarize_blindspots(
        aligned, estimation, decision_result, scaling
    )
    events_hash = sha256_file(events_path)
    scaling_hash = sha256_file(scaling_path)
    run_id = compute_run_id(events_hash, scaling_hash)
    if append_ledger_entries:
        ledger_summary = append_ledger(
            ledger_path,
            run_id=run_id,
            events_hash=events_hash,
            scaling_hash=scaling_hash,
            decisions=decision_result["decisions"],
        )
    else:
        ledger_summary = {
            "path": str(ledger_path),
            "run_id": run_id,
            "appended_entries": 0,
            "existing_entries_for_run": 0,
            "total_entries_for_run": 0,
            "unique_service_tick_keys": 0,
            "duplicate_service_tick_keys": 0,
            "resumed_from": {},
            "resumed_from_tick": None,
            "ignored_corrupt_lines": 0,
            "append_only": True,
        }
    ledger_summary["path"] = str(Path(ledger_path).resolve())
    report = build_report(
        run_id=run_id,
        events_hash=events_hash,
        scaling_hash=scaling_hash,
        aligned=aligned,
        estimation=estimation,
        decision_result=decision_result,
        blindspots=blindspots,
        scaling=scaling,
        scenarios={
            "scenario": scaling.get("scenario"),
            "seed": scaling.get("seed"),
        },
    )
    run_summary = {
        "schema_version": 1,
        "engine_version": report["engine_version"],
        "run_id": run_id,
        "scenario": scaling.get("scenario"),
        "seed": scaling.get("seed"),
        "events_path": str(events_path),
        "scaling_path": str(scaling_path),
        "ledger": ledger_summary,
        "load_warnings": load_info.get("parse_errors", []),
        "report_summary": report["summary"],
        "outputs": {},
    }
    outputs = write_outputs(
        out_dir,
        report=report,
        estimates=estimation["estimates"],
        missing_intervals=aligned["missing_intervals"],
        blindspots=blindspots,
        control_protection=decision_result["control_protection"],
        duplicates=aligned["duplicates"],
        alerts=aligned["alerts"],
        run_summary=run_summary,
    )
    run_summary["outputs"] = outputs
    from .util import atomic_write_json

    atomic_write_json(Path(out_dir) / "run_summary.json", run_summary)
    return {
        "run_id": run_id,
        "report": report,
        "estimates": estimation["estimates"],
        "missing_intervals": aligned["missing_intervals"],
        "blindspots": blindspots,
        "control_protection": decision_result["control_protection"],
        "ledger_summary": ledger_summary,
        "run_summary": run_summary,
        "out_dir": str(out_dir),
    }

