from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

from .config import KernelConfig, TableSpec, load_config
from .ledger import (
    append_ledger,
    connect_database,
    initialize_store,
    insert_summary,
)
from .sampling import fetch_sample_rows
from .stats import build_equi_depth_histogram, estimate_ndv
from .util import dumps_json, quote_ident, utc_now


class PrepareError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_error(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message}
        error.update(self.detail)
        return error


def _column_ddl(column: Mapping[str, Any]) -> str:
    parts = [quote_ident(str(column["name"])), str(column.get("type", "TEXT"))]
    if column.get("primary_key"):
        parts.append("PRIMARY KEY")
    if column.get("not_null"):
        parts.append("NOT NULL")
    return " ".join(parts)


def create_pipeline_schema(connection: sqlite3.Connection, config: KernelConfig) -> None:
    for table in config.tables:
        if table.create_sql:
            create_sql = table.create_sql.strip().rstrip(";")
            connection.execute(create_sql)
        else:
            columns_sql = ",\n  ".join(_column_ddl(column) for column in table.columns)
            connection.execute(
                f"CREATE TABLE {quote_ident(table.name)} (\n  {columns_sql}\n)"
            )

        for index in table.indexes:
            unique = "UNIQUE " if index.get("unique") else ""
            index_columns = ", ".join(
                quote_ident(str(column)) for column in index["columns"]
            )
            connection.execute(
                f"CREATE {unique}INDEX {quote_ident(str(index['name']))} "
                f"ON {quote_ident(table.name)} ({index_columns})"
            )
    connection.commit()


def _insert_many(
    connection: sqlite3.Connection,
    table_name: str,
    columns: Iterable[str],
    rows: Iterable[Iterable[Any]],
) -> None:
    column_list = list(columns)
    placeholders = ", ".join("?" for _ in column_list)
    quoted_columns = ", ".join(quote_ident(column) for column in column_list)
    connection.executemany(
        f"INSERT INTO {quote_ident(table_name)} ({quoted_columns}) "
        f"VALUES ({placeholders})",
        [tuple(row) for row in rows],
    )


def _iso_timestamp(rng: random.Random, start: datetime, span_days: int) -> str:
    offset_seconds = rng.randrange(max(1, span_days * 86400))
    value = start + timedelta(seconds=offset_seconds)
    return value.isoformat(timespec="seconds")


def _measurement_row(reading_id: int, phase: str, rng: random.Random) -> tuple[Any, ...]:
    if phase == "baseline":
        section = rng.choices(
            ["S01", "S02", "S03", "S04", "S05"],
            weights=[42, 27, 4, 17, 10],
            k=1,
        )[0]
        medium = rng.choices(
            ["gas", "oil", "condensate"],
            weights=[48, 38, 14],
            k=1,
        )[0]
        collected_at = _iso_timestamp(rng, datetime(2026, 1, 1), 90)
        pressure = rng.gauss(5.2, 1.1)
        flow = rng.gauss(105.0, 18.0)
        valve_state = rng.choices(
            ["open", "closed", "isolated"],
            weights=[70, 22, 8],
            k=1,
        )[0]
    else:
        section = rng.choices(
            ["S01", "S02", "S03", "S04", "S05", "S06"],
            weights=[19, 18, 20, 18, 15, 10],
            k=1,
        )[0]
        medium = rng.choices(
            ["gas", "oil", "condensate"],
            weights=[12, 58, 30],
            k=1,
        )[0]
        collected_at = _iso_timestamp(rng, datetime(2026, 1, 1), 151)
        pressure = rng.gauss(8.2, 1.6)
        flow = rng.gauss(158.0, 26.0)
        valve_state = rng.choices(
            ["open", "closed", "isolated"],
            weights=[47, 39, 14],
            k=1,
        )[0]

    return (
        reading_id,
        section,
        collected_at,
        medium,
        round(max(0.05, pressure), 3),
        round(max(0.0, flow), 3),
        valve_state,
    )


