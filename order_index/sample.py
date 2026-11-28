from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Configuration, quote_identifier, quote_literal
from .db import (
    begin_logical_transaction,
    connect,
    initialize_base_schema,
    initialize_meta,
    transaction,
)


ORDER_COUNT = 60
ITEMS_PER_ORDER = 3
STORE_COUNT = 6
BUSINESS_DATES = ("2026-11-29", "2026-11-28", "2026-11-30")
DISH_COUNT = 18


def runtime_paths(workdir: str | Path) -> dict[str, Path]:
    root = Path(workdir)
    return {
        "root": root,
        "db": root / "orders.db",
        "events": root / "events.json",
        "report": root / "report.json",
        "human_report": root / "report.txt",
    }


def reset_workspace(workdir: str | Path) -> None:
    paths = runtime_paths(workdir)
    paths["root"].mkdir(parents=True, exist_ok=True)
    for key in ("db", "events", "report", "human_report"):
        path = paths[key]
        for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
            if candidate.exists():
                candidate.unlink()


def _baseline_rows() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    orders: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    item_id = 1
    for order_id in range(1, ORDER_COUNT + 1):
        store_id = f"S{1 + (order_id - 1) % STORE_COUNT:02d}"
        business_date = BUSINESS_DATES[(order_id - 1) % len(BUSINESS_DATES)]
        orders.append(
            {
                "order_id": order_id,
                "store_id": store_id,
                "business_date": business_date,
                "table_no": f"T{1 + (order_id - 1) % 12:02d}",
                "status": "open" if order_id % 2 else "preparing",
                "channel": ("counter", "mobile", "delivery")[(order_id - 1) % 3],
                "updated_tick": 0,
            }
        )
        for offset in range(ITEMS_PER_ORDER):
            dish_code = f"D{1 + ((order_id - 1) * ITEMS_PER_ORDER + offset) % DISH_COUNT:03d}"
            items.append(
                {
                    "item_id": item_id,
                    "order_id": order_id,
                    "dish_code": dish_code,
                    "dish_name": f"菜品{dish_code[1:]}",
                    "quantity": 1 + (item_id % 3),
                    "kitchen_state": "queued" if item_id % 2 else "ready",
                    "updated_tick": 0,
                }
            )
            item_id += 1
    return orders, items


