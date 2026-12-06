from __future__ import annotations

import random
import sqlite3
import json
from pathlib import Path
from typing import Any

from .model import (
    CATALOG_DDL,
    INDEX_DDL,
    PARTITION_DATES,
    SAMPLE_MANIFEST_DDL,
    TARGET_DATE,
    BatchSpec,
    catalog_row,
    create_partition_sql,
    expected_partition_definition,
    quote_ident,
    row_from_mapping,
    stable_geometry,
)
from .store import connect, insert_index_entries, expected_index_entries, create_unique_index


def _row(
    seed: int,
    tag: str,
    part_no: str,
    version: int,
    status: str,
    submitted_date: str,
) -> dict[str, Any]:
    return {
        "part_no": part_no,
        "version": version,
        "preview_status": status,
        "geometry_hash": stable_geometry(
            seed, tag, part_no, version, status
        ),
        "submitted_date": submitted_date,
    }


def _existing_rows(seed: int) -> dict[str, list[dict[str, Any]]]:
    definitions = {
        "2025-12-13": (
            ("ICE-1001", 1, "approved"),
            ("ICE-1100", 1, "draft"),
            ("ICE-1007", 1, "preview"),
            ("ICE-1008", 1, "rejected"),
        ),
        "2025-12-14": (
            ("ICE-1010", 1, "draft"),
            ("ICE-1011", 1, "preview"),
            ("ICE-1012", 1, "approved"),
            ("ICE-2005", 1, "draft"),
            ("ICE-2006", 1, "preview"),
        ),
        TARGET_DATE: (
            ("ICE-1002", 1, "approved"),
            ("ICE-1003", 1, "draft"),
            ("ICE-1004", 1, "approved"),
            ("ICE-1009", 1, "preview"),
            ("ICE-2001", 1, "draft"),
            ("ICE-3001", 1, "rejected"),
        ),
    }
    return {
        partition_date: [
            _row(seed, f"existing-{partition_date}", part_no, version, status, partition_date)
            for part_no, version, status in rows
        ]
        for partition_date, rows in definitions.items()
    }


def generate_samples(seed: int = 42) -> list[BatchSpec]:
    """Return deterministic staged batches for the supplied seed.

    The seed controls geometry digests and a small amount of auxiliary data.
    Conflict/fault keys remain stable so that reports are easy to audit.
    """

    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    if seed < 0 or seed > 2**32 - 1:
        raise ValueError("seed must be between 0 and 4294967295")

    rng = random.Random(seed)
    auxiliary_part = f"ICE-{rng.randrange(8000, 8999)}"
    auxiliary_version = rng.randrange(1, 4)
    auxiliary_status = rng.choice(("approved", "draft", "preview"))

    good_records = [
        _row(seed, "good", "ICE-1002", 1, "preview", TARGET_DATE),
        _row(seed, "good", "ICE-1003", 2, "approved", TARGET_DATE),
        _row(seed, "good", "ICE-2001", 2, "draft", TARGET_DATE),
        _row(seed, "good", "ICE-2002", 1, "approved", TARGET_DATE),
        _row(seed, "good", "ICE-2003", 1, "draft", TARGET_DATE),
        _row(seed, "good", "ICE-2004", 2, "preview", TARGET_DATE),
        _row(seed, "good", "ICE-1005", 1, "approved", TARGET_DATE),
        _row(seed, "good", "ICE-1006", 1, "rejected", TARGET_DATE),
        _row(seed, "good", "ICE-1010", 2, "draft", TARGET_DATE),
        _row(seed, "good", "ICE-1011", 2, "preview", TARGET_DATE),
        _row(seed, "good", "ICE-2007", 1, "approved", TARGET_DATE),
        _row(
            seed,
            "good",
            auxiliary_part,
            auxiliary_version,
            auxiliary_status,
            TARGET_DATE,
        ),
    ]

    bad_type_records = [
        _row(seed, "bad-type", "ICE-6001", 1, "preview", TARGET_DATE),
        _row(seed, "bad-type", "ICE-6002", 2, "approved", TARGET_DATE),
    ]
    bad_type_records[0]["version"] = "2"

    boundary_records = [
        _row(seed, "boundary", "ICE-5001", 1, "approved", TARGET_DATE),
        _row(seed, "boundary", "ICE-5002", 1, "preview", "2025-12-16"),
        _row(seed, "boundary", "ICE-5003", 1, "draft", "2025-12-14"),
    ]

    conflict_records = [
        _row(seed, "conflict", "ICE-3001", 1, "draft", TARGET_DATE),
        _row(seed, "conflict", "ICE-3001", 1, "preview", TARGET_DATE),
        _row(seed, "conflict", "ICE-1011", 1, "approved", TARGET_DATE),
        _row(seed, "conflict", "ICE-2006", 1, "rejected", TARGET_DATE),
        _row(seed, "conflict", "ICE-7001", 1, "draft", TARGET_DATE),
        _row(seed, "conflict", "ICE-7002", 2, "approved", TARGET_DATE),
    ]
    outside_records = [
        _row(seed, "outside", "ICE-8001", 1, "approved", "2025-12-20"),
    ]

    return [
        BatchSpec(
            batch_id="batch_20251215_ok",
            target_date=TARGET_DATE,
            table_name="stage_batch_20251215_ok",
            schema_variant="exact",
            records=good_records,
            description="结构一致、无跨分区冲突的正常预览批次",
            fault_plan={
                "duplicate_key": ("ICE-1002", 1),
                "missing_key": ("ICE-2002", 1),
                "orphan_key": ("ICE-3001", 1),
            },
        ),
        BatchSpec(
            batch_id="batch_20251215_bad_type",
            target_date=TARGET_DATE,
            table_name="stage_batch_20251215_bad_type",
            schema_variant="bad_type",
            records=bad_type_records,
            description="version 列声明为 TEXT，用于触发类型差异",
        ),
        BatchSpec(
            batch_id="batch_20251215_boundary",
            target_date=TARGET_DATE,
            table_name="stage_batch_20251215_boundary",
            schema_variant="boundary_wide",
            records=boundary_records,
            description="分区边界放宽且包含 12-14、12-16 越界日期",
        ),
        BatchSpec(
            batch_id="batch_20251215_conflicts",
            target_date=TARGET_DATE,
            table_name="stage_batch_20251215_conflicts",
            schema_variant="exact",
            records=conflict_records,
            description="批内重复键并与 12-14 分区已有记录冲突",
        ),
        BatchSpec(
            batch_id="batch_20251220_outside",
            target_date="2025-12-20",
            table_name="stage_batch_20251220_outside",
            schema_variant="exact",
            records=outside_records,
            description="目标分区定义越界，用于验证 E_BATCH_OUT_OF_BOUNDS",
        ),
    ]


