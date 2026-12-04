"""SQLite capacity ledger, resumable batch commits, and replay audit."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .model import (
    InputError,
    canonical_json,
    snapshot_state,
)

SCHEMA_VERSION = 1


def connect(db_path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db(db_path: str | Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(db_path)) as connection:
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.execute("PRAGMA synchronous = FULL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                seed INTEGER,
                input_sha256 TEXT NOT NULL,
                input_json TEXT NOT NULL,
                initial_state_json TEXT NOT NULL,
                status TEXT NOT NULL,
                last_committed_batch INTEGER NOT NULL DEFAULT 0,
                pause_json TEXT NOT NULL DEFAULT '[]',
                final_json TEXT,
                error_json TEXT
            );

            CREATE TABLE IF NOT EXISTS batches (
                run_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                plan_json TEXT NOT NULL,
                before_state_json TEXT NOT NULL,
                after_state_json TEXT NOT NULL,
                before_snapshot_json TEXT NOT NULL,
                after_snapshot_json TEXT NOT NULL,
                eviction_count INTEGER NOT NULL,
                creation_count INTEGER NOT NULL,
                PRIMARY KEY (run_id, batch_no),
                FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS evictions (
                run_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                service_id TEXT NOT NULL,
                replica_id TEXT NOT NULL,
                node_id TEXT,
                domain TEXT,
                version TEXT NOT NULL,
                ready INTEGER NOT NULL,
                ordinal INTEGER NOT NULL,
                selection_rank INTEGER,
                PRIMARY KEY (run_id, batch_no, service_id, replica_id),
                UNIQUE (run_id, service_id, replica_id),
                FOREIGN KEY (run_id, batch_no)
                    REFERENCES batches(run_id, batch_no) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS creations (
                run_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                service_id TEXT NOT NULL,
                replica_id TEXT NOT NULL,
                node_id TEXT,
                domain TEXT,
                version TEXT NOT NULL,
                ready INTEGER NOT NULL,
                ordinal INTEGER NOT NULL,
                PRIMARY KEY (run_id, batch_no, service_id, replica_id),
                UNIQUE (run_id, service_id, replica_id),
                FOREIGN KEY (run_id, batch_no)
                    REFERENCES batches(run_id, batch_no) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                run_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                phase TEXT NOT NULL,
                service_id TEXT NOT NULL,
                domain TEXT NOT NULL,
                total INTEGER NOT NULL,
                available INTEGER NOT NULL,
                old_count INTEGER NOT NULL,
                new_count INTEGER NOT NULL,
                other_count INTEGER NOT NULL,
                unready INTEGER NOT NULL,
                node_offline INTEGER NOT NULL,
                capacity INTEGER,
                balance_numerator INTEGER NOT NULL,
                balance_denominator INTEGER NOT NULL,
                PRIMARY KEY (run_id, batch_no, phase, service_id, domain),
                FOREIGN KEY (run_id, batch_no)
                    REFERENCES batches(run_id, batch_no) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS pauses (
                run_id TEXT NOT NULL,
                service_id TEXT NOT NULL,
                batch_no INTEGER NOT NULL,
                status TEXT NOT NULL,
                reason TEXT NOT NULL,
                conflicts_json TEXT NOT NULL,
                decisions_json TEXT NOT NULL,
                PRIMARY KEY (run_id, service_id),
                FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
            );
            """
        )
        connection.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )


def delete_run(db_path: str | Path, run_id: str) -> None:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
        connection.execute("COMMIT")


def create_run(
    db_path: str | Path,
    *,
    run_id: str,
    seed: int | None,
    input_sha256: str,
    input_document: dict[str, Any],
    initial_state: dict[str, Any],
) -> None:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            INSERT INTO runs(
                run_id, seed, input_sha256, input_json, initial_state_json,
                status, last_committed_batch
            ) VALUES (?, ?, ?, ?, ?, 'running', 0)
            """,
            (
                run_id,
                seed,
                input_sha256,
                canonical_json(input_document),
                canonical_json(initial_state),
            ),
        )
        connection.execute("COMMIT")


def get_run(db_path: str | Path, run_id: str) -> dict[str, Any] | None:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    return dict(row) if row else None


def list_runs(db_path: str | Path) -> list[dict[str, Any]]:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT run_id, seed, input_sha256, status, last_committed_batch
            FROM runs ORDER BY run_id
            """
        ).fetchall()
    return [dict(row) for row in rows]