def _event(event_id: int, phase: str, label: str, actions: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    payload = {
        "event_id": event_id,
        "phase": phase,
        "label": label,
        "actions": actions,
    }
    payload.update(extra)
    return payload


def _build_event_stream() -> dict[str, Any]:
    events = [
        _event(
            101,
            "scan",
            "scan_non_key_update",
            [{"table": "order_headers", "op": "update", "row_id": 45, "changes": {"status": "ready"}}],
            at_chunk=1,
        ),
        _event(
            102,
            "scan",
            "scan_header_key_change",
            [{"table": "order_headers", "op": "update", "row_id": 10, "changes": {"business_date": "2026-12-01"}}],
            at_chunk=2,
        ),
        _event(
            103,
            "scan",
            "scan_header_insert",
            [
                {
                    "table": "order_headers",
                    "op": "insert",
                    "row": {
                        "order_id": 9000,
                        "store_id": "S04",
                        "business_date": "2026-11-28",
                        "table_no": "T04",
                        "status": "open",
                        "channel": "mobile",
                        "updated_tick": 1,
                    },
                }
            ],
            at_chunk=3,
        ),
        _event(
            104,
            "scan",
            "scan_item_delete",
            [{"table": "order_items", "op": "delete", "row_id": 90}],
            at_chunk=4,
        ),
        _event(
            105,
            "scan",
            "scan_item_key_change",
            [{"table": "order_items", "op": "update", "row_id": 31, "changes": {"dish_code": "D017"}}],
            at_chunk=5,
        ),
        _event(
            106,
            "scan",
            "scan_nocase_update",
            [{"table": "order_items", "op": "update", "row_id": 60, "changes": {"dish_code": "d006"}}],
            at_chunk=6,
        ),
        _event(
            107,
            "scan",
            "scan_item_key_change_2",
            [{"table": "order_items", "op": "update", "row_id": 120, "changes": {"dish_code": "D018"}}],
            at_chunk=7,
        ),
        _event(
            108,
            "scan",
            "scan_item_insert",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9500,
                        "order_id": 9000,
                        "dish_code": "D011",
                        "dish_name": "菜品011",
                        "quantity": 2,
                        "kitchen_state": "queued",
                        "updated_tick": 2,
                    },
                }
            ],
            at_chunk=7,
        ),
        _event(
            201,
            "replay",
            "replay_insert_then_delete_header",
            [
                {
                    "table": "order_headers",
                    "op": "insert",
                    "row": {
                        "order_id": 9100,
                        "store_id": "S02",
                        "business_date": "2026-11-28",
                        "table_no": "T07",
                        "status": "open",
                        "channel": "counter",
                        "updated_tick": 3,
                    },
                }
            ],
        ),
        _event(
            202,
            "replay",
            "replay_update_inserted_header",
            [{"table": "order_headers", "op": "update", "row_id": 9100, "changes": {"store_id": "S06"}}],
        ),
        _event(
            203,
            "replay",
            "replay_delete_inserted_header",
            [{"table": "order_headers", "op": "delete", "row_id": 9100}],
        ),
        _event(
            204,
            "replay",
            "replay_insert_item",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9600,
                        "order_id": 2,
                        "dish_code": "D010",
                        "dish_name": "菜品010",
                        "quantity": 1,
                        "kitchen_state": "queued",
                        "updated_tick": 4,
                    },
                }
            ],
        ),
        _event(
            205,
            "replay",
            "replay_item_key_change_a",
            [{"table": "order_items", "op": "update", "row_id": 9600, "changes": {"dish_code": "D011"}}],
        ),
        _event(
            206,
            "replay",
            "replay_item_key_change_b",
            [{"table": "order_items", "op": "update", "row_id": 9600, "changes": {"dish_code": "D010"}}],
        ),
        _event(
            207,
            "replay",
            "replay_non_key_update",
            [{"table": "order_headers", "op": "update", "row_id": 44, "changes": {"channel": "delivery"}}],
        ),
        _event(
            208,
            "replay",
            "replay_item_key_change",
            [{"table": "order_items", "op": "update", "row_id": 30, "changes": {"dish_code": "D016"}}],
        ),
        _event(
            209,
            "replay",
            "replay_item_key_change_2",
            [{"table": "order_items", "op": "update", "row_id": 130, "changes": {"dish_code": "D001"}}],
        ),
        _event(
            210,
            "replay",
            "replay_item_delete",
            [{"table": "order_items", "op": "delete", "row_id": 150}],
        ),
        _event(
            211,
            "replay",
            "replay_key_change_after_delete",
            [{"table": "order_items", "op": "update", "row_id": 149, "changes": {"dish_code": "D006"}}],
        ),
        _event(
            212,
            "replay",
            "replay_duplicate_after_delete_rejected",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9800,
                        "order_id": 50,
                        "dish_code": "D006",
                        "dish_name": "菜品006",
                        "quantity": 1,
                        "kitchen_state": "queued",
                        "updated_tick": 5,
                    },
                }
            ],
        ),
        _event(
            301,
            "switch",
            "switch_duplicate_insert_first",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9701,
                        "order_id": 1,
                        "dish_code": "D999",
                        "dish_name": "菜品999",
                        "quantity": 1,
                        "kitchen_state": "queued",
                        "updated_tick": 5,
                    },
                }
            ],
        ),
        _event(
            302,
            "switch",
            "switch_duplicate_insert_second",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9702,
                        "order_id": 1,
                        "dish_code": "d999",
                        "dish_name": "菜品999",
                        "quantity": 2,
                        "kitchen_state": "queued",
                        "updated_tick": 6,
                    },
                }
            ],
        ),
        _event(
            401,
            "post",
            "post_insert_header",
            [
                {
                    "table": "order_headers",
                    "op": "insert",
                    "row": {
                        "order_id": 9200,
                        "store_id": "S05",
                        "business_date": "2026-11-30",
                        "table_no": "T10",
                        "status": "open",
                        "channel": "mobile",
                        "updated_tick": 7,
                    },
                }
            ],
        ),
        _event(
            402,
            "post",
            "post_insert_item",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9703,
                        "order_id": 9200,
                        "dish_code": "D008",
                        "dish_name": "菜品008",
                        "quantity": 1,
                        "kitchen_state": "queued",
                        "updated_tick": 8,
                    },
                }
            ],
        ),
        _event(
            403,
            "post",
            "post_item_key_change",
            [{"table": "order_items", "op": "update", "row_id": 9703, "changes": {"dish_code": "D009"}}],
        ),
        _event(
            404,
            "post",
            "post_item_delete",
            [{"table": "order_items", "op": "delete", "row_id": 9703}],
        ),
        _event(
            405,
            "post",
            "post_bypass_fault",
            [{"table": "order_headers", "op": "update", "row_id": 25, "changes": {"business_date": "2026-12-02"}}],
            maintenance="bypass",
        ),
        _event(
            406,
            "post",
            "post_insert_item_after_fault",
            [
                {
                    "table": "order_items",
                    "op": "insert",
                    "row": {
                        "item_id": 9704,
                        "order_id": 2,
                        "dish_code": "D008",
                        "dish_name": "菜品008",
                        "quantity": 3,
                        "kitchen_state": "ready",
                        "updated_tick": 9,
                    },
                }
            ],
        ),
        _event(
            407,
            "post",
            "post_header_key_change",
            [{"table": "order_headers", "op": "update", "row_id": 9200, "changes": {"store_id": "S06"}}],
        ),
    ]
    return {
        "seed": 20261129,
        "order_count": ORDER_COUNT,
        "item_count": ORDER_COUNT * ITEMS_PER_ORDER,
        "events": events,
    }