def initialize_database(db_path: str | Path, seed: int = 42) -> dict[str, Any]:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()

    connection = connect(path)
    connection.executescript(
        CATALOG_DDL + ";\n" + SAMPLE_MANIFEST_DDL + ";\n" + INDEX_DDL + ";"
    )

    existing_rows = _existing_rows(seed)
    for partition_date in PARTITION_DATES:
        definition = expected_partition_definition(partition_date)
        connection.execute(
            create_partition_sql(definition.table_name, definition, "exact")
        )
        for row in existing_rows[partition_date]:
            _insert_row(connection, definition.table_name, row)
        connection.execute(
            """
            INSERT INTO partition_catalog
              (table_name, partition_date, partition_kind, batch_id, start_date,
               end_date, state, schema_variant, schema_signature, description)
            VALUES (?, ?, 'partition', ?, ?, ?, 'active', 'exact', ?, ?)
            """,
            (
                definition.table_name,
                partition_date,
                f"seed_partition_{partition_date.replace('-', '')}",
                definition.start_date,
                definition.end_date,
                definition.schema_signature,
                "固定种子预置分区",
            )
        )

    specs = generate_samples(seed)
    for spec in specs:
        definition = expected_partition_definition(spec.target_date)
        connection.execute(
            create_partition_sql(spec.table_name, definition, spec.schema_variant)
        )
        for row in spec.records:
            _insert_row(connection, spec.table_name, row)
        catalog = catalog_row(
            table_name=spec.table_name,
            partition_date=spec.target_date,
            kind="stage",
            batch_id=spec.batch_id,
            start_date=definition.start_date,
            end_date=definition.end_date,
            state="staged",
            schema_variant=spec.schema_variant,
            schema_signature=definition.schema_signature,
            description=spec.description,
        )
        connection.execute(
            """
            INSERT INTO partition_catalog
              (table_name, partition_date, partition_kind, batch_id, start_date,
               end_date, state, schema_variant, schema_signature, description)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(catalog[field] for field in (
                "table_name",
                "partition_date",
                "partition_kind",
                "batch_id",
                "start_date",
                "end_date",
                "state",
                "schema_variant",
                "schema_signature",
                "description",
            )),
        )
        fault_plan_json = None
        if spec.fault_plan is not None:
            fault_plan_json = json.dumps(
                {key: list(value) for key, value in spec.fault_plan.items()},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        connection.execute(
            """
            INSERT INTO sample_manifest
              (batch_id, seed, target_date, table_name, schema_variant,
               description, fault_plan_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                spec.batch_id,
                seed,
                spec.target_date,
                spec.table_name,
                spec.schema_variant,
                spec.description,
                fault_plan_json,
            )
        )

    active_rows = _active_rows_for_initialization(connection, existing_rows)
    entries = expected_index_entries(active_rows, starting_id=1)
    insert_index_entries(connection, entries)
    create_unique_index(connection)

    manifest = {
        "seed": seed,
        "batches": [
            {
                "batch_id": spec.batch_id,
                "target_date": spec.target_date,
                "table_name": spec.table_name,
                "schema_variant": spec.schema_variant,
                "row_count": len(spec.records),
                "description": spec.description,
                "fault_plan": (
                    None
                    if spec.fault_plan is None
                    else {
                        key: {"part_no": value[0], "version": value[1]}
                        for key, value in spec.fault_plan.items()
                    }
                ),
            }
            for spec in specs
        ],
        "partitions": list(PARTITION_DATES),
        "target_date": TARGET_DATE,
        "initial_index_entry_count": len(entries),
    }
    connection.close()
    return manifest


def _insert_row(
    connection: sqlite3.Connection,
    table_name: str,
    row: dict[str, Any],
) -> None:
    mapping = row_from_mapping(row)
    connection.execute(
        f"INSERT INTO {quote_ident(table_name)} "
        "(part_no, version, preview_status, geometry_hash, submitted_date) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            mapping["part_no"],
            mapping["version"],
            mapping["preview_status"],
            mapping["geometry_hash"],
            mapping["submitted_date"],
        ),
    )


def _active_rows_for_initialization(
    connection: sqlite3.Connection,
    existing_rows: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for partition_date in PARTITION_DATES:
        for row in existing_rows[partition_date]:
            enriched = dict(row)
            enriched["partition_date"] = partition_date
            enriched["source_batch"] = f"seed_partition_{partition_date.replace('-', '')}"
            rows.append(enriched)
    return rows