def latest_committed_state(
    db_path: str | Path, run_id: str
) -> tuple[int, dict[str, Any] | None]:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            """
            SELECT batch_no, after_state_json
            FROM batches WHERE run_id = ?
            ORDER BY batch_no DESC LIMIT 1
            """,
            (run_id,),
        ).fetchone()
    if row is None:
        return 0, None
    return int(row["batch_no"]), json.loads(row["after_state_json"])


def state_after_batch(
    db_path: str | Path, run_id: str, batch_no: int
) -> dict[str, Any]:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        if batch_no == 0:
            row = connection.execute(
                "SELECT initial_state_json AS payload FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        else:
            row = connection.execute(
                """
                SELECT after_state_json AS payload
                FROM batches WHERE run_id = ? AND batch_no = ?
                """,
                (run_id, batch_no),
            ).fetchone()
    if row is None:
        raise InputError(
            f"run {run_id!r} has no committed state for batch {batch_no}"
        )
    return json.loads(row["payload"])


def _snapshot_rows(snapshot: dict[str, Any]) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for service in snapshot["services"]:
        for domain in service["domains"]:
            rows.append(
                (
                    service["service_id"],
                    domain["domain"],
                    int(domain["total"]),
                    int(domain["available"]),
                    int(domain["old"]),
                    int(domain["new"]),
                    int(domain["other_version"]),
                    int(domain["unready"]),
                    int(domain["node_offline"]),
                    domain["capacity"],
                    int(domain["balance_numerator"]),
                    int(domain["balance_denominator"]),
                )
            )
    return rows


def commit_batch(
    db_path: str | Path,
    run_id: str,
    summary: dict[str, Any],
    before_state: dict[str, Any],
    after_state: dict[str, Any],
) -> None:
    """Atomically commit one executed batch and all of its ledger rows."""

    init_db(db_path)
    batch_no = int(summary["batch_no"])
    evictions = [
        eviction
        for service_id in sorted(summary["actions"])
        for eviction in summary["actions"][service_id].get("evictions", [])
    ]
    creations = [
        creation
        for service_id in sorted(summary["actions"])
        for creation in summary["actions"][service_id].get("creations", [])
    ]
    before_snapshot = snapshot_state(before_state)
    after_snapshot = snapshot_state(after_state)

    with closing(connect(db_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        run = connection.execute(
            "SELECT last_committed_batch FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run is None:
            connection.execute("ROLLBACK")
            raise InputError(f"unknown run {run_id!r}")
        expected = int(run["last_committed_batch"]) + 1
        if batch_no != expected:
            connection.execute("ROLLBACK")
            raise InputError(
                f"batch {batch_no} cannot be committed after batch "
                f"{run['last_committed_batch']}"
            )
        try:
            connection.execute(
                """
                INSERT INTO batches(
                    run_id, batch_no, plan_json, before_state_json, after_state_json,
                    before_snapshot_json, after_snapshot_json,
                    eviction_count, creation_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    batch_no,
                    canonical_json(summary),
                    canonical_json(before_state),
                    canonical_json(after_state),
                    canonical_json(before_snapshot),
                    canonical_json(after_snapshot),
                    len(evictions),
                    len(creations),
                ),
            )
            for eviction in evictions:
                connection.execute(
                    """
                    INSERT INTO evictions(
                        run_id, batch_no, service_id, replica_id, node_id,
                        domain, version, ready, ordinal, selection_rank
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch_no,
                        eviction["service_id"],
                        eviction["replica_id"],
                        eviction.get("node_id"),
                        eviction.get("domain"),
                        eviction["version"],
                        1 if eviction.get("ready") else 0,
                        int(eviction["ordinal"]),
                        eviction.get("selection_rank"),
                    ),
                )
            for creation in creations:
                connection.execute(
                    """
                    INSERT INTO creations(
                        run_id, batch_no, service_id, replica_id, node_id,
                        domain, version, ready, ordinal
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch_no,
                        creation["service_id"],
                        creation["replica_id"],
                        creation.get("node_id"),
                        creation.get("domain"),
                        creation["version"],
                        1 if creation.get("ready") else 0,
                        int(creation["ordinal"]),
                    ),
                )
            for phase, snapshot in (("before", before_snapshot), ("after", after_snapshot)):
                for row in _snapshot_rows(snapshot):
                    connection.execute(
                        """
                        INSERT INTO snapshots(
                            run_id, batch_no, phase, service_id, domain,
                            total, available, old_count, new_count, other_count,
                            unready, node_offline, capacity,
                            balance_numerator, balance_denominator
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            batch_no,
                            phase,
                            *row,
                        ),
                    )
            connection.execute(
                """
                UPDATE runs SET last_committed_batch = ?, status = 'running'
                WHERE run_id = ?
                """,
                (batch_no, run_id),
            )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise


def update_run_status(
    db_path: str | Path,
    run_id: str,
    *,
    status: str,
    pauses: list[dict[str, Any]],
    final: dict[str, Any],
) -> None:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """
                UPDATE runs
                SET status = ?, pause_json = ?, final_json = ?
                WHERE run_id = ?
                """,
                (status, canonical_json(pauses), canonical_json(final), run_id),
            )
            connection.execute("DELETE FROM pauses WHERE run_id = ?", (run_id,))
            for pause in pauses:
                connection.execute(
                    """
                    INSERT INTO pauses(
                        run_id, service_id, batch_no, status, reason,
                        conflicts_json, decisions_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        pause["service_id"],
                        int(pause["batch_no"]),
                        pause["status"],
                        pause["reason"],
                        canonical_json(pause.get("conflicts", [])),
                        canonical_json(pause.get("candidate_decisions", [])),
                    ),
                )
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise


def load_batches(db_path: str | Path, run_id: str) -> list[dict[str, Any]]:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT batch_no, plan_json, before_state_json, after_state_json,
                   before_snapshot_json, after_snapshot_json,
                   eviction_count, creation_count
            FROM batches WHERE run_id = ? ORDER BY batch_no
            """,
            (run_id,),
        ).fetchall()
    batches = []
    for row in rows:
        batches.append(
            {
                "batch_no": int(row["batch_no"]),
                "plan": json.loads(row["plan_json"]),
                "before_state": json.loads(row["before_state_json"]),
                "after_state": json.loads(row["after_state_json"]),
                "before_snapshot": json.loads(row["before_snapshot_json"]),
                "after_snapshot": json.loads(row["after_snapshot_json"]),
                "eviction_count": int(row["eviction_count"]),
                "creation_count": int(row["creation_count"]),
            }
        )
    return batches


def load_pauses(db_path: str | Path, run_id: str) -> list[dict[str, Any]]:
    init_db(db_path)
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            """
            SELECT service_id, batch_no, status, reason, conflicts_json,
                   decisions_json
            FROM pauses WHERE run_id = ?
            ORDER BY batch_no, service_id
            """,
            (run_id,),
        ).fetchall()
    return [
        {
            "service_id": row["service_id"],
            "batch_no": int(row["batch_no"]),
            "status": row["status"],
            "reason": row["reason"],
            "conflicts": json.loads(row["conflicts_json"]),
            "candidate_decisions": json.loads(row["decisions_json"]),
            "remaining_old_replicas": [],
            "blocked_decisions": [],
        }
        for row in rows
    ]


def result_from_ledger(db_path: str | Path, run_id: str) -> dict[str, Any]:
    init_db(db_path)
    run = get_run(db_path, run_id)
    if run is None:
        raise InputError(f"unknown run {run_id!r}")
    batches = load_batches(db_path, run_id)
    final = json.loads(run["final_json"]) if run["final_json"] else None
    initial_state = json.loads(run["initial_state_json"])
    return {
        "format_version": 1,
        "run_id": run_id,
        "seed": run["seed"],
        "input_sha256": run["input_sha256"],
        "status": run["status"],
        "initial_distribution": snapshot_state(initial_state),
        "batches": [
            batch["plan"]
            for batch in batches
        ],
        "pauses": load_pauses(db_path, run_id),
        "final": final,
        "ledger": {
            "schema_version": SCHEMA_VERSION,
            "committed_batches": [batch["batch_no"] for batch in batches],
            "last_committed_batch": int(run["last_committed_batch"]),
            "batch_eviction_counts": {
                str(batch["batch_no"]): batch["eviction_count"] for batch in batches
            },
            "batch_creation_counts": {
                str(batch["batch_no"]): batch["creation_count"] for batch in batches
            },
        },
    }


def _find_replica(
    state: dict[str, Any], service_id: str, replica_id: str
) -> dict[str, Any] | None:
    for replica in state["services"][service_id]["replicas"]:
        if replica["replica_id"] == replica_id:
            return replica
    return None


def _independent_balance_check(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    for service in snapshot["services"]:
        total = sum(int(row["total"]) for row in service["domains"])
        domain_count = len(service["domains"])
        expected_scaled = sum(
            abs(int(row["total"]) * domain_count - total)
            for row in service["domains"]
        )
        expected_max_skew = (
            max(int(row["total"]) for row in service["domains"])
            - min(int(row["total"]) for row in service["domains"])
            if domain_count
            else 0
        )
        balance = service["balance"]
        if int(balance["total_assignable"]) != total:
            errors.append(
                {
                    "service_id": service["service_id"],
                    "field": "total_assignable",
                    "ledger": balance["total_assignable"],
                    "recomputed": total,
                }
            )
        if int(balance["sum_absolute_deviation_scaled"]) != expected_scaled:
            errors.append(
                {
                    "service_id": service["service_id"],
                    "field": "sum_absolute_deviation_scaled",
                    "ledger": balance["sum_absolute_deviation_scaled"],
                    "recomputed": expected_scaled,
                }
            )
        if int(balance["scaled_denominator"]) != domain_count:
            errors.append(
                {
                    "service_id": service["service_id"],
                    "field": "scaled_denominator",
                    "ledger": balance["scaled_denominator"],
                    "recomputed": domain_count,
                }
            )
        if int(balance["max_skew"]) != expected_max_skew:
            errors.append(
                {
                    "service_id": service["service_id"],
                    "field": "max_skew",
                    "ledger": balance["max_skew"],
                    "recomputed": expected_max_skew,
                }
            )
        for row in service["domains"]:
            expected_numerator = int(row["total"]) * domain_count - total
            if int(row["balance_numerator"]) != expected_numerator:
                errors.append(
                    {
                        "service_id": service["service_id"],
                        "domain": row["domain"],
                        "field": "balance_numerator",
                        "ledger": row["balance_numerator"],
                        "recomputed": expected_numerator,
                    }
                )
    return errors


def audit_ledger(
    db_path: str | Path,
    *,
    run_id: str | None = None,
    through_batch: int | None = None,
) -> dict[str, Any]:
    """Replay from initial state and independently recompute every stored snapshot."""

    init_db(db_path)
    if run_id is None:
        runs = list_runs(db_path)
        if len(runs) != 1:
            raise InputError(
                "run_id is required when the ledger contains zero or multiple runs"
            )
        run_id = runs[0]["run_id"]
    run = get_run(db_path, run_id)
    if run is None:
        raise InputError(f"unknown run {run_id!r}")
    batches = load_batches(db_path, run_id)
    if through_batch is not None:
        if through_batch < 0 or through_batch > int(run["last_committed_batch"]):
            raise InputError(
                f"batch {through_batch} is outside 0..{run['last_committed_batch']}"
            )
        batches = [batch for batch in batches if batch["batch_no"] <= through_batch]

    state = json.loads(run["initial_state_json"])
    errors: list[dict[str, Any]] = []
    checked: list[int] = []
    independent: list[dict[str, Any]] = []

    with closing(connect(db_path)) as connection:
        for batch in batches:
            batch_no = batch["batch_no"]
            checked.append(batch_no)
            before_state = batch["before_state"]
            if canonical_json(state) != canonical_json(before_state):
                errors.append(
                    {
                        "batch_no": batch_no,
                        "field": "before_state_chain",
                        "detail": "before_state does not match prior committed after_state",
                    }
                )
            fresh_before = snapshot_state(before_state)
            if canonical_json(fresh_before) != canonical_json(batch["before_snapshot"]):
                errors.append(
                    {
                        "batch_no": batch_no,
                        "field": "before_snapshot",
                        "detail": "stored before snapshot differs from replay recomputation",
                    }
                )
            errors.extend(
                {
                    "batch_no": batch_no,
                    **error,
                }
                for error in _independent_balance_check(batch["before_snapshot"])
            )

            evictions = connection.execute(
                """
                SELECT service_id, replica_id, node_id, domain, version, ready,
                       ordinal, selection_rank
                FROM evictions WHERE run_id = ? AND batch_no = ?
                ORDER BY service_id, replica_id
                """,
                (run_id, batch_no),
            ).fetchall()
            creations = connection.execute(
                """
                SELECT service_id, replica_id, node_id, domain, version, ready, ordinal
                FROM creations WHERE run_id = ? AND batch_no = ?
                ORDER BY service_id, replica_id
                """,
                (run_id, batch_no),
            ).fetchall()

            replayed_evictions: list[str] = []
            for row in evictions:
                service_id = row["service_id"]
                replica_id = row["replica_id"]
                if service_id not in state["services"]:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": "eviction_service",
                            "detail": f"unknown service {service_id!r}",
                        }
                    )
                    continue
                replica = _find_replica(state, service_id, replica_id)
                if replica is None:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": "duplicate_or_missing_eviction",
                            "detail": f"{service_id}/{replica_id} is not active",
                        }
                    )
                    continue
                if replica["version"] != state["services"][service_id]["old_version"]:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": "eviction_version",
                            "detail": f"{replica_id} is not an old-version replica",
                        }
                    )
                state["services"][service_id]["replicas"].remove(replica)
                replayed_evictions.append(f"{service_id}/{replica_id}")

            for row in creations:
                service_id = row["service_id"]
                replica_id = row["replica_id"]
                if service_id not in state["services"]:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": "creation_service",
                            "detail": f"unknown service {service_id!r}",
                        }
                    )
                    continue
                if _find_replica(state, service_id, replica_id) is not None:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": "duplicate_creation",
                            "detail": f"{service_id}/{replica_id} already exists",
                        }
                    )
                    continue
                state["services"][service_id]["replicas"].append(
                    {
                        "replica_id": replica_id,
                        "service_id": service_id,
                        "node_id": row["node_id"],
                        "rack": row["domain"],
                        "domain": row["domain"],
                        "version": row["version"],
                        "ready": bool(row["ready"]),
                        "created_batch": batch_no,
                    }
                )
                state["services"][service_id]["replicas"].sort(
                    key=lambda item: item["replica_id"]
                )

            fresh_after = snapshot_state(state)
            if canonical_json(fresh_after) != canonical_json(batch["after_snapshot"]):
                errors.append(
                    {
                        "batch_no": batch_no,
                        "field": "after_snapshot",
                        "detail": "stored after snapshot differs from replay recomputation",
                    }
                )
            if canonical_json(state) != canonical_json(batch["after_state"]):
                errors.append(
                    {
                        "batch_no": batch_no,
                        "field": "after_state",
                        "detail": "stored after_state differs from replayed state",
                    }
                )
            balance_errors = _independent_balance_check(fresh_after)
            errors.extend(
                {"batch_no": batch_no, **error} for error in balance_errors
            )
            independent.append(
                {
                    "batch_no": batch_no,
                    "services": [
                        {
                            "service_id": service["service_id"],
                            "total_assignable": service["balance"]["total_assignable"],
                            "sum_absolute_deviation_scaled": service["balance"][
                                "sum_absolute_deviation_scaled"
                            ],
                            "scaled_denominator": service["balance"][
                                "scaled_denominator"
                            ],
                        }
                        for service in fresh_after["services"]
                    ],
                    "evictions": len(replayed_evictions),
                    "creations": len(creations),
                }
            )

            for phase, expected_snapshot in (
                ("before", batch["before_snapshot"]),
                ("after", batch["after_snapshot"]),
            ):
                table_rows = connection.execute(
                    """
                    SELECT service_id, domain, total, available, old_count,
                           new_count, other_count, unready, node_offline,
                           capacity, balance_numerator, balance_denominator
                    FROM snapshots
                    WHERE run_id = ? AND batch_no = ? AND phase = ?
                    ORDER BY service_id, domain
                    """,
                    (run_id, batch_no, phase),
                ).fetchall()
                expected_rows = _snapshot_rows(expected_snapshot)
                actual_rows = [
                    (
                        row["service_id"],
                        row["domain"],
                        row["total"],
                        row["available"],
                        row["old_count"],
                        row["new_count"],
                        row["other_count"],
                        row["unready"],
                        row["node_offline"],
                        row["capacity"],
                        row["balance_numerator"],
                        row["balance_denominator"],
                    )
                    for row in table_rows
                ]
                if actual_rows != expected_rows:
                    errors.append(
                        {
                            "batch_no": batch_no,
                            "field": f"{phase}_snapshot_table",
                            "detail": "queryable snapshot rows differ from snapshot JSON",
                        }
                    )

    return {
        "ok": not errors,
        "run_id": run_id,
        "audit_basis": "replay_from_initial_state",
        "checked_batches": checked,
        "errors": errors,
        "recomputed": independent,
    }