def _key_union_columns(configuration: Configuration, table: str) -> list[str]:
    columns: list[str] = []
    for definition in configuration.indexes_for_table(table):
        for key in definition.key_columns:
            if key.name not in columns:
                columns.append(key.name)
    return columns


def install_cdc_triggers(path: str | Path, configuration: Configuration) -> None:
    connection = connect(path)
    try:
        for table in ("order_headers", "order_items"):
            columns = _key_union_columns(configuration, table)
            row_id_column = next(
                definition.row_id_column
                for definition in configuration.indexes
                if definition.table == table
            )
            old_json = "json_object(" + ", ".join(
                f"{quote_literal(column)}, OLD.{quote_identifier(column)}"
                for column in columns
            ) + ")"
            new_json = "json_object(" + ", ".join(
                f"{quote_literal(column)}, NEW.{quote_identifier(column)}"
                for column in columns
            ) + ")"
            txn_expr = "(SELECT COALESCE(MAX(txn_id), 0) FROM _cdc_txn)"
            for suffix in ("insert", "update", "delete"):
                connection.execute(f"DROP TRIGGER IF EXISTS {quote_identifier(f'_cdc_{table}_{suffix}')}")
            connection.executescript(
                f"""
                CREATE TRIGGER {quote_identifier(f'_cdc_{table}_insert')}
                AFTER INSERT ON {quote_identifier(table)}
                BEGIN
                    INSERT INTO _cdc_log(txn_id, table_name, op, row_id, old_values, new_values)
                    VALUES (
                        {txn_expr},
                        {quote_literal(table)},
                        'insert',
                        NEW.{quote_identifier(row_id_column)},
                        NULL,
                        {new_json}
                    );
                END;

                CREATE TRIGGER {quote_identifier(f'_cdc_{table}_update')}
                AFTER UPDATE ON {quote_identifier(table)}
                BEGIN
                    INSERT INTO _cdc_log(txn_id, table_name, op, row_id, old_values, new_values)
                    VALUES (
                        {txn_expr},
                        {quote_literal(table)},
                        'update',
                        NEW.{quote_identifier(row_id_column)},
                        {old_json},
                        {new_json}
                    );
                END;

                CREATE TRIGGER {quote_identifier(f'_cdc_{table}_delete')}
                AFTER DELETE ON {quote_identifier(table)}
                BEGIN
                    INSERT INTO _cdc_log(txn_id, table_name, op, row_id, old_values, new_values)
                    VALUES (
                        {txn_expr},
                        {quote_literal(table)},
                        'delete',
                        OLD.{quote_identifier(row_id_column)},
                        {old_json},
                        NULL
                    );
                END;
                """
            )
    finally:
        connection.close()