def _batch_row(handoff_id: int, phase: str, rng: random.Random) -> tuple[Any, ...]:
    sections = ["S01", "S02", "S03", "S04"]
    mediums = ["oil", "gas", "condensate"]
    if phase == "baseline":
        section = rng.choices(sections, weights=[25, 40, 20, 15], k=1)[0]
        medium = rng.choices(mediums, weights=[55, 30, 15], k=1)[0]
        start = datetime(2026, 1, 1) + timedelta(days=rng.randrange(90))
    else:
        section = rng.choices(sections, weights=[24, 38, 21, 17], k=1)[0]
        medium = rng.choices(mediums, weights=[54, 31, 15], k=1)[0]
        start = datetime(2026, 1, 1) + timedelta(days=rng.randrange(120))
    end = start + timedelta(hours=rng.randint(3, 48))
    status = rng.choices(
        ["completed", "in_transit", "pending"],
        weights=[72, 18, 10],
        k=1,
    )[0]
    return (
        handoff_id,
        section,
        medium,
        start.isoformat(timespec="seconds"),
        end.isoformat(timespec="seconds"),
        round(rng.uniform(300.0, 9000.0), 2),
        status,
    )


def _valve_row(status_id: int, phase: str, rng: random.Random) -> tuple[Any, ...]:
    stations = ["ST-01", "ST-02", "ST-03", "ST-04", "ST-05", "ST-06"]
    sections = ["S01", "S02", "S03", "S04", "S05", "S06"]
    if phase == "baseline":
        valve_state = rng.choices(
            ["open", "closed", "isolated"],
            weights=[68, 22, 10],
            k=1,
        )[0]
        observed_at = _iso_timestamp(rng, datetime(2026, 1, 1), 90)
        pressure = rng.gauss(5.6, 1.2)
    else:
        valve_state = rng.choices(
            ["open", "closed", "isolated"],
            weights=[48, 40, 12],
            k=1,
        )[0]
        observed_at = _iso_timestamp(rng, datetime(2026, 1, 1), 151)
        pressure = rng.gauss(8.0, 1.7)
    return (
        status_id,
        rng.choice(stations),
        rng.choice(sections),
        observed_at,
        valve_state,
        round(max(0.05, pressure), 3),
    )


def _insert_seed_data(connection: sqlite3.Connection, seed: int) -> None:
    rng = random.Random(seed)

    _insert_many(
        connection,
        "measurement_readings",
        (
            "reading_id",
            "pipeline_section",
            "collected_at",
            "medium_type",
            "pressure_mpa",
            "flow_rate",
            "valve_state",
        ),
        (_measurement_row(reading_id, "baseline", rng) for reading_id in range(1, 3001)),
    )
    _insert_many(
        connection,
        "batch_handoffs",
        (
            "handoff_id",
            "pipeline_section",
            "medium_type",
            "started_at",
            "ended_at",
            "volume_m3",
            "handoff_status",
        ),
        (_batch_row(handoff_id, "baseline", rng) for handoff_id in range(1, 601)),
    )
    _insert_many(
        connection,
        "valve_status",
        (
            "status_id",
            "station_id",
            "pipeline_section",
            "observed_at",
            "valve_state",
            "pressure_mpa",
        ),
        (_valve_row(status_id, "baseline", rng) for status_id in range(1, 401)),
    )
    connection.commit()


