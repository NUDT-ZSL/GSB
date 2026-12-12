from __future__ import annotations

import itertools
import json
import os
import resource
import sqlite3
import time
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .catalog import CatalogHistory, normalize_change, normalize_generation
from .common import (
    discover_inputs,
    peak_rss_mib,
    read_json,
    read_json_records,
    utc_now,
    write_json,
    write_jsonl,
)
from .querying import adjudicate_query, execute_query, normalize_query
from .store import build_database, constraint_violation_counts, create_audit_tables


_WORKER_STATE = threading.local()


def _worker_connection(db_path: str | Path) -> sqlite3.Connection:
    connection = getattr(_WORKER_STATE, "connection", None)
    if connection is None:
        connection = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA temp_store=MEMORY")
        worker_cache_kb = int(os.environ.get("ORAL_AUDIT_WORKER_CACHE_KB", "4096"))
        connection.execute(f"PRAGMA cache_size=-{worker_cache_kb}")
        _WORKER_STATE.connection = connection
    return connection


def _process_query_chunk_item(
    item: tuple[int, dict[str, Any], CatalogHistory, dict[str, dict[str, Any]], str | Path],
) -> tuple[int, str, dict[str, Any], dict[str, Any] | None]:
    occurrence_id, raw_query, history, constraint_status, db_path = item
    query = normalize_query(raw_query, occurrence_id)
    decision = adjudicate_query(query, history, constraint_status)
    result_record: dict[str, Any] | None = None
    if decision["status"] == "executable":
        connection = _worker_connection(db_path)
        executed = execute_query(connection, query, decision)
        result_record = {
            "occurrence_id": occurrence_id,
            "query_id": query["query_id"],
            "accepted_at": query["accepted_at"],
            "bound_generation_seq": decision["bound_generation_seq"],
            "bound_generation_id": decision["bound_generation_id"],
            "row_count": len(executed["group_rows"]),
            "group_rows": executed["group_rows"],
            "sql": executed["sql"],
            "params": executed["params"],
        }
    return occurrence_id, query["query_id"], decision, result_record


