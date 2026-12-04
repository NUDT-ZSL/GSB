"""Seeded batch append and incremental-versus-full decision comparison."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import format_hhmm
from .db import (
    batch_exists,
    clone_database_with_indexes,
    connect,
    create_schema,
    ingest_records,
    list_rejections,
    record_batch,
)
from .generator import generate_incremental_batch, write_jsonl
from .selection import select_period
from .stats import build_period_stats, build_stats_document


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _score_by_index(selection: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        item["index_id"]: item
        for item in selection["candidate_ranking"]
    }


def _breakdown(score: dict[str, Any]) -> dict[str, Any]:
    return {
        "read_cost": score["read_cost"],
        "read_components": score["read_components"],
        "maintenance_cost": score["maintenance_cost"],
        "weighted_read_cost": score["weighted_read_cost"],
        "weighted_maintenance_cost": score["weighted_maintenance_cost"],
        "total_cost": score["total_cost"],
        "net_benefit": score["net_benefit"],
    }


def run_incremental(out_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    base_db = out_dir / "events.db"
    base_stats_path = out_dir / "period_stats.json"
    base_selection_path = out_dir / "selection.json"
    if not base_db.exists() or not base_stats_path.exists() or not base_selection_path.exists():
        raise RuntimeError(
            "Base pipeline artifacts are missing; run `python3 run.py all` first."
        )

    old_stats_document = _load_json(base_stats_path)
    old_selection_document = _load_json(base_selection_path)
    target_db = out_dir / "events_incremental.db"
    indexed_target = out_dir / "indexed_incremental.db"
    if target_db.exists():
        target_db.unlink()
    if indexed_target.exists():
        indexed_target.unlink()
    target_db.write_bytes(base_db.read_bytes())

    with closing(connect(target_db)) as conn:
        create_schema(conn)
        last_seq = int(
            conn.execute("SELECT MAX(arrival_seq) AS seq FROM events").fetchone()["seq"] or 0
        )
        batch = generate_incremental_batch(config, last_seq + 1)
        batch_path = out_dir / "stream" / "incremental_batch.jsonl"
        probe_path = out_dir / "stream" / "incremental_probes.jsonl"
        write_jsonl(batch_path, batch["events"])
        write_jsonl(probe_path, batch["probes"])

        if batch_exists(conn, batch["batch_id"]):
            raise RuntimeError(
                f"incremental batch {batch['batch_id']} already exists in copied database"
            )

        ingest_result = ingest_records(
            conn,
            list(batch["events"]) + list(batch["probes"]),
            config,
        )
        batch_rows = conn.execute(
            """
            SELECT period_id, MIN(arrival_seq) AS min_seq,
                   MAX(arrival_seq) AS max_seq, COUNT(*) AS row_count
            FROM events
            WHERE batch_id = ?
            GROUP BY period_id
            ORDER BY period_id
            """,
            (batch["batch_id"],),
        ).fetchall()
        affected_periods = [row["period_id"] for row in batch_rows]
        record_batch(
            conn,
            batch["batch_id"],
            batch["seed"],
            batch["start_arrival_seq"],
            batch["last_arrival_seq"],
            len(ingest_result["accepted"]),
            len(ingest_result["rejected"]),
            affected_periods,
            str(batch_path.relative_to(out_dir)),
            str(probe_path.relative_to(out_dir)),
        )
        incremental_rejections = [
            rejection
            for rejection in list_rejections(conn)
            if rejection["batch_id"].startswith(batch["batch_id"])
        ]
        target_db_abs = target_db

    clone_database_with_indexes(
        target_db_abs,
        indexed_target,
        config["index_candidates"],
    )

    conn = sqlite3.connect(target_db_abs)
    conn.row_factory = sqlite3.Row
    try:
        old_period_stats = {
            item["period_id"]: item
            for item in old_stats_document["periods"]
        }
        old_selections = {
            item["period_id"]: item
            for item in old_selection_document["periods"]
        }
        incremental_periods = []
        incremental_selections = []
        for period in config["periods"]:
            period_id = period["id"]
            if period_id in affected_periods:
                period_stats = build_period_stats(conn, config, period)
                selection = select_period(period_stats, config)
                selection["period_name"] = period["name"]
                selection["period_label"] = period["label"]
                selection["decision_source"] = "recomputed_affected_period"
            else:
                period_stats = old_period_stats[period_id]
                selection = old_selections[period_id]
                selection["period_name"] = period["name"]
                selection["period_label"] = period["label"]
                selection["decision_source"] = "reused_old_decision"
            incremental_periods.append(period_stats)
            incremental_selections.append(selection)

        full_stats_document = build_stats_document(
            conn,
            config,
            source_db="events_incremental.db",
        )
        full_selections = {}
        for period_stats in full_stats_document["periods"]:
            selection = select_period(
                period_stats,
                config,
            )
            period = next(
                item for item in config["periods"]
                if item["id"] == period_stats["period_id"]
            )
            selection["period_name"] = period["name"]
            selection["period_label"] = period["label"]
            selection["decision_source"] = "full_recomputation"
            full_selections[period_stats["period_id"]] = selection
    finally:
        conn.close()

    affected_rows = {
        row["period_id"]: row
        for row in batch_rows
    }
    candidate_order = {
        candidate["id"]: candidate["declared_order"]
        for candidate in config["index_candidates"]
    }
    comparisons = []
    first_divergence: dict[str, Any] | None = None
    for period in config["periods"]:
        period_id = period["id"]
        incremental_selection = next(
            item for item in incremental_selections if item["period_id"] == period_id
        )
        full_selection = full_selections[period_id]
        inc_scores = _score_by_index(incremental_selection)
        full_scores = _score_by_index(full_selection)
        candidate_diffs = []
        for candidate in config["index_candidates"]:
            index_id = candidate["id"]
            inc = inc_scores[index_id]
            full = full_scores[index_id]
            same_cost = (
                abs(inc["read_cost"] - full["read_cost"]) <= 1e-8
                and abs(inc["maintenance_cost"] - full["maintenance_cost"]) <= 1e-8
                and abs(inc["total_cost"] - full["total_cost"]) <= 1e-8
            )
            candidate_diffs.append(
                {
                    "index_id": index_id,
                    "declared_order": candidate_order[index_id],
                    "same_cost": same_cost,
                    "incremental": _breakdown(inc),
                    "full": _breakdown(full),
                    "delta_total_cost": round(
                        inc["total_cost"] - full["total_cost"], 8
                    ),
                }
            )
        final_same = (
            incremental_selection["final_selected"]
            == full_selection["final_selected"]
        )
        differing_candidates = [
            item for item in candidate_diffs if not item["same_cost"]
        ]
        period_same = final_same and not differing_candidates
        if not period_same and first_divergence is None:
            if not final_same:
                inc_set = set(incremental_selection["final_selected"])
                full_set = set(full_selection["final_selected"])
                differing_ids = sorted(
                    inc_set ^ full_set,
                    key=lambda index_id: candidate_order[index_id],
                )
                candidate_id = differing_ids[0]
                reason = "final_selection_diff"
            else:
                candidate_id = differing_candidates[0]["index_id"]
                reason = "candidate_cost_diff"
            first_divergence = {
                "period_id": period_id,
                "candidate_id": candidate_id,
                "reason": reason,
                "incremental_selection": incremental_selection["final_selected"],
                "full_selection": full_selection["final_selected"],
                "incremental_cost": _score_by_index(incremental_selection)[candidate_id],
                "full_cost": _score_by_index(full_selection)[candidate_id],
            }
        comparisons.append(
            {
                "period_id": period_id,
                "affected": period_id in affected_periods,
                "incremental_final_selected": incremental_selection["final_selected"],
                "full_final_selected": full_selection["final_selected"],
                "same_final_selection": final_same,
                "same_all_candidate_costs": not differing_candidates,
                "same": period_same,
                "candidate_diffs": candidate_diffs,
            }
        )

    affected_mapping = []
    for period_id in affected_periods:
        period = next(item for item in config["periods"] if item["id"] == period_id)
        row = affected_rows[period_id]
        affected_mapping.append(
            {
                "period_id": period_id,
                "period_name": period["name"],
                "boundary": {
                    "start": period["start"],
                    "end": period["end"],
                    "start_hhmm": format_hhmm(period["start"]),
                    "end_hhmm": format_hhmm(period["end"]),
                },
                "added_rows": int(row["row_count"]),
                "arrival_seq_range": {
                    "min": int(row["min_seq"]),
                    "max": int(row["max_seq"]),
                },
                "selection": next(
                    item for item in incremental_selections
                    if item["period_id"] == period_id
                )["final_selected"],
            }
        )

    incremental_stats_document = {
        "source_db": "events_incremental.db",
        "seed": config["seed"],
        "periods": incremental_periods,
        "ingest": full_stats_document["ingest"],
    }
    incremental_selection_document = {
        "seed": config["seed"],
        "input_source": "affected periods recomputed; unaffected periods reused",
        "periods": incremental_selections,
    }
    full_selection_document = {
        "seed": config["seed"],
        "input_source": "full recomputation from events_incremental.db",
        "periods": [
            full_selections[period["id"]] for period in config["periods"]
        ],
    }
    document = {
        "seed": config["seed"],
        "batch": {
            "batch_id": batch["batch_id"],
            "seed": batch["seed"],
            "start_arrival_seq": batch["start_arrival_seq"],
            "last_arrival_seq": batch["last_arrival_seq"],
            "accepted_rows": len(ingest_result["accepted"]),
            "rejected_rows": len(ingest_result["rejected"]),
            "affected_periods": affected_periods,
            "unaffected_periods": [
                period["id"] for period in config["periods"]
                if period["id"] not in affected_periods
            ],
            "rejections": incremental_rejections,
            "affected_period_mapping": affected_mapping,
        },
        "recomputed_periods": affected_periods,
        "reused_periods": [
            period["id"] for period in config["periods"]
            if period["id"] not in affected_periods
        ],
        "comparison": comparisons,
        "first_divergence": first_divergence,
        "consistent": first_divergence is None,
    }
    return {
        "document": document,
        "incremental_stats": incremental_stats_document,
        "incremental_selection": incremental_selection_document,
        "full_selection": full_selection_document,
    }