def prepare_workspace(workdir: str | Path, configuration: Configuration) -> dict[str, Any]:
    reset_workspace(workdir)
    paths = runtime_paths(workdir)
    initialize_meta(paths["db"])
    initialize_base_schema(paths["db"])

    orders, items = _baseline_rows()
    connection = connect(paths["db"])
    try:
        with transaction(connection):
            begin_logical_transaction(connection, kind="seed", label="deterministic-baseline")
            for row in orders:
                connection.execute(
                    """
                    INSERT INTO order_headers
                        (order_id, store_id, business_date, table_no, status, channel, updated_tick)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["order_id"],
                        row["store_id"],
                        row["business_date"],
                        row["table_no"],
                        row["status"],
                        row["channel"],
                        row["updated_tick"],
                    ),
                )
            for row in items:
                connection.execute(
                    """
                    INSERT INTO order_items
                        (item_id, order_id, dish_code, dish_name, quantity, kitchen_state, updated_tick)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["item_id"],
                        row["order_id"],
                        row["dish_code"],
                        row["dish_name"],
                        row["quantity"],
                        row["kitchen_state"],
                        row["updated_tick"],
                    ),
                )
        install_cdc_triggers(paths["db"], configuration)
        connection.execute(
            """
            UPDATE _build_state
            SET stage = 'SEEDED', snapshot_txn_seq = (SELECT MAX(txn_id) FROM _cdc_txn),
                snapshot_change_id = 0, report_json = '{}'
            """
        )
        for definition in configuration.indexes:
            connection.execute(
                """
                INSERT OR REPLACE INTO _index_state
                    (index_id, state, version)
                VALUES (?, 'ABSENT', 0)
                """,
                (definition.id,),
            )
        for phase in ("pre", "scan", "replay", "switch", "post"):
            connection.execute(
                "INSERT OR IGNORE INTO _event_cursor(phase, last_event_id) VALUES (?, 0)",
                (phase,),
            )
    finally:
        connection.close()

    event_stream = _build_event_stream()
    event_stream["seed"] = configuration.seed
    paths["events"].write_text(
        json.dumps(event_stream, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return event_stream


def load_event_stream(workdir: str | Path) -> dict[str, Any]:
    path = runtime_paths(workdir)["events"]
    return json.loads(path.read_text(encoding="utf-8"))


def event_lookup(event_stream: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(event["event_id"]): event for event in event_stream["events"]}


def verify_seed_uniqueness(path: str | Path) -> tuple[int, int]:
    connection = connect(path, readonly=True)
    try:
        header_count = int(connection.execute("SELECT COUNT(*) FROM order_headers").fetchone()[0])
        item_count = int(connection.execute("SELECT COUNT(*) FROM order_items").fetchone()[0])
        return header_count, item_count
    finally:
        connection.close()
