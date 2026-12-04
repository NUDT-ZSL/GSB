"""End-to-end orchestration of generation, analysis, and verification."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import build_config, format_hhmm
from .db import (
    clone_database_with_indexes,
    connect,
    create_schema,
    ingest_records,
    record_batch,
)
from .generator import generate_base_events, read_jsonl, write_jsonl
from .incremental import run_incremental
from .reporting import build_report, render_markdown
from .selection import select_all_periods
from .stats import build_stats_document, verify_stats
from .switching import build_switch_plan
from .verify import verify_configs


OUTPUT_FILES = [
    "config.json",
    "period_stats.json",
    "consistency.json",
    "selection.json",
    "final_config.json",
    "switch_plan.json",
    "verification.json",
    "report.json",
    "report.md",
    "incremental.json",
    "period_stats_incremental.json",
    "selection_incremental.json",
    "selection_full_incremental.json",
    "verification_incremental.json",
    "events.db",
    "events.db-journal",
    "indexed.db",
    "events_incremental.db",
    "indexed_incremental.db",
]


def write_json(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _reset_outputs(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in OUTPUT_FILES:
        path = out_dir / name
        if path.exists():
            path.unlink()
    stream_dir = out_dir / "stream"
    if stream_dir.exists():
        for path in stream_dir.iterdir():
            if path.is_file():
                path.unlink()


def generate_base_artifacts(out_dir: Path, seed: int,
                            reset: bool = True) -> dict[str, Any]:
    if reset:
        _reset_outputs(out_dir)
    config = build_config(seed)
    write_json(out_dir / "config.json", config)

    batch = generate_base_events(config)
    base_path = out_dir / "stream" / "base_events.jsonl"
    probe_path = out_dir / "stream" / "base_audit_probes.jsonl"
    write_jsonl(base_path, batch["events"])
    write_jsonl(probe_path, batch["probes"])
    events = read_jsonl(base_path)
    probes = read_jsonl(probe_path)

    events_db = out_dir / "events.db"
    if events_db.exists():
        events_db.unlink()
    with closing(connect(events_db)) as conn:
        create_schema(conn)
        ingest_result = ingest_records(conn, events + probes, config)
        affected_periods = [
            period["id"] for period in config["periods"]
            if period["planned_record_count"] > 0
        ]
        record_batch(
            conn,
            "base",
            batch["seed"],
            1,
            batch["last_arrival_seq"],
            len(ingest_result["accepted"]),
            len(ingest_result["rejected"]),
            affected_periods,
            str(base_path.relative_to(out_dir)),
            str(probe_path.relative_to(out_dir)),
        )

    clone_database_with_indexes(
        out_dir / "events.db",
        out_dir / "indexed.db",
        config["index_candidates"],
    )
    return {
        "config": config,
        "generated_records": len(batch["events"]),
        "last_arrival_seq": batch["last_arrival_seq"],
        "rejected": len(ingest_result["rejected"]),
        "period_counts": batch["period_counts"],
    }


def _build_final_config(config: dict[str, Any],
                        selection_document: dict[str, Any],
                        switch_plan: dict[str, Any]) -> dict[str, Any]:
    periods = []
    for selection in selection_document["periods"]:
        period = next(
            item for item in config["periods"]
            if item["id"] == selection["period_id"]
        )
        periods.append(
            {
                "period_id": period["id"],
                "period_name": period["name"],
                "period_label": period["label"],
                "boundary": {
                    "start": period["start"],
                    "end": period["end"],
                    "start_hhmm": format_hhmm(period["start"]),
                    "end_hhmm": format_hhmm(period["end"]),
                },
                "indexes": selection["final_selected"],
                "fallback_templates": selection["coverage"]["full_scan_fallbacks"],
                "pruned_indexes": selection["pruned"],
                "eliminations": selection["eliminations"],
                "template_routes": selection["coverage"]["template_routes"],
            }
        )
    return {
        "seed": config["seed"],
        "tie_break": "declared candidate order",
        "periods": periods,
        "switch_plan": switch_plan,
    }


def analyze_base_artifacts(out_dir: Path) -> dict[str, Any]:
    config = load_json(out_dir / "config.json")
    with closing(connect(out_dir / "events.db")) as conn:
        stats_document = build_stats_document(
            conn,
            config,
            source_db="events.db",
        )
        consistency = verify_stats(conn, config, stats_document)
    stats_document["consistency"] = consistency
    write_json(out_dir / "period_stats.json", stats_document)
    write_json(out_dir / "consistency.json", consistency)
    if not consistency["passed"]:
        raise RuntimeError("period statistics failed SQL consistency check")

    selection_document = select_all_periods(stats_document, config)
    write_json(out_dir / "selection.json", selection_document)

    with closing(connect(out_dir / "events.db")) as conn:
        switch_plan = build_switch_plan(
            conn,
            stats_document,
            selection_document,
            config,
        )
    write_json(out_dir / "switch_plan.json", switch_plan)
    final_config = _build_final_config(config, selection_document, switch_plan)
    write_json(out_dir / "final_config.json", final_config)

    verification = verify_configs(
        out_dir / "events.db",
        out_dir / "indexed.db",
        stats_document,
        selection_document,
        config,
    )
    write_json(out_dir / "verification.json", verification)
    if not verification["all_match"]:
        raise RuntimeError("selected configurations differ from no-index scans")

    report = build_report(
        config,
        stats_document,
        selection_document,
        verification,
        incremental=None,
    )
    write_json(out_dir / "report.json", report)
    (out_dir / "report.md").write_text(
        render_markdown(report, config, selection_document, switch_plan),
        encoding="utf-8",
    )
    return {
        "config": config,
        "stats_document": stats_document,
        "selection_document": selection_document,
        "switch_plan": switch_plan,
        "verification": verification,
    }


def run_incremental_artifacts(out_dir: Path) -> dict[str, Any]:
    config = load_json(out_dir / "config.json")
    result = run_incremental(out_dir, config)
    write_json(out_dir / "incremental.json", result["document"])
    write_json(
        out_dir / "period_stats_incremental.json",
        result["incremental_stats"],
    )
    write_json(
        out_dir / "selection_incremental.json",
        result["incremental_selection"],
    )
    write_json(
        out_dir / "selection_full_incremental.json",
        result["full_selection"],
    )
    verification_incremental = verify_configs(
        out_dir / "events_incremental.db",
        out_dir / "indexed_incremental.db",
        result["incremental_stats"],
        result["incremental_selection"],
        config,
    )
    write_json(out_dir / "verification_incremental.json", verification_incremental)
    if not verification_incremental["all_match"]:
        raise RuntimeError("incremental selected configurations differ from no-index scans")
    return result


def rebuild_report(out_dir: Path, incremental_document: dict[str, Any] | None) -> None:
    config = load_json(out_dir / "config.json")
    stats_document = load_json(out_dir / "period_stats.json")
    selection_document = load_json(out_dir / "selection.json")
    verification = load_json(out_dir / "verification.json")
    switch_plan = load_json(out_dir / "switch_plan.json")
    report = build_report(
        config,
        stats_document,
        selection_document,
        verification,
        incremental=incremental_document,
    )
    write_json(out_dir / "report.json", report)
    (out_dir / "report.md").write_text(
        render_markdown(report, config, selection_document, switch_plan),
        encoding="utf-8",
    )


def run_all(out_dir: Path, seed: int) -> dict[str, Any]:
    base = generate_base_artifacts(out_dir, seed, reset=True)
    analysis = analyze_base_artifacts(out_dir)
    incremental_result = run_incremental_artifacts(out_dir)
    rebuild_report(out_dir, incremental_result["document"])
    return {
        "seed": seed,
        "generated_records": base["generated_records"],
        "rejected_probes": base["rejected"],
        "periods": len(analysis["config"]["periods"]),
        "verification_all_match": analysis["verification"]["all_match"],
        "incremental_consistent": incremental_result["document"]["consistent"],
        "output_dir": str(out_dir),
    }


def run_verify(out_dir: Path) -> dict[str, Any]:
    config = load_json(out_dir / "config.json")
    stats_document = load_json(out_dir / "period_stats.json")
    selection_document = load_json(out_dir / "selection.json")
    verification = verify_configs(
        out_dir / "events.db",
        out_dir / "indexed.db",
        stats_document,
        selection_document,
        config,
    )
    write_json(out_dir / "verification.json", verification)
    return verification


def run_incremental_only(out_dir: Path) -> dict[str, Any]:
    config = load_json(out_dir / "config.json")
    result = run_incremental(out_dir, config)
    write_json(out_dir / "incremental.json", result["document"])
    write_json(out_dir / "period_stats_incremental.json", result["incremental_stats"])
    write_json(out_dir / "selection_incremental.json", result["incremental_selection"])
    write_json(
        out_dir / "selection_full_incremental.json",
        result["full_selection"],
    )
    verification_incremental = verify_configs(
        out_dir / "events_incremental.db",
        out_dir / "indexed_incremental.db",
        result["incremental_stats"],
        result["incremental_selection"],
        config,
    )
    write_json(out_dir / "verification_incremental.json", verification_incremental)
    rebuild_report(out_dir, result["document"])
    return result