def _baseline_summary(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    table: TableSpec,
    config: KernelConfig,
    seed: int,
) -> dict[str, Any]:
    row_count = int(
        connection.execute(
            f"SELECT COUNT(*) AS row_count FROM {quote_ident(table.name)}"
        ).fetchone()["row_count"]
    )
    sample_rows = fetch_sample_rows(
        connection,
        table.name,
        table.collect_columns,
        min(table.sample_limit, row_count),
        seed,
    )
    histograms = {}
    ndv = {}
    for column in table.collect_columns:
        values = [row.get(column) for row in sample_rows]
        histograms[column] = build_equi_depth_histogram(values, table.bucket_count)
        ndv[column] = estimate_ndv(
            values,
            row_count,
            low_cardinality_threshold=config.low_cardinality_threshold,
        )

    summary = {
        "run_id": run_id,
        "table_name": table.name,
        "version": 1,
        "status": "active",
        "table_rows": row_count,
        "changed_rows": None,
        "change_rate": None,
        "sample_rows": len(sample_rows),
        "sample_limit": table.sample_limit,
        "bucket_count": table.bucket_count,
        "low_cardinality_threshold": config.low_cardinality_threshold,
        "trigger_reason": "BASELINE_CREATION",
        "decision": "BASELINE_CAPTURE",
        "stale_degree": 0.0,
        "stale_threshold": config.stale_threshold,
        "collected_columns": list(table.collect_columns),
        "histograms": histograms,
        "ndv": ndv,
        "metadata": {
            "sample_seed": seed,
            "sample_method": "deterministic_rowid_hash_limit",
            "actual_row_count": row_count,
            "histogram_assignment": "sorted_rank",
            "change_rate_threshold": config.change_rate_threshold,
            "stale_threshold": config.stale_threshold,
        },
        "created_at": utc_now(),
    }
    insert_summary(connection, summary)
    append_ledger(
        connection,
        run_id=run_id,
        event="baseline_capture",
        table_name=table.name,
        version=1,
        trigger_reason="BASELINE_CREATION",
        decision="BASELINE_CAPTURE",
        collected_columns=list(table.collect_columns),
        sample_rows=len(sample_rows),
        stale_degree=0.0,
        detail={
            "table_rows": row_count,
            "sample_limit": table.sample_limit,
            "bucket_count": table.bucket_count,
        },
    )
    return {
        "table": table.name,
        "version": 1,
        "table_rows": row_count,
        "sample_rows": len(sample_rows),
        "bucket_count": table.bucket_count,
    }


def _apply_current_workload(
    connection: sqlite3.Connection,
    *,
    seed: int,
) -> dict[str, dict[str, int]]:
    rng = random.Random(seed + 1)
    update_rng = random.Random(seed + 2)
    change_counts: dict[str, dict[str, int]] = {}

    updated_measurement_ids = update_rng.sample(range(1, 3001), 2400)
    for reading_id in updated_measurement_ids:
        row = _measurement_row(reading_id, "current", rng)
        connection.execute(
            """
            UPDATE measurement_readings
            SET pipeline_section = ?, collected_at = ?, medium_type = ?,
                pressure_mpa = ?, flow_rate = ?, valve_state = ?
            WHERE reading_id = ?
            """,
            (row[1], row[2], row[3], row[4], row[5], row[6], reading_id),
        )
    _insert_many(
        connection,
        "measurement_readings",
        (
            "reading_id",
            "pipeline_section",
            "collected_at",
            "medium_type",
            "pressure_mpa",
            "flow_rate",
            "valve_state",
        ),
        (_measurement_row(reading_id, "current", rng) for reading_id in range(3001, 9001)),
    )
    change_counts["measurement_readings"] = {
        "updated_rows": len(updated_measurement_ids),
        "inserted_rows": 6000,
        "deleted_rows": 0,
    }

    _insert_many(
        connection,
        "batch_handoffs",
        (
            "handoff_id",
            "pipeline_section",
            "medium_type",
            "started_at",
            "ended_at",
            "volume_m3",
            "handoff_status",
        ),
        (_batch_row(handoff_id, "current", rng) for handoff_id in range(601, 641)),
    )
    change_counts["batch_handoffs"] = {
        "updated_rows": 0,
        "inserted_rows": 40,
        "deleted_rows": 0,
    }

    updated_valve_ids = update_rng.sample(range(1, 401), 150)
    for status_id in updated_valve_ids:
        row = _valve_row(status_id, "current", rng)
        connection.execute(
            """
            UPDATE valve_status
            SET station_id = ?, pipeline_section = ?, observed_at = ?,
                valve_state = ?, pressure_mpa = ?
            WHERE status_id = ?
            """,
            (row[1], row[2], row[3], row[4], row[5], status_id),
        )
    _insert_many(
        connection,
        "valve_status",
        (
            "status_id",
            "station_id",
            "pipeline_section",
            "observed_at",
            "valve_state",
            "pressure_mpa",
        ),
        (_valve_row(status_id, "current", rng) for status_id in range(401, 951)),
    )
    change_counts["valve_status"] = {
        "updated_rows": len(updated_valve_ids),
        "inserted_rows": 550,
        "deleted_rows": 0,
    }
    connection.commit()
    return change_counts


