"""SQLite bookkeeping store and filter-shrinkage traceback."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .batching import BatchRun
from .engine import LevelResult, Table
from .generator import GeneratedDataset


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    seed INTEGER NOT NULL,
    filter_json TEXT NOT NULL,
    n_rows INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS blocks (
    run_id INTEGER NOT NULL,
    block_id TEXT NOT NULL,
    version TEXT NOT NULL,
    site_id INTEGER NOT NULL,
    pollutant INTEGER NOT NULL,
    n_rows INTEGER NOT NULL,
    global_offset INTEGER NOT NULL,
    PRIMARY KEY (run_id, block_id)
);
CREATE TABLE IF NOT EXISTS level_trace (
    run_id INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    batch_index INTEGER NOT NULL,
    level_order INTEGER NOT NULL,
    expression_json TEXT NOT NULL,
    estimated_selectivity REAL NOT NULL,
    evaluated_rows INTEGER NOT NULL,
    selected_rows INTEGER NOT NULL,
    null_eliminated INTEGER NOT NULL,
    cumulative_selectivity REAL NOT NULL,
    selected_bitmap BLOB NOT NULL,
    null_bitmap BLOB NOT NULL,
    vector_bytes INTEGER NOT NULL,
    per_predicate_nulls_json TEXT NOT NULL,
    PRIMARY KEY (run_id, batch_size, batch_index, level_order)
);
CREATE TABLE IF NOT EXISTS batch_states (
    run_id INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    batch_index INTEGER NOT NULL,
    global_start INTEGER NOT NULL,
    global_end INTEGER NOT NULL,
    input_rows INTEGER NOT NULL,
    state TEXT NOT NULL,
    selected_global_rows_json TEXT NOT NULL,
    selection_vector_bytes INTEGER NOT NULL,
    null_vector_bytes INTEGER NOT NULL,
    PRIMARY KEY (run_id, batch_size, batch_index)
);
CREATE TABLE IF NOT EXISTS vector_accounting (
    run_id INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    total_vector_bytes INTEGER NOT NULL,
    n_batches INTEGER NOT NULL,
    PRIMARY KEY (run_id, batch_size)
);
CREATE TABLE IF NOT EXISTS aggregations (
    run_id INTEGER NOT NULL,
    site_id INTEGER NOT NULL,
    pollutant INTEGER NOT NULL,
    pollutant_name TEXT NOT NULL,
    realtime_count INTEGER NOT NULL,
    backfill_count INTEGER NOT NULL,
    duplicate_rows_removed INTEGER NOT NULL,
    mean_concentration REAL NOT NULL,
    exceedance_count INTEGER NOT NULL,
    affected_by_backfill INTEGER NOT NULL,
    backfill_global_rows_json TEXT NOT NULL,
    PRIMARY KEY (run_id, site_id, pollutant)
);
"""


@dataclass
class TraceRow:
    batch_size: int
    batch_index: int
    level_order: int
    expression: dict[str, Any]
    estimated_selectivity: float
    evaluated_rows: int
    selected_rows: int
    null_eliminated: int
    cumulative_selectivity: float
    selected_bitmap: bytes
    null_bitmap: bytes
    vector_bytes: int
    per_predicate_nulls: dict[str, int]


class BookkeepingStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "BookkeepingStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def create_run(self, dataset: GeneratedDataset, filter_json: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO runs(seed, filter_json, n_rows) VALUES (?, ?, ?)",
            (dataset.seed, filter_json, dataset.n_rows),
        )
        run_id = int(cur.lastrowid)
        for block in dataset.blocks:
            self.conn.execute(
                "INSERT INTO blocks(run_id, block_id, version, site_id, pollutant,"
                " n_rows, global_offset) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    block.block_id,
                    block.version,
                    block.site_id,
                    block.pollutant,
                    block.n_rows,
                    dataset.block_offsets[block.block_id],
                ),
            )
        self.conn.commit()
        return run_id

    def write_batch_runs(self, run_id: int, runs: list[BatchRun]) -> None:
        for run in runs:
            for record in run.records:
                self.conn.execute(
                    "INSERT INTO batch_states(run_id, batch_size, batch_index,"
                    " global_start, global_end, input_rows, state,"
                    " selected_global_rows_json, selection_vector_bytes,"
                    " null_vector_bytes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        run.batch_size,
                        record.batch_index,
                        record.global_start,
                        record.global_end,
                        record.input_rows,
                        record.state,
                        json.dumps(list(record.selected_global_rows)),
                        record.selection_vector_bytes,
                        record.null_vector_bytes,
                    ),
                )
                for level in record.levels:
                    self._write_level(run_id, run.batch_size, record.batch_index, level)
            self.conn.execute(
                "INSERT INTO vector_accounting(run_id, batch_size,"
                " total_vector_bytes, n_batches) VALUES (?, ?, ?, ?)",
                (
                    run_id,
                    run.batch_size,
                    run.total_vector_bytes,
                    len(run.records),
                ),
            )
        self.conn.commit()

    def _write_level(
        self, run_id: int, batch_size: int, batch_index: int, level: LevelResult
    ) -> None:
        self.conn.execute(
            "INSERT INTO level_trace(run_id, batch_size, batch_index, level_order,"
            " expression_json, estimated_selectivity, evaluated_rows, selected_rows,"
            " null_eliminated, cumulative_selectivity, selected_bitmap, null_bitmap,"
            " vector_bytes, per_predicate_nulls_json) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                batch_size,
                batch_index,
                level.order,
                json.dumps(level.node.to_dict(), ensure_ascii=False),
                level.estimated_selectivity,
                level.evaluated_rows,
                level.selected_rows,
                level.null_eliminated,
                level.cumulative_selectivity,
                level.selected_bitmap,
                level.null_bitmap,
                level.vector_bytes,
                json.dumps(level.per_predicate_nulls, ensure_ascii=False),
            ),
        )

    def write_aggregations(self, run_id: int, stats: list[Any]) -> None:
        for group in stats:
            self.conn.execute(
                "INSERT INTO aggregations(run_id, site_id, pollutant, pollutant_name,"
                " realtime_count, backfill_count, duplicate_rows_removed,"
                " mean_concentration, exceedance_count, affected_by_backfill,"
                " backfill_global_rows_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    group.site_id,
                    group.pollutant,
                    group.pollutant_name,
                    group.realtime_count,
                    group.backfill_count,
                    group.duplicate_rows_removed,
                    group.mean_concentration,
                    group.exceedance_count,
                    int(group.affected_by_backfill),
                    json.dumps(list(group.backfill_global_rows)),
                ),
            )
        self.conn.commit()

    def trace_batch(
        self,
        run_id: int,
        batch_size: int,
        batch_index: int,
        site_id: int | None = None,
        pollutant: int | None = None,
    ) -> list[TraceRow]:
        """Return per-level shrinkage rows, optionally filtered by dimension.

        Site/pollutant filters select the batch whose global span contains
        rows of that block; every stored level bitmap is returned unchanged so
        callers can recompute the same contraction seen in memory.
        """
        if site_id is not None or pollutant is not None:
            where: list[str] = []
            if site_id is not None:
                where.append("b.site_id = ?")
            if pollutant is not None:
                where.append("b.pollutant = ?")
            params: list[Any] = [run_id, batch_size]
            if site_id is not None:
                params.append(site_id)
            if pollutant is not None:
                params.append(pollutant)
            row = self.conn.execute(
                "SELECT s.batch_index FROM batch_states s JOIN blocks b"
                " ON s.run_id = b.run_id WHERE s.run_id = ? AND s.batch_size = ?"
                " AND (" + " AND ".join(where) + ")"
                " AND b.global_offset < s.global_end"
                " AND (b.global_offset + b.n_rows) > s.global_start"
                " ORDER BY s.batch_index LIMIT 1",
                params,
            ).fetchone()
            if row is None:
                return []
            batch_index = int(row[0])

        cursor = self.conn.execute(
            "SELECT batch_size, batch_index, level_order, expression_json,"
            " estimated_selectivity, evaluated_rows, selected_rows, null_eliminated,"
            " cumulative_selectivity, selected_bitmap, null_bitmap, vector_bytes,"
            " per_predicate_nulls_json FROM level_trace WHERE run_id = ?"
            " AND batch_size = ? AND batch_index = ? ORDER BY level_order",
            (run_id, batch_size, batch_index),
        )
        result: list[TraceRow] = []
        for record in cursor.fetchall():
            result.append(
                TraceRow(
                    batch_size=record[0],
                    batch_index=record[1],
                    level_order=record[2],
                    expression=json.loads(record[3]),
                    estimated_selectivity=record[4],
                    evaluated_rows=record[5],
                    selected_rows=record[6],
                    null_eliminated=record[7],
                    cumulative_selectivity=record[8],
                    selected_bitmap=record[9],
                    null_bitmap=record[10],
                    vector_bytes=record[11],
                    per_predicate_nulls=json.loads(record[12]),
                )
            )
        return result

    def batch_state_counts(self, run_id: int, batch_size: int) -> dict[str, int]:
        cursor = self.conn.execute(
            "SELECT state, COUNT(*) FROM batch_states WHERE run_id = ?"
            " AND batch_size = ? GROUP BY state",
            (run_id, batch_size),
        )
        return {state: count for state, count in cursor.fetchall()}

    def latest_run_id(self) -> int:
        row = self.conn.execute("SELECT MAX(run_id) FROM runs").fetchone()
        return int(row[0])


def verify_trace_against_memory(
    store: BookkeepingStore,
    run_id: int,
    table: Table,
    batch_size: int,
    batch_index: int,
    memory_runs: list[BatchRun] | None = None,
) -> bool:
    """Reconstruct the cascade from stored bitmaps and confirm contraction.

    When the in-memory batch runs are supplied, stored packed bitmaps are
    decoded and compared byte-for-byte with the in-memory level results.
    """
    trace = store.trace_batch(run_id, batch_size, batch_index)
    if not trace:
        return False
    current_rows = trace[0].evaluated_rows
    memory_levels: list[Any] = []
    if memory_runs is not None:
        for run in memory_runs:
            if run.batch_size == batch_size:
                memory_levels = run.records[batch_index].levels
                break
    for idx, row in enumerate(trace):
        if row.evaluated_rows != current_rows:
            return False
        popcount = sum(byte.bit_count() for byte in row.selected_bitmap)
        if popcount != row.selected_rows:
            return False
        if memory_levels:
            level = memory_levels[idx]
            if level.selected_bitmap != row.selected_bitmap:
                return False
            if level.null_bitmap != row.null_bitmap:
                return False
            if level.selected_rows != row.selected_rows:
                return False
        current_rows = row.selected_rows
    return True
