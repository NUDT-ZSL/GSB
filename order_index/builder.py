from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import Configuration, IndexDefinition, quote_identifier
from .db import begin_logical_transaction, connect, create_index_tables
from .index_store import IndexStore, iter_base_rows, row_key
from .keys import canonical_key, display_key


class SimulatedCrash(RuntimeError):
    def __init__(self, stage: str, detail: dict[str, Any]) -> None:
        super().__init__(f"simulated crash during {stage}")
        self.stage = stage
        self.detail = detail


ScanEventCallback = Callable[[str, int], None]


@dataclass
class ReplayResult:
    batches: int
    consumed_changes: int
    applied_mutations: int
    audit_rows: list[dict[str, Any]]


class OnlineIndexBuilder:
    def __init__(
        self,
        path: str | Path,
        configuration: Configuration,
        *,
        crash_after_scan_chunks: int | None = None,
        crash_after_replay_batches: int | None = None,
        replay_batch_size: int = 5,
    ) -> None:
        self.path = str(path)
        self.configuration = configuration
        self.crash_after_scan_chunks = crash_after_scan_chunks
        self.crash_after_replay_batches = crash_after_replay_batches
        self.replay_batch_size = replay_batch_size
        self._reader: sqlite3.Connection | None = None
        self.replay_audit_this_run: list[dict[str, Any]] = []

    def _state(self) -> sqlite3.Row:
        connection = connect(self.path, readonly=True)
        try:
            return connection.execute("SELECT * FROM _build_state WHERE singleton = 1").fetchone()
        finally:
            connection.close()

    def stage(self) -> str:
        return str(self._state()["stage"])

    def _ensure_index_tables(self, connection: sqlite3.Connection) -> None:
        for definition in self.configuration.indexes:
            create_index_tables(connection, definition)
            create_index_tables(connection, definition, baseline=True)

    def begin_build(self) -> None:
        state = self._state()
        if state["stage"] in {"SCANNING", "REPLAYING", "READY", "COMPLETE"}:
            return
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._ensure_index_tables(connection)
            for definition in self.configuration.indexes:
                IndexStore(self.path, definition).clear(connection)
            connection.execute("DELETE FROM _index_conflicts")
            connection.execute("DELETE FROM _write_rejections")
            connection.execute("DELETE FROM _event_outcomes")
            connection.execute("DELETE FROM _replay_audit")
            for phase in ("pre", "scan", "replay", "switch", "post"):
                connection.execute(
                    "UPDATE _event_cursor SET last_event_id = 0 WHERE phase = ?", (phase,)
                )
            for definition in self.configuration.indexes:
                row = connection.execute(
                    "SELECT version FROM _index_state WHERE index_id = ?",
                    (definition.id,),
                ).fetchone()
                version = int(row["version"]) + 1 if row is not None else 1
                connection.execute(
                    """
                    INSERT INTO _index_state
                        (index_id, state, version, scan_cutoff, scan_last_row_id,
                         scan_chunks_done, scan_rows, scan_initial_entries,
                         replay_last_change_id, last_switch_change_id)
                    VALUES (?, 'BUILDING', ?, NULL, 0, 0, 0, 0, 0, 0)
                    ON CONFLICT(index_id) DO UPDATE SET
                        state = 'BUILDING',
                        version = excluded.version,
                        scan_cutoff = NULL,
                        scan_last_row_id = 0,
                        scan_chunks_done = 0,
                        scan_rows = 0,
                        scan_initial_entries = 0,
                        replay_last_change_id = 0,
                        last_switch_change_id = 0
                    """,
                    (definition.id, version),
                )
            connection.execute(
                """
                UPDATE _build_state
                SET stage = 'SCANNING', snapshot_txn_seq = 0, snapshot_change_id = 0,
                    scan_end_txn_seq = 0, published_txn_seq = 0,
                    replay_batches = 0
                WHERE singleton = 1
                """
            )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
        self._start_snapshot(set_snapshot_metadata=True)

    def _start_snapshot(self, *, set_snapshot_metadata: bool) -> None:
        if self._reader is not None:
            return
        reader = connect(self.path)
        reader.execute("BEGIN")
        snapshot = reader.execute(
            """
            SELECT
                (SELECT COALESCE(MAX(txn_id), 0) FROM _cdc_txn) AS txn_seq,
                (SELECT COALESCE(MAX(change_id), 0) FROM _cdc_log) AS change_id
            """
        ).fetchone()
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            for definition in self.configuration.indexes:
                cutoff = int(
                    reader.execute(
                        f"SELECT COALESCE(MAX({quote_identifier(definition.row_id_column)}), 0) "
                        f"FROM {quote_identifier(definition.table)}"
                    ).fetchone()[0]
                )
                connection.execute(
                    """
                    UPDATE _index_state
                    SET state = 'BUILDING', scan_cutoff = COALESCE(scan_cutoff, ?)
                    WHERE index_id = ?
                    """,
                    (cutoff, definition.id),
                )
            if set_snapshot_metadata:
                connection.execute(
                    """
                    UPDATE _build_state
                    SET snapshot_txn_seq = ?, snapshot_change_id = ?
                    WHERE singleton = 1
                    """,
                    (int(snapshot["txn_seq"]), int(snapshot["change_id"])),
                )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            reader.execute("ROLLBACK")
            reader.close()
            raise
        finally:
            connection.close()
        self._reader = reader

    def _progress_by_table(self) -> int:
        connection = connect(self.path, readonly=True)
        try:
            seen: set[str] = set()
            total = 0
            for definition in self.configuration.indexes:
                if definition.table in seen:
                    continue
                seen.add(definition.table)
                row = connection.execute(
                    "SELECT scan_chunks_done FROM _index_state WHERE index_id = ?",
                    (definition.id,),
                ).fetchone()
                total += int(row["scan_chunks_done"]) if row is not None else 0
            return total
        finally:
            connection.close()

    def _table_state(self, table: str) -> tuple[int, int, int]:
        definitions = self.configuration.indexes_for_table(table)
        connection = connect(self.path, readonly=True)
        try:
            row = connection.execute(
                "SELECT * FROM _index_state WHERE index_id = ?",
                (definitions[0].id,),
            ).fetchone()
            return (
                int(row["scan_cutoff"] or 0),
                int(row["scan_last_row_id"]),
                int(row["scan_chunks_done"]),
            )
        finally:
            connection.close()

    def _remaining_snapshot_rows(
        self,
        table: str,
        after_row_id: int,
        cutoff: int,
    ) -> list[dict[str, Any]]:
        """Rebuild the original snapshot for rows not scanned before a restart.

        A SQLite transaction snapshot cannot survive a process exit. The first
        post-snapshot change carries the old key values, so it can reconstruct
        rows that were updated or deleted while the builder was down.
        """
        if self._reader is None:
            raise RuntimeError("snapshot reader is not open")
        definitions = self.configuration.indexes_for_table(table)
        row_id_column = definitions[0].row_id_column
        key_columns = sorted(
            {
                key.name
                for definition in definitions
                for key in definition.key_columns
            }
        )
        snapshot_change = int(
            self._reader.execute(
                "SELECT snapshot_change_id FROM _build_state WHERE singleton = 1"
            ).fetchone()["snapshot_change_id"]
        )
        earliest_rows = self._reader.execute(
            f"""
            SELECT l.row_id, l.op, l.old_values
            FROM _cdc_log AS l
            JOIN (
                SELECT row_id, MIN(change_id) AS first_change_id
                FROM _cdc_log
                WHERE table_name = ? AND change_id > ?
                  AND row_id > ? AND row_id <= ?
                GROUP BY row_id
            ) AS first
              ON first.first_change_id = l.change_id
            WHERE l.table_name = ?
            """,
            (table, snapshot_change, after_row_id, cutoff, table),
        ).fetchall()
        earliest: dict[int, sqlite3.Row] = {
            int(row["row_id"]): row for row in earliest_rows
        }
        current_rows = self._reader.execute(
            f"""
            SELECT * FROM {quote_identifier(table)}
            WHERE {quote_identifier(row_id_column)} > ?
              AND {quote_identifier(row_id_column)} <= ?
            ORDER BY {quote_identifier(row_id_column)}
            """,
            (after_row_id, cutoff),
        ).fetchall()

        rebuilt: list[dict[str, Any]] = []
        present_ids: set[int] = set()
        for base_row in current_rows:
            row_id = int(base_row[row_id_column])
            present_ids.add(row_id)
            first_change = earliest.get(row_id)
            if first_change is not None and first_change["op"] == "insert":
                # The row did not exist in the original snapshot.
                continue
            values = {key: base_row[key] for key in base_row.keys()}
            if first_change is not None and first_change["old_values"] is not None:
                old_values = json.loads(first_change["old_values"])
                for column in key_columns:
                    values[column] = old_values[column]
            rebuilt.append(values)

        for row_id, first_change in sorted(earliest.items()):
            if row_id in present_ids or first_change["op"] == "insert":
                continue
            if first_change["old_values"] is None:
                continue
            old_values = json.loads(first_change["old_values"])
            values = {row_id_column: row_id, **old_values}
            rebuilt.append(values)
        rebuilt.sort(key=lambda row: int(row[row_id_column]))
        return rebuilt

    def scan(
        self,
        event_callback: ScanEventCallback | None = None,
    ) -> dict[str, Any]:
        initial_stage = self.stage()
        if initial_stage not in {"SCANNING", "SEEDED", "NEW"}:
            if initial_stage in {"REPLAYING", "READY", "COMPLETE"}:
                return self.scan_summary()
            raise RuntimeError(f"cannot scan from stage {initial_stage}")
        if initial_stage in {"SEEDED", "NEW"}:
            self.begin_build()
        if self._reader is None:
            self._start_snapshot(set_snapshot_metadata=False)
        assert self._reader is not None

        progress = self._progress_by_table()
        resume_mode = initial_stage == "SCANNING" and progress > 0
        if event_callback is not None:
            event_callback("scan", progress)

        tables = []
        for definition in self.configuration.indexes:
            if definition.table not in tables:
                tables.append(definition.table)
        chunk_size = self.configuration.scan_chunk_size

        for table in tables:
            cutoff, last_row_id, _ = self._table_state(table)
            definitions = self.configuration.indexes_for_table(table)
            remaining_rows = (
                self._remaining_snapshot_rows(table, last_row_id, cutoff)
                if resume_mode
                else None
            )
            while last_row_id < cutoff:
                if remaining_rows is not None:
                    rows = remaining_rows[:chunk_size]
                    remaining_rows = remaining_rows[chunk_size:]
                else:
                    rows = list(
                        iter_base_rows(
                            self._reader,
                            definitions[0],
                            after_row_id=last_row_id,
                            up_to_row_id=cutoff,
                            limit=chunk_size,
                        )
                    )
                if not rows:
                    break
                created_by_index: dict[str, int] = {definition.id: 0 for definition in definitions}
                connection = connect(self.path)
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    for base_row in rows:
                        for definition in definitions:
                            store = IndexStore(self.path, definition)
                            key = row_key(
                                {column: base_row[column] for column in definition.key_names},
                                definition,
                            )
                            result = store.put(
                                connection,
                                row_id=int(base_row[definition.row_id_column]),
                                key=key,
                                commit_seq=0,
                                origin="snapshot_scan",
                                phase="scan",
                            )
                            if result["action"] in {"inserted", "replaced"}:
                                created_by_index[definition.id] += 1
                    new_last = int(rows[-1][definitions[0].row_id_column])
                    for definition in definitions:
                        connection.execute(
                            """
                            UPDATE _index_state
                            SET scan_last_row_id = ?,
                                scan_chunks_done = scan_chunks_done + 1,
                                scan_rows = scan_rows + ?,
                                scan_initial_entries = scan_initial_entries + ?
                            WHERE index_id = ?
                            """,
                            (
                                new_last,
                                len(rows),
                                created_by_index[definition.id],
                                definition.id,
                            ),
                        )
                    connection.execute("COMMIT")
                except BaseException:
                    connection.execute("ROLLBACK")
                    raise
                finally:
                    connection.close()
                last_row_id = new_last
                progress += 1
                if event_callback is not None:
                    event_callback("scan", progress)
                if (
                    self.crash_after_scan_chunks is not None
                    and progress >= self.crash_after_scan_chunks
                ):
                    raise SimulatedCrash(
                        "scan",
                        {
                            "scan_chunks_completed": progress,
                            "last_row_id": last_row_id,
                            "table": table,
                        },
                    )

        if event_callback is not None:
            event_callback("scan", 1_000_000)
        self._finish_scan()
        return self.scan_summary()

    def _finish_scan(self) -> None:
        if self._reader is None:
            return
        self._reader.execute("COMMIT")
        self._reader.close()
        self._reader = None
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            scan_end = connection.execute(
                "SELECT COALESCE(MAX(txn_id), 0) AS seq FROM _cdc_txn"
            ).fetchone()
            snapshot_change = connection.execute(
                "SELECT snapshot_change_id FROM _build_state WHERE singleton = 1"
            ).fetchone()["snapshot_change_id"]
            connection.execute(
                """
                UPDATE _build_state
                SET stage = 'REPLAYING', scan_end_txn_seq = ?
                WHERE singleton = 1
                """,
                (int(scan_end["seq"]),),
            )
            for definition in self.configuration.indexes:
                connection.execute(
                    """
                    UPDATE _index_state
                    SET replay_last_change_id = MAX(replay_last_change_id, ?)
                    WHERE index_id = ?
                    """,
                    (int(snapshot_change), definition.id),
                )
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _captured_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "change_id": int(row["change_id"]),
            "txn_seq": int(row["txn_id"]),
            "table": str(row["table_name"]),
            "op": str(row["op"]),
            "row_id": int(row["row_id"]),
            "old": json.loads(row["old_values"]) if row["old_values"] else None,
            "new": json.loads(row["new_values"]) if row["new_values"] else None,
        }

    def _apply_replay_for_index(
        self,
        definition: IndexDefinition,
        changes: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        relevant = [
            change for change in changes if change["table"] == definition.table
        ]
        if not relevant:
            return []

        store = IndexStore(self.path, definition)
        rows = sorted({change["row_id"] for change in relevant})
        initial = {
            row_id: store.get(self._replay_connection, row_id)
            for row_id in rows
        }
        event_groups: dict[int, list[dict[str, Any]]] = {row_id: [] for row_id in rows}
        claim_sequences: dict[int, int] = {
            row_id: (initial[row_id].commit_seq if initial[row_id] is not None else 0)
            for row_id in rows
        }
        rejected_rows: dict[int, dict[str, Any]] = {}

        for change in relevant:
            row_id = change["row_id"]
            event_groups[row_id].append(change)
            if change["op"] == "insert":
                new_key = tuple(
                    change["new"][column.name] for column in definition.key_columns
                )
                put_result = store.put(
                    self._replay_connection,
                    row_id=row_id,
                    key=new_key,
                    commit_seq=change["txn_seq"],
                    origin="change_replay",
                    phase="replay",
                )
                claim_sequences[row_id] = change["txn_seq"]
                if put_result["action"] == "rejected_unique":
                    rejected_rows[row_id] = put_result
            elif change["op"] == "delete":
                store.remove(self._replay_connection, row_id)
                claim_sequences[row_id] = change["txn_seq"]
            elif change["op"] == "update":
                old_key = tuple(
                    change["old"][column.name] for column in definition.key_columns
                )
                new_key = tuple(
                    change["new"][column.name] for column in definition.key_columns
                )
                if canonical_key(old_key, definition) != canonical_key(
                    new_key, definition
                ):
                    store.remove(self._replay_connection, row_id)
                    put_result = store.put(
                        self._replay_connection,
                        row_id=row_id,
                        key=new_key,
                        commit_seq=change["txn_seq"],
                        origin="change_replay",
                        phase="replay",
                    )
                    claim_sequences[row_id] = change["txn_seq"]
                    if put_result["action"] == "rejected_unique":
                        rejected_rows[row_id] = put_result

        audit: list[dict[str, Any]] = []
        for row_id in rows:
            initial_entry = initial[row_id]
            final_entry = store.get(self._replay_connection, row_id)
            initial_key = initial_entry.key if initial_entry is not None else None
            final_key = final_entry.key if final_entry is not None else None
            initial_canonical = (
                canonical_key(initial_key, definition) if initial_key is not None else None
            )
            final_canonical = (
                canonical_key(final_key, definition) if final_key is not None else None
            )
            row_changes = event_groups[row_id]
            change_ids = [change["change_id"] for change in row_changes]
            base_audit = {
                "index_id": definition.id,
                "row_id": row_id,
                "change_ids": change_ids,
                "from_key": display_key(initial_key) if initial_key is not None else None,
                "to_key": display_key(final_key) if final_key is not None else None,
                "commit_seq": claim_sequences[row_id],
                "merged": len(row_changes) > 1,
            }
            if initial_canonical == final_canonical:
                reason = (
                    "coalesced changes have no net key effect"
                    if len(row_changes) > 1
                    else "change is redundant for this index"
                )
                audit.append(
                    {
                        **base_audit,
                        "action": "skipped_redundant",
                        "reason": reason,
                    }
                )
            elif row_id in rejected_rows and final_entry is None:
                audit.append(
                    {
                        **base_audit,
                        "action": "rejected_unique",
                        "reason": str(rejected_rows[row_id]["reason"]),
                    }
                )
            elif len(row_changes) > 1:
                audit.append(
                    {
                        **base_audit,
                        "action": "merged",
                        "reason": "multiple commit-ordered changes coalesced into one net mutation",
                    }
                )
            elif final_key is None:
                audit.append(
                    {
                        **base_audit,
                        "action": "removed",
                        "reason": "delete removed the indexed entry",
                    }
                )
            elif initial_key is None:
                audit.append(
                    {
                        **base_audit,
                        "action": "inserted",
                        "reason": "insert added the indexed entry",
                    }
                )
            else:
                audit.append(
                    {
                        **base_audit,
                        "action": "replaced",
                        "reason": "key change replaced the indexed entry",
                    }
                )
        return audit

    def _replay_batch(self, limit: int, upper_change_id: int | None) -> tuple[int, int]:
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._replay_connection = connection
            cursor_row = connection.execute(
                """
                SELECT COALESCE(MIN(replay_last_change_id), 0) AS cursor
                FROM _index_state
                """
            ).fetchone()
            cursor = int(cursor_row["cursor"])
            upper_clause = ""
            parameters: list[Any] = [cursor]
            if upper_change_id is not None:
                upper_clause = " AND change_id <= ?"
                parameters.append(upper_change_id)
            fetched = connection.execute(
                f"""
                SELECT change_id, txn_id, table_name, op, row_id,
                       old_values, new_values
                FROM _cdc_log
                WHERE change_id > ?{upper_clause}
                ORDER BY txn_id, change_id
                LIMIT ?
                """,
                [*parameters, limit],
            ).fetchall()
            if not fetched:
                connection.execute("COMMIT")
                return 0, 0
            changes = [self._captured_row(row) for row in fetched]
            batch_max = max(change["change_id"] for change in changes)
            applied = 0
            for definition in self.configuration.indexes:
                audit = self._apply_replay_for_index(definition, changes)
                for item in audit:
                    connection.execute(
                        """
                        INSERT INTO _replay_audit
                            (index_id, row_id, change_ids, action, from_key,
                             to_key, commit_seq, reason)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item["index_id"],
                            item["row_id"],
                            json.dumps(item["change_ids"], separators=(",", ":")),
                            item["action"],
                            item.get("from_key"),
                            item.get("to_key"),
                            item["commit_seq"],
                            item["reason"],
                        ),
                    )
                    self.replay_audit_this_run.append(item)
                    if item["action"] not in {"skipped_redundant", "rejected_unique"}:
                        applied += 1
                connection.execute(
                    """
                    UPDATE _index_state
                    SET replay_last_change_id = ?
                    WHERE index_id = ?
                    """,
                    (batch_max, definition.id),
                )
            connection.execute(
                "UPDATE _build_state SET replay_batches = replay_batches + 1 WHERE singleton = 1"
            )
            connection.execute("COMMIT")
            return len(changes), applied
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            self._replay_connection = None
            connection.close()

    def replay(
        self,
        *,
        upper_change_id: int | None = None,
        event_callback: ScanEventCallback | None = None,
    ) -> ReplayResult:
        if self.stage() not in {"REPLAYING", "SCANNING"}:
            if self.stage() in {"READY", "COMPLETE"}:
                return self.replay_result()
            raise RuntimeError(f"cannot replay from stage {self.stage()}")
        if self.stage() == "SCANNING":
            self.scan(event_callback)
        if event_callback is not None:
            event_callback("replay", 1_000_000)

        batches = 0
        consumed = 0
        applied = 0
        while True:
            consumed_batch, applied_batch = self._replay_batch(
                self.replay_batch_size, upper_change_id
            )
            if consumed_batch == 0:
                break
            batches += 1
            consumed += consumed_batch
            applied += applied_batch
            if (
                self.crash_after_replay_batches is not None
                and batches >= self.crash_after_replay_batches
            ):
                raise SimulatedCrash(
                    "replay",
                    {
                        "replay_batches_completed": batches,
                        "consumed_changes": consumed,
                        "applied_mutations": applied,
                    },
                )
        return self.replay_result()

    def replay_result(self) -> ReplayResult:
        connection = connect(self.path, readonly=True)
        try:
            batches = int(
                connection.execute(
                    "SELECT replay_batches FROM _build_state WHERE singleton = 1"
                ).fetchone()["replay_batches"]
            )
            audit_rows = [
                {
                    "index_id": row["index_id"],
                    "row_id": int(row["row_id"]),
                    "change_ids": json.loads(row["change_ids"]),
                    "action": row["action"],
                    "from_key": row["from_key"],
                    "to_key": row["to_key"],
                    "commit_seq": int(row["commit_seq"]),
                    "reason": row["reason"],
                }
                for row in connection.execute(
                    "SELECT * FROM _replay_audit ORDER BY audit_id"
                ).fetchall()
            ]
            consumed = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM _cdc_log l, _build_state s
                    WHERE l.change_id > s.snapshot_change_id
                      AND l.txn_id <= COALESCE(NULLIF(s.published_txn_seq, 0), 999999999)
                    """
                ).fetchone()[0]
            )
            applied = sum(
                1
                for row in audit_rows
                if row["action"] not in {"skipped_redundant", "rejected_unique"}
            )
            return ReplayResult(
                batches=batches,
                consumed_changes=consumed,
                applied_mutations=applied,
                audit_rows=audit_rows,
            )
        finally:
            connection.close()

    def publish(self) -> dict[str, Any]:
        connection = connect(self.path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            txn_seq = begin_logical_transaction(
                connection,
                kind="switch",
                label="short-critical-section-publish",
            )
            switch_change_id = int(
                connection.execute(
                    "SELECT COALESCE(MAX(change_id), 0) FROM _cdc_log"
                ).fetchone()[0]
            )
            for definition in self.configuration.indexes:
                connection.execute(
                    """
                    UPDATE _index_state
                    SET state = 'READY', last_switch_change_id = ?
                    WHERE index_id = ?
                    """,
                    (switch_change_id, definition.id),
                )
            connection.execute(
                """
                UPDATE _build_state
                SET stage = 'READY', published_txn_seq = ?
                WHERE singleton = 1
                """,
                (txn_seq,),
            )
            connection.execute("COMMIT")
            return {
                "available_txn_seq": txn_seq,
                "switch_change_id": switch_change_id,
                "logical_tick": txn_seq,
            }
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def scan_summary(self) -> dict[str, Any]:
        connection = connect(self.path, readonly=True)
        try:
            build = connection.execute("SELECT * FROM _build_state WHERE singleton = 1").fetchone()
            index_rows = connection.execute(
                "SELECT * FROM _index_state ORDER BY index_id"
            ).fetchall()
            events_during_scan = int(
                connection.execute(
                    """
                    SELECT COUNT(*) FROM _cdc_log
                    WHERE txn_id > ? AND txn_id <= ?
                    """,
                    (int(build["snapshot_txn_seq"]), int(build["scan_end_txn_seq"])),
                ).fetchone()[0]
            )
            by_index: dict[str, Any] = {}
            for definition in self.configuration.indexes:
                state = next(
                    row for row in index_rows if row["index_id"] == definition.id
                )
                relevant = int(
                    connection.execute(
                        """
                        SELECT COUNT(*) FROM _cdc_log
                        WHERE table_name = ? AND txn_id > ? AND txn_id <= ?
                        """,
                        (
                            definition.table,
                            int(build["snapshot_txn_seq"]),
                            int(build["scan_end_txn_seq"]),
                        ),
                    ).fetchone()[0]
                )
                by_index[definition.id] = {
                    "table": definition.table,
                    "cutoff_row_id": int(state["scan_cutoff"] or 0),
                    "scan_start_row_id": 1,
                    "scan_end_row_id": int(state["scan_last_row_id"]),
                    "rows_scanned": int(state["scan_rows"]),
                    "chunks_scanned": int(state["scan_chunks_done"]),
                    "initial_entries": int(state["scan_initial_entries"]),
                    "captured_table_changes": relevant,
                }
            return {
                "snapshot_txn_seq": int(build["snapshot_txn_seq"]),
                "snapshot_change_id": int(build["snapshot_change_id"]),
                "scan_end_txn_seq": int(build["scan_end_txn_seq"]),
                "captured_changes_during_scan": events_during_scan,
                "indexes": by_index,
                "initial_entries_total": sum(
                    item["initial_entries"] for item in by_index.values()
                ),
            }
        finally:
            connection.close()

    def captured_classification(self) -> dict[str, Any]:
        connection = connect(self.path, readonly=True)
        try:
            build = connection.execute("SELECT * FROM _build_state WHERE singleton = 1").fetchone()
            result: dict[str, Any] = {
                "snapshot_txn_seq": int(build["snapshot_txn_seq"]),
                "published_txn_seq": int(build["published_txn_seq"]),
                "by_index": {},
            }
            for definition in self.configuration.indexes:
                rows = connection.execute(
                    """
                    SELECT op, old_values, new_values
                    FROM _cdc_log
                    WHERE table_name = ? AND txn_id > ?
                    ORDER BY txn_id, change_id
                    """,
                    (definition.table, int(build["snapshot_txn_seq"])),
                ).fetchall()
                stats = {
                    "table_changes": len(rows),
                    "needs_insert": 0,
                    "needs_delete": 0,
                    "key_value_change": 0,
                    "redundant_no_key_change": 0,
                }
                for row in rows:
                    if row["op"] == "insert":
                        stats["needs_insert"] += 1
                    elif row["op"] == "delete":
                        stats["needs_delete"] += 1
                    else:
                        old = json.loads(row["old_values"])
                        new = json.loads(row["new_values"])
                        old_key = tuple(old[column.name] for column in definition.key_columns)
                        new_key = tuple(new[column.name] for column in definition.key_columns)
                        if canonical_key(old_key, definition) == canonical_key(
                            new_key, definition
                        ):
                            stats["redundant_no_key_change"] += 1
                        else:
                            stats["key_value_change"] += 1
                result["by_index"][definition.id] = stats
            return result
        finally:
            connection.close()