def load_schema_bundle(inputs: dict[str, Path]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    generation_path = inputs.get("generations")
    change_path = inputs.get("changes")
    if generation_path is None or not Path(generation_path).exists():
        raise FileNotFoundError("generation release list is required")
    if change_path is None or not Path(change_path).exists():
        raise FileNotFoundError("schema change stream is required")
    generations = [normalize_generation(record, index) for index, record in enumerate(read_json_records(generation_path))]
    changes = [normalize_change(record, index) for index, record in enumerate(read_json_records(change_path))]
    initial_catalog = read_json(inputs.get("initial_catalog"), default=None) if inputs.get("initial_catalog") else None
    if initial_catalog is None:
        from .catalog import INITIAL_CATALOG

        initial_catalog = INITIAL_CATALOG
    return generations, changes, initial_catalog


def _signature(decision: dict[str, Any]) -> str:
    payload = {
        "bound": decision["bound_generation_seq"],
        "status": decision["status"],
        "category": decision["decision_category"],
        "blocking": decision["blocking_change_id"],
        "basis": decision["basis_change_ids"],
        "resolved": decision["resolved_columns"],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def run_pipeline(
    input_dir: str | Path,
    output_dir: str | Path,
    explicit_inputs: dict[str, str | Path] | None = None,
    workers: int | None = None,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    started_at = time.perf_counter()
    worker_count = int(workers or os.environ.get("ORAL_AUDIT_WORKERS") or min(8, os.cpu_count() or 1))
    worker_count = max(1, min(worker_count, 16))

    inputs = discover_inputs(input_dir)
    if explicit_inputs:
        for role, path in explicit_inputs.items():
            if path is not None:
                inputs[role] = Path(path)

    generations, changes, initial_catalog = load_schema_bundle(inputs)
    history = CatalogHistory(generations, changes, initial_catalog).build()
    catalog_path = output / "generation_catalogs.jsonl"
    write_jsonl(catalog_path, history.catalog_records())
    catalog_seconds = time.perf_counter() - started_at

    db_path = output / "adjudication.sqlite3"
    database_started = time.perf_counter()
    conn, fact_counts = build_database(inputs, db_path)
    create_audit_tables(conn)
    constraint_status = constraint_violation_counts(conn, history)
    database_seconds = time.perf_counter() - database_started

    adjudication_path = output / "adjudications.jsonl"
    result_path = output / "query_results.jsonl"
    lookup_path = output / "query_lookup.jsonl"
    impact_ledger_path = output / "change_impact.jsonl"
    account_path = output / "impact_account.json"
    rejection_path = output / "rejection_summary.json"
    metrics_path = output / "run_metrics.json"
    manifest_path = output / "pipeline_manifest.json"

    counts = Counter()
    category_counts = Counter()
    signature_cache: dict[str, str] = {}
    duplicate_conflict_count = 0
    executable_result_rows = 0

    conn.execute("BEGIN")
    query_started = time.perf_counter()
    with adjudication_path.open("w", encoding="utf-8") as adjudication_handle, result_path.open("w", encoding="utf-8") as result_handle:
        query_stream = enumerate(read_json_records(inputs["queries"]), start=1)
        chunk_size = 1024
        last_commit_occurrence = 0
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="audit-query") as executor:
            while True:
                chunk = list(itertools.islice(query_stream, chunk_size))
                if not chunk:
                    break
                tasks = [
                    (occurrence_id, raw_query, history, constraint_status, db_path)
                    for occurrence_id, raw_query in chunk
                ]
                processed_chunk = list(executor.map(_process_query_chunk_item, tasks))
                decision_rows: list[tuple[Any, ...]] = []
                primary_rows: list[tuple[Any, ...]] = []
                affected_rows: list[tuple[Any, ...]] = []
                for occurrence_id, query_id, decision, result_record in processed_chunk:
                    signature = _signature(decision)
                    previous_signature = signature_cache.get(query_id)
                    duplicate_conflict = 0
                    if previous_signature is not None and previous_signature != signature:
                        duplicate_conflict = 1
                        duplicate_conflict_count += 1
                    signature_cache[query_id] = signature

                    counts["query_requests"] += 1
                    category_counts[decision["decision_category"]] += 1
                    if decision["status"] == "executable":
                        counts["executable"] += 1
                        result_handle.write(json.dumps(result_record, ensure_ascii=False, separators=(",", ":")) + "\n")
                        executable_result_rows += int(result_record["row_count"])
                    else:
                        counts["rejected"] += 1
                        counts[f"rejected_{decision['decision_category']}"] += 1

                    decision_record = dict(decision)
                    decision_record["source_line"] = occurrence_id
                    decision_record["duplicate_conflict"] = duplicate_conflict
                    adjudication_handle.write(json.dumps(decision_record, ensure_ascii=False, separators=(",", ":")) + "\n")

                    decision_rows.append(
                        (
                            occurrence_id,
                            query_id,
                            occurrence_id,
                            decision["bound_generation_seq"],
                            decision["bound_generation_id"],
                            decision["status"],
                            decision["decision_category"],
                            decision["blocking_change_id"],
                            json.dumps(decision["basis_change_ids"], ensure_ascii=False),
                            signature,
                            duplicate_conflict,
                            json.dumps(decision_record, ensure_ascii=False),
                        )
                    )
                    if decision["blocking_change_id"]:
                        primary_rows.append((decision["blocking_change_id"], occurrence_id, query_id))
                    for change_id in decision["affected_change_ids"]:
                        relation = "blocking" if change_id == decision["blocking_change_id"] else "reference"
                        affected_rows.append((change_id, occurrence_id, query_id, relation))
                conn.executemany(
                    """
                    INSERT INTO decision_record (
                        occurrence_id, query_id, line_number, bound_generation_seq, bound_generation_id,
                        status, decision_category, blocking_change_id, basis_change_ids_json,
                        signature, duplicate_conflict, decision_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    decision_rows,
                )
                conn.executemany(
                    "INSERT OR IGNORE INTO impact_primary(change_id, occurrence_id, query_id) VALUES (?, ?, ?)",
                    primary_rows,
                )
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO impact_affected(change_id, occurrence_id, query_id, relation)
                    VALUES (?, ?, ?, ?)
                    """,
                    affected_rows,
                )
                conn.commit()
                conn.execute("BEGIN")
    conn.commit()
    query_seconds = time.perf_counter() - query_started
    export_started = time.perf_counter()

    with lookup_path.open("w", encoding="utf-8") as lookup_handle:
        lookup_cursor = conn.execute(
        """
        SELECT d.decision_json
        FROM decision_record AS d
        JOIN (
            SELECT query_id, MIN(occurrence_id) AS first_occurrence
            FROM decision_record
            GROUP BY query_id
        ) AS first ON first.first_occurrence = d.occurrence_id
        ORDER BY d.occurrence_id
        """
        )
        for row in lookup_cursor:
            decision = json.loads(row["decision_json"])
            lookup_handle.write(
                json.dumps({"query_id": decision["query_id"], "decision": decision}, ensure_ascii=False, separators=(",", ":")) + "\n"
            )

    total_blocked_requests = 0
    total_affected_requests = 0
    changes_with_blockers = 0
    with impact_ledger_path.open("w", encoding="utf-8") as ledger_handle:
        for change in changes:
            change_id = change["change_id"]
            primary_rows = conn.execute(
                "SELECT occurrence_id, query_id FROM impact_primary WHERE change_id = ? ORDER BY occurrence_id",
                (change_id,),
            ).fetchall()
            affected_rows = conn.execute(
                "SELECT occurrence_id, query_id, relation FROM impact_affected WHERE change_id = ? ORDER BY occurrence_id",
                (change_id,),
            ).fetchall()
            blocked_query_ids = [row["query_id"] for row in primary_rows]
            affected_query_ids = [row["query_id"] for row in affected_rows]
            objects = sorted({change["object"] or str(change.get("object_raw") or "")})
            account = {
                "change_id": change_id,
                "seq": change["seq"],
                "generation_seq": change["generation_seq"],
                "generation_id": change["generation_id"],
                "effective_at": change["effective_at"],
                "object": change["object"],
                "objects": objects,
                "op": change["op"],
                "column": change["column"],
                "new_name": change["new_name"],
                "scenario": change.get("scenario"),
                "blocked_request_count": len(primary_rows),
                "blocked_query_ids": blocked_query_ids,
                "distinct_blocked_query_count": len(set(blocked_query_ids)),
                "affected_request_count": len(affected_rows),
                "affected_query_ids": affected_query_ids,
                "distinct_affected_query_count": len(set(affected_query_ids)),
            }
            ledger_handle.write(json.dumps(account, ensure_ascii=False, separators=(",", ":")) + "\n")
            total_blocked_requests += len(primary_rows)
            total_affected_requests += len(affected_rows)
            if primary_rows:
                changes_with_blockers += 1

    distinct_blocked_queries = conn.execute(
        "SELECT COUNT(DISTINCT query_id) FROM impact_primary"
    ).fetchone()[0]
    account = {
        "generated_at": utc_now(),
        "total_changes": len(changes),
        "changes_with_blocked_requests": changes_with_blockers,
        "total_blocked_requests": total_blocked_requests,
        "distinct_blocked_query_ids": int(distinct_blocked_queries),
        "total_affected_change_query_links": total_affected_requests,
        "account_consistency_rule": "blocked_request_count equals decision_record rows whose blocking_change_id is this change",
        "ledger_file": impact_ledger_path.name,
        "accounts": [],
    }
    write_json(account_path, account)
    elapsed_seconds = time.perf_counter() - started_at
    export_seconds = time.perf_counter() - export_started

    rejection_summary = {
        "generated_at": utc_now(),
        "total_query_requests": counts["query_requests"],
        "executable_requests": counts["executable"],
        "rejected_requests": counts["rejected"],
        "duplicate_conflict_count": duplicate_conflict_count,
        "category_counts": dict(category_counts),
        "blocking_change_counts": {
            row["blocking_change_id"]: row["count"]
            for row in conn.execute(
                """
                SELECT blocking_change_id, COUNT(*) AS count
                FROM decision_record
                WHERE blocking_change_id IS NOT NULL
                GROUP BY blocking_change_id
                ORDER BY blocking_change_id
                """
            ).fetchall()
        },
    }
    write_json(rejection_path, rejection_summary)

    peak_rss_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_mib = round(peak_rss_kib / 1024.0, 2)
    resource_combinations = {
        "baseline_180s_384mib": {"seconds_limit": 180, "rss_mib_limit": 384, "ok": elapsed_seconds <= 180 and peak_rss_mib <= 384},
        "low_memory_192mib_300s": {"rss_mib_limit": 192, "seconds_limit": 300, "ok": peak_rss_mib <= 192 and elapsed_seconds <= 300},
        "fast_90s_512mib": {"seconds_limit": 90, "rss_mib_limit": 512, "ok": elapsed_seconds <= 90 and peak_rss_mib <= 512},
    }
    metrics = {
        "generated_at": utc_now(),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "peak_rss_kib": int(peak_rss_kib),
        "peak_rss_mib": peak_rss_mib,
        "stage_seconds": {
            "schema_catalog": round(catalog_seconds, 3),
            "database_build": round(database_seconds, 3),
            "query_adjudication_execution": round(query_seconds, 3),
            "lookup_and_impact_export": round(export_seconds, 3),
        },
        "counts": dict(counts),
        "executable_result_group_rows": executable_result_rows,
        "fact_counts": fact_counts,
        "generation_count": len(generations),
        "change_count": len(changes),
        "unique_query_ids": len(signature_cache),
        "duplicate_conflict_count": duplicate_conflict_count,
        "resource_combinations": resource_combinations,
        "all_three_resource_combinations_ok": all(item["ok"] for item in resource_combinations.values()),
        "output_files": {
            "adjudications": str(adjudication_path),
            "query_results": str(result_path),
            "query_lookup": str(lookup_path),
            "generation_catalogs": str(catalog_path),
            "change_impact": str(impact_ledger_path),
            "impact_account": str(account_path),
            "rejection_summary": str(rejection_path),
            "sqlite": str(db_path),
        },
    }
    write_json(metrics_path, metrics)
    manifest = {
        "generated_at": utc_now(),
        "input_dir": str(input_dir),
        "resolved_inputs": {role: str(path) for role, path in inputs.items()},
        "output_dir": str(output),
        "metrics_file": str(metrics_path),
    }
    write_json(manifest_path, manifest)
    conn.close()
    return metrics