def _write_change_counts(
    path: str | Path,
    *,
    connection: sqlite3.Connection,
    config: KernelConfig,
    seed: int,
    baseline: Mapping[str, Mapping[str, Any]],
    changes: Mapping[str, Mapping[str, int]],
) -> dict[str, Any]:
    table_changes = {}
    for table in config.tables:
        row_count = int(
            connection.execute(
                f"SELECT COUNT(*) AS row_count FROM {quote_ident(table.name)}"
            ).fetchone()["row_count"]
        )
        parts = changes.get(table.name, {})
        changed_rows = sum(
            int(parts.get(key, 0))
            for key in ("updated_rows", "inserted_rows", "deleted_rows")
        )
        table_changes[table.name] = {
            "row_count": row_count,
            "changed_rows": changed_rows,
            "baseline_row_count": baseline[table.name]["table_rows"],
            **{key: int(value) for key, value in parts.items()},
        }

    payload = {
        "schema_version": 1,
        "sample_seed": seed,
        "generated_at": "2026-06-01T00:00:00Z",
        "baseline_run_id": f"prepare-{seed}",
        "tables": table_changes,
    }
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dumps_json(payload, pretty=True) + "\n", encoding="utf-8")
    return payload


def prepare_database(
    *,
    database: str | Path,
    config_path: str | Path,
    changes_path: str | Path,
    seed: int | None = None,
    force: bool = False,
) -> dict[str, Any]:
    config = load_config(config_path)
    selected_seed = config.sample_seed if seed is None else seed
    database_path = Path(database)
    if database_path.exists():
        if not force:
            raise PrepareError(
                "E_DATABASE_EXISTS",
                f"database already exists: {database_path}; use --force to recreate it",
                path=str(database_path),
            )
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(database_path) + suffix)
            if candidate.exists():
                candidate.unlink()

    connection = connect_database(database_path, create=True)
    try:
        initialize_store(connection)
        create_pipeline_schema(connection, config)
        _insert_seed_data(connection, selected_seed)
        run_id = f"prepare-{selected_seed}"
        baseline = {
            table.name: _baseline_summary(
                connection,
                run_id=run_id,
                table=table,
                config=config,
                seed=selected_seed,
            )
            for table in config.tables
        }
        change_counts = _apply_current_workload(connection, seed=selected_seed)
        changes_payload = _write_change_counts(
            changes_path,
            connection=connection,
            config=config,
            seed=selected_seed,
            baseline=baseline,
            changes=change_counts,
        )
        return {
            "status": "ok",
            "exit_code": 0,
            "business_codes": [],
            "database": str(database_path),
            "config": str(config_path),
            "changes_file": str(changes_path),
            "sample_seed": selected_seed,
            "baseline_summaries": baseline,
            "change_counts": changes_payload["tables"],
            "fake_data": {
                table_name: table_values["row_count"]
                for table_name, table_values in changes_payload["tables"].items()
            },
        }
    finally:
        connection.close()
