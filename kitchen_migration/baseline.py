from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .database import canonical_hash, connect
from .normalize import normalize_pos_event, normalize_source_rows


BASELINE_SCHEMA = """
CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    order_no TEXT,
    channel TEXT,
    table_no TEXT,
    status TEXT,
    created_at TEXT NOT NULL,
    note TEXT,
    total_amount_cents INTEGER NOT NULL
);

CREATE TABLE order_items (
    item_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    line_no INTEGER NOT NULL,
    dish_code TEXT NOT NULL,
    dish_name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    line_amount_cents INTEGER NOT NULL,
    kitchen_batch TEXT NOT NULL,
    UNIQUE (order_id, line_no)
);

CREATE TABLE quarantine_items (
    quarantine_key TEXT PRIMARY KEY,
    source_version TEXT NOT NULL,
    source_row_id INTEGER,
    order_id TEXT,
    line_no INTEGER,
    item_hint TEXT,
    item_id TEXT,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE baseline_meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


def initialize_baseline(path: Path) -> None:
    if path.exists():
        path.unlink()
    conn = connect(path)
    try:
        conn.executescript(BASELINE_SCHEMA)
    finally:
        conn.close()


def _insert_order(conn, order: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO orders (
            order_id, order_no, channel, table_no, status, created_at, note,
            total_amount_cents
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(order_id) DO UPDATE SET
            order_no = COALESCE(orders.order_no, excluded.order_no),
            channel = COALESCE(excluded.channel, orders.channel),
            table_no = COALESCE(excluded.table_no, orders.table_no),
            status = excluded.status,
            created_at = COALESCE(orders.created_at, excluded.created_at),
            note = COALESCE(excluded.note, orders.note),
            total_amount_cents = excluded.total_amount_cents
        """,
        (
            order["order_id"],
            order.get("order_no"),
            order.get("channel"),
            order.get("table_no"),
            order.get("status"),
            order.get("created_at") or "1970-01-01T00:00:00+08:00",
            order.get("note"),
            order["total_amount_cents"],
        ),
    )


def _insert_item(conn, item: dict[str, Any], line_no: int | None = None) -> None:
    conn.execute(
        """
        INSERT INTO order_items (
            item_id, order_id, line_no, dish_code, dish_name, quantity,
            unit_price_cents, line_amount_cents, kitchen_batch
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item["item_id"],
            item["order_id"],
            item["line_no"] if line_no is None else line_no,
            item["dish_code"],
            item["dish_name"],
            item["quantity"],
            item["unit_price_cents"],
            item["line_amount_cents"],
            item["kitchen_batch"],
        ),
    )


def build_baseline(
    path: Path,
    snapshot_rows: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    """One-shot rebuild; deliberately has no batch or checkpoint machinery."""
    initialize_baseline(path)
    normalized = normalize_source_rows(snapshot_rows)
    conn = connect(path)
    accepted_events: list[dict[str, Any]] = []
    rejected_events: list[dict[str, Any]] = []
    sidelined_events: list[dict[str, Any]] = []
    try:
        conn.execute("BEGIN")
        for order in normalized["orders"]:
            _insert_order(conn, order)
        for item in normalized["items"]:
            _insert_item(conn, item)
        for row in normalized["quarantine"]:
            conn.execute(
                """
                INSERT INTO quarantine_items (
                    quarantine_key, source_version, source_row_id, order_id,
                    line_no, item_hint, item_id, reason_code, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["quarantine_key"],
                    row["source_version"],
                    row["source_row_id"],
                    row["order_id"],
                    row["line_no"],
                    row["item_hint"],
                    row["item_id"],
                    row["reason_code"],
                    row["reason"],
                ),
            )

        for event in events:
            if event["source"] == "KDS_NEW" and event["op"] == "set_kitchen_batch":
                item_id = (event.get("payload") or {}).get("item_id")
                new_batch = (event.get("payload") or {}).get("kitchen_batch")
                changed = conn.execute(
                    "UPDATE order_items SET kitchen_batch = ? WHERE item_id = ?",
                    (new_batch, item_id),
                ).rowcount
                record = {
                    "event_seq": event["seq"],
                    "result": "DIRECT_TARGET_UPDATE" if changed else "REJECTED",
                    "item_id": item_id,
                }
                (accepted_events if changed else rejected_events).append(record)
                continue

            event_norm = normalize_pos_event(event)
            if event_norm["result"] == "REJECTED":
                rejected_events.append(
                    {
                        "event_seq": event["seq"],
                        "result": "REJECTED",
                        "reason_code": event_norm["reason_code"],
                    }
                )
                continue
            order = event_norm["order"]
            item = event_norm["items"][0]
            _insert_order(conn, order)
            _insert_item(conn, item)
            accepted_events.append(
                {
                    "event_seq": event["seq"],
                    "result": event_norm["result"],
                    "order_id": order["order_id"],
                    "item_id": item["item_id"],
                }
            )
            for sidelined in event_norm["sideline"]:
                sidelined_events.append(
                    {
                        "event_seq": event["seq"],
                        "source_column": sidelined["source_column"],
                        "raw_value": str(sidelined["raw_value"]),
                    }
                )

        orders = [
            dict(row)
            for row in conn.execute(
                """
                SELECT order_id, order_no, channel, table_no, status, created_at,
                       note, total_amount_cents
                FROM orders ORDER BY order_id
                """
            )
        ]
        items = [
            dict(row)
            for row in conn.execute(
                """
                SELECT item_id, order_id, line_no, dish_code, dish_name, quantity,
                       unit_price_cents, line_amount_cents, kitchen_batch
                FROM order_items ORDER BY item_id
                """
            )
        ]
        quarantine = [
            dict(row)
            for row in conn.execute(
                """
                SELECT quarantine_key, source_version, source_row_id, order_id,
                       line_no, item_hint, item_id, reason_code, reason
                FROM quarantine_items ORDER BY quarantine_key
                """
            )
        ]
        state_hash = canonical_hash(
            {"orders": orders, "order_items": items, "quarantine": quarantine}
        )
        stats = {
            "orders": len(orders),
            "items": len(items),
            "quarantine": len(quarantine),
            "orphan_details": sum(
                1 for row in quarantine if row["reason_code"] == "ORPHAN_DETAIL"
            ),
            "amount_conversion_cases": normalized["stats"]["yuan_converted_rows"],
            "kitchen_default_cases": normalized["stats"]["kitchen_default_rows"],
            "accepted_events": len(accepted_events),
            "rejected_events": len(rejected_events),
            "sidelined_event_values": len(sidelined_events),
            "state_hash": state_hash,
        }
        conn.executemany(
            "INSERT INTO baseline_meta(key, value_json) VALUES (?, ?)",
            [
                ("stats", json.dumps(stats, ensure_ascii=False, sort_keys=True)),
                (
                    "accepted_events",
                    json.dumps(accepted_events, ensure_ascii=False, sort_keys=True),
                ),
                (
                    "rejected_events",
                    json.dumps(rejected_events, ensure_ascii=False, sort_keys=True),
                ),
                (
                    "sidelined_events",
                    json.dumps(sidelined_events, ensure_ascii=False, sort_keys=True),
                ),
            ],
        )
        conn.commit()
        return stats
    finally:
        conn.close()

