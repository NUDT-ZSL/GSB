from __future__ import annotations

import os
import signal
from pathlib import Path
from typing import Any

from .accounting import build_accounts
from .loader import Bundle, load_bundle
from .state_machine import analyze_connection
from .store import StateStore
from .util import write_json


def analyze_bundle(
    bundle: Bundle,
    store: StateStore | None = None,
    run_id: str | None = None,
    resume: bool = True,
    fault_after_migration: str | None = None,
    fault_after_connection: str | None = None,
) -> dict[str, Any]:
    if store is not None:
        run_id = run_id or f"run-{bundle.fingerprint[:16]}"
        store.initialize_run(run_id, bundle.fingerprint, bundle.config)
    else:
        run_id = run_id or "in-memory"

    completed_results: dict[str, dict[str, Any]] = {}
    skipped_completed: list[str] = []
    if store is not None and resume:
        for result in store.load_completed_results(run_id):
            completed_results[result["connection_id"]] = result
        skipped_completed = store.completed_connection_ids(run_id)

    results: list[dict[str, Any]] = []
    for order, connection in enumerate(bundle.connections):
        connection_id = connection["connection_id"]
        if connection_id in completed_results:
            results.append(completed_results[connection_id])
            continue

        def on_migration_update(migration: dict[str, Any]) -> None:
            if store is not None:
                store.upsert_migration(run_id, migration)
            if fault_after_migration and migration["migration_id"] == fault_after_migration:
                os.kill(os.getpid(), signal.SIGKILL)

        result = analyze_connection(bundle, connection, on_migration_update)
        if store is not None:
            store.commit_connection(run_id, order, result)
        if fault_after_connection == connection_id:
            os.kill(os.getpid(), signal.SIGKILL)
        results.append(result)

    trajectory_connections = [
        {key: value for key, value in result.items() if key != "stream_decisions"}
        for result in results
    ]
    all_decisions = [decision for result in results for decision in result["stream_decisions"]]
    trajectory = {
        "schema_version": 1,
        "seed": bundle.expected.get("seed") if bundle.expected else None,
        "input_fingerprint": bundle.fingerprint,
        "config": bundle.config,
        "connection_count": len(results),
        "migration_total": sum(len(result["migrations"]) for result in results),
        "connections": trajectory_connections,
    }
    decisions_report = {
        "schema_version": 1,
        "input_fingerprint": bundle.fingerprint,
        "stream_count": len(all_decisions),
        "streams": all_decisions,
    }
    accounts = build_accounts(bundle, results)

    if store is not None:
        store.replace_accounts(run_id, accounts)
        store.mark_run_completed(run_id)

    return {
        "run_id": run_id,
        "skipped_completed_connections": skipped_completed,
        "results": results,
        "trajectory": trajectory,
        "decisions": decisions_report,
        "accounts": accounts,
    }


def persist_analysis(output_dir: str | Path, analysis: dict[str, Any]) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    paths = {
        "trajectory": write_json(output / "migration_trajectory.json", analysis["trajectory"]),
        "decisions": write_json(output / "stream_decisions.json", analysis["decisions"]),
        "accounts": write_json(output / "artifact_accounts.json", analysis["accounts"]),
        "summary": write_json(
            output / "analysis_summary.json",
            {
                "run_id": analysis["run_id"],
                "input_fingerprint": analysis["trajectory"]["input_fingerprint"],
                "connection_count": analysis["trajectory"]["connection_count"],
                "migration_total": analysis["trajectory"]["migration_total"],
                "stream_count": analysis["decisions"]["stream_count"],
                "skipped_completed_connections": analysis["skipped_completed_connections"],
                "totals": analysis["accounts"]["totals"],
                "operational_recommendation": analysis["accounts"]["operational_recommendation"],
            },
        ),
    }
    return paths


def run_pipeline(
    input_dir: str | Path,
    output_dir: str | Path,
    state_dir: str | Path | None = None,
    resume: bool = True,
    use_store: bool = True,
    fault_after_migration: str | None = None,
    fault_after_connection: str | None = None,
) -> tuple[Bundle, dict[str, Any], StateStore | None]:
    bundle = load_bundle(input_dir)
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    store: StateStore | None = None
    if use_store:
        state_root = Path(state_dir) if state_dir else output / "state"
        store_path = state_root / "h3_resume.sqlite3"
        store = StateStore(store_path)
    try:
        analysis = analyze_bundle(
            bundle,
            store=store,
            resume=resume,
            fault_after_migration=fault_after_migration,
            fault_after_connection=fault_after_connection,
        )
        persist_analysis(output, analysis)
        if store is not None:
            store.export_debug_snapshot(analysis["run_id"], output / "store_snapshot.json")
        return bundle, analysis, store
    finally:
        if store is not None:
            store.close()
