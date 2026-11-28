from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .generator import LEGACY_COLUMNS
from .normalize import normalize_pos_event, normalize_source_rows


SIMULATED_RUN_AT = "2026-11-29T13:00:00+08:00"


SCHEMA_SQL = """
CREATE TABLE legacy_orders (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_version TEXT NOT NULL,
    source_table TEXT,
    order_id TEXT,
    order_sn TEXT,
    order_time TEXT,
    placed_at TEXT,
    dining_type TEXT,
    source_channel TEXT,
    table_code TEXT,
    status TEXT,
    order_note TEXT,
    rider_note TEXT,
    dish_id TEXT,
    dish_code TEXT,
    dish_name TEXT,
    qty INTEGER,
    quantity INTEGER,
    line_no INTEGER,
    unit_price_cents INTEGER,
    unit_price_yuan TEXT,
    line_total_cents INTEGER,
    amount_yuan TEXT,
    order_total_cents INTEGER,
    payable_amount_yuan TEXT,
    delivery_fee_yuan TEXT,
    promo_code TEXT,
    table_note TEXT,
    _event_seq INTEGER,
    migrated_batch INTEGER
);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    order_no TEXT,
    channel TEXT,
    table_no TEXT,
    status TEXT,
    created_at TEXT NOT NULL,
    note TEXT,
    total_amount_cents INTEGER NOT NULL,
    provenance_batch INTEGER,
    provenance_row_id INTEGER,
    write_origin TEXT NOT NULL DEFAULT 'MIGRATION',
    origin_event_seq INTEGER
);

CREATE TABLE order_items (
    item_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    line_no INTEGER NOT NULL,
    dish_code TEXT NOT NULL,
    dish_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents INTEGER NOT NULL,
    line_amount_cents INTEGER NOT NULL,
    kitchen_batch TEXT NOT NULL DEFAULT 'KITCHEN-PENDING',
    provenance_batch INTEGER,
    provenance_row_id INTEGER,
    write_origin TEXT NOT NULL DEFAULT 'MIGRATION',
    origin_event_seq INTEGER,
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
    reason TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    batch_no INTEGER
);

CREATE TABLE migration_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    committed_batch INTEGER NOT NULL,
    view_mode TEXT NOT NULL,
    view_generation INTEGER NOT NULL,
    next_event_seq INTEGER NOT NULL,
    state_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE batch_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    event_seq_from INTEGER,
    event_seq_to INTEGER,
    event_seqs_json TEXT NOT NULL,
    rows_migrated INTEGER NOT NULL DEFAULT 0,
    orders_inserted INTEGER NOT NULL DEFAULT 0,
    items_inserted INTEGER NOT NULL DEFAULT 0,
    quarantine_inserted INTEGER NOT NULL DEFAULT 0,
    checkpoint_before TEXT NOT NULL,
    checkpoint_after TEXT NOT NULL,
    view_before TEXT,
    view_after TEXT,
    undo_json TEXT,
    note TEXT
);

CREATE TABLE rollback_log (
    rollback_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_no INTEGER NOT NULL,
    attempt_id INTEGER,
    rolled_back_at TEXT NOT NULL,
    removed_items INTEGER NOT NULL,
    removed_orders INTEGER NOT NULL,
    removed_quarantine INTEGER NOT NULL,
    restored_legacy_rows INTEGER NOT NULL,
    event_seqs_json TEXT NOT NULL,
    view_restored TEXT NOT NULL,
    checkpoint_restored TEXT NOT NULL,
    state_hash_after TEXT NOT NULL,
    note TEXT
);

CREATE TABLE control_log (
    log_id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    batch_no INTEGER,
    detail TEXT NOT NULL
);

CREATE TABLE write_attribution (
    event_seq INTEGER PRIMARY KEY,
    batch_no INTEGER NOT NULL,
    at TEXT NOT NULL,
    source TEXT NOT NULL,
    op TEXT NOT NULL,
    result TEXT NOT NULL,
    target_table TEXT,
    target_keys_json TEXT,
    conversion TEXT,
    semantics TEXT,
    reason TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE rejected_writes (
    event_seq INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    source TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    batch_no INTEGER NOT NULL,
    raw_json TEXT NOT NULL
);

CREATE TABLE sidelined_writes (
    event_seq INTEGER NOT NULL,
    source_column TEXT NOT NULL,
    raw_value TEXT,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    action TEXT NOT NULL,
    batch_no INTEGER NOT NULL,
    PRIMARY KEY (event_seq, source_column)
);

CREATE TABLE _apply_context (
    event_seq INTEGER
);

CREATE INDEX idx_legacy_range ON legacy_orders(row_id, migrated_batch);
CREATE INDEX idx_items_order ON order_items(order_id, line_no);
"""


POS_V1_COLUMNS = [
    "order_id",
    "order_time",
    "dining_type",
    "table_code",
    "dish_id",
    "dish_name",
    "qty",
    "unit_price_cents",
    "line_total_cents",
    "order_total_cents",
    "order_note",
]


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def _legacy_view_sql() -> str:
    return """
CREATE VIEW pos_orders AS
SELECT order_id, order_time, dining_type, table_code, dish_id, dish_name,
       qty, unit_price_cents, line_total_cents, order_total_cents, order_note
FROM legacy_orders
WHERE migrated_batch IS NULL;
"""


def _legacy_trigger_sql() -> str:
    return """
CREATE TRIGGER trg_pos_orders_insert
INSTEAD OF INSERT ON pos_orders
BEGIN
    INSERT INTO legacy_orders (
        source_version, source_table, order_id, order_time, dining_type, table_code,
        status, dish_id, dish_name, qty, unit_price_cents, line_total_cents,
        order_total_cents, order_note, _event_seq, migrated_batch
    ) VALUES (
        'v1_opening', 'pos_orders', NEW.order_id, NEW.order_time, NEW.dining_type,
        NEW.table_code, 'POS_VIEW', NEW.dish_id, NEW.dish_name, NEW.qty,
        NEW.unit_price_cents, NEW.line_total_cents, NEW.order_total_cents,
        NEW.order_note, (SELECT event_seq FROM _apply_context LIMIT 1), NULL
    );
END;
"""


def _target_view_sql() -> str:
    return """
CREATE VIEW pos_orders AS
SELECT o.order_id, o.created_at AS order_time, o.channel AS dining_type,
       o.table_no AS table_code, i.dish_code AS dish_id, i.dish_name,
       i.quantity AS qty, i.unit_price_cents,
       i.line_amount_cents AS line_total_cents,
       o.total_amount_cents AS order_total_cents,
       o.note AS order_note
FROM order_items i
JOIN orders o ON o.order_id = i.order_id;
"""


def _target_trigger_sql() -> str:
    return """
CREATE TRIGGER trg_pos_orders_insert
INSTEAD OF INSERT ON pos_orders
BEGIN
    INSERT INTO orders (
        order_id, order_no, channel, table_no, status, created_at, note,
        total_amount_cents, provenance_batch, provenance_row_id,
        write_origin, origin_event_seq
    ) VALUES (
        NEW.order_id, NULL, NEW.dining_type, NEW.table_code, 'POS_VIEW',
        NEW.order_time, NEW.order_note, NEW.order_total_cents, NULL, NULL,
        'EVENT_VIEW', (SELECT event_seq FROM _apply_context LIMIT 1)
    )
    ON CONFLICT(order_id) DO UPDATE SET
        channel = COALESCE(excluded.channel, orders.channel),
        table_no = COALESCE(excluded.table_no, orders.table_no),
        status = excluded.status,
        created_at = COALESCE(orders.created_at, excluded.created_at),
        note = COALESCE(excluded.note, orders.note),
        total_amount_cents = excluded.total_amount_cents,
        write_origin = 'EVENT_VIEW',
        origin_event_seq = excluded.origin_event_seq;

    INSERT INTO order_items (
        item_id, order_id, line_no, dish_code, dish_name, quantity,
        unit_price_cents, line_amount_cents, kitchen_batch,
        provenance_batch, provenance_row_id, write_origin, origin_event_seq
    ) VALUES (
        'POS-' || printf('%06d', (SELECT event_seq FROM _apply_context LIMIT 1)),
        NEW.order_id,
        COALESCE((SELECT MAX(line_no) FROM order_items WHERE order_id = NEW.order_id), 0) + 1,
        NEW.dish_id, NEW.dish_name, NEW.qty, NEW.unit_price_cents,
        NEW.line_total_cents, 'KITCHEN-PENDING', NULL, NULL, 'EVENT_VIEW',
        (SELECT event_seq FROM _apply_context LIMIT 1)
    );
END;
"""


def install_view(conn: sqlite3.Connection, mode: str) -> None:
    conn.execute("DROP TRIGGER IF EXISTS trg_pos_orders_insert")
    conn.execute("DROP VIEW IF EXISTS pos_orders")
    if mode == "legacy":
        conn.execute(_legacy_view_sql())
        conn.execute(_legacy_trigger_sql())
    elif mode == "target":
        conn.execute(_target_view_sql())
        conn.execute(_target_trigger_sql())
    else:
        raise ValueError(f"unknown view mode: {mode}")


def initialize_database(path: Path) -> None:
    if path.exists():
        path.unlink()
    conn = connect(path)
    try:
        conn.executescript(SCHEMA_SQL)
        install_view(conn, "legacy")
        state_hash = compute_state_hash(conn)
        conn.execute(
            """
            INSERT INTO migration_state (
                id, committed_batch, view_mode, view_generation,
                next_event_seq, state_hash, updated_at
            ) VALUES (1, 0, 'legacy', 0, 1, ?, ?)
            """,
            (state_hash, SIMULATED_RUN_AT),
        )
    finally:
        conn.close()


def get_state(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM migration_state WHERE id = 1").fetchone()
    if row is None:
        raise RuntimeError("migration_state 未初始化")
    return dict(row)


def checkpoint(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "committed_batch": state["committed_batch"],
        "view_mode": state["view_mode"],
        "view_generation": state["view_generation"],
        "next_event_seq": state["next_event_seq"],
        "state_hash": state["state_hash"],
    }


def canonical_hash(payload: Any) -> str:
    raw = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_state_hash(conn: sqlite3.Connection) -> str:
    orders = [
        dict(row)
        for row in conn.execute(
            """
            SELECT order_id, order_no, channel, table_no, status, created_at, note,
                   total_amount_cents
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
            SELECT quarantine_key, source_version, source_row_id, order_id, line_no,
                   item_hint, item_id, reason_code, reason
            FROM quarantine_items ORDER BY quarantine_key
            """
        )
    ]
    return canonical_hash(
        {"orders": orders, "order_items": items, "quarantine": quarantine}
    )


def _set_apply_context(conn: sqlite3.Connection, event_seq: int) -> None:
    conn.execute("DELETE FROM _apply_context")
    conn.execute("INSERT INTO _apply_context(event_seq) VALUES (?)", (event_seq,))


def _insert_normalized_batch(
    conn: sqlite3.Connection,
    normalized: dict[str, Any],
    batch_no: int,
) -> dict[str, int]:
    orders_inserted = 0
    items_inserted = 0
    quarantine_inserted = 0
    for order in normalized["orders"]:
        conn.execute(
            """
            INSERT INTO orders (
                order_id, order_no, channel, table_no, status, created_at, note,
                total_amount_cents, provenance_batch, provenance_row_id,
                write_origin, origin_event_seq
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'MIGRATION', ?)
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
                batch_no,
                order.get("_provenance_row_id"),
                None,
            ),
        )
        orders_inserted += 1
    for item in normalized["items"]:
        conn.execute(
            """
            INSERT INTO order_items (
                item_id, order_id, line_no, dish_code, dish_name, quantity,
                unit_price_cents, line_amount_cents, kitchen_batch,
                provenance_batch, provenance_row_id, write_origin, origin_event_seq
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'MIGRATION', ?)
            """,
            (
                item["item_id"],
                item["order_id"],
                item["line_no"],
                item["dish_code"],
                item["dish_name"],
                item["quantity"],
                item["unit_price_cents"],
                item["line_amount_cents"],
                item["kitchen_batch"],
                batch_no,
                item["_source_row_id"],
                item.get("_source_event_seq"),
            ),
        )
        items_inserted += 1
    for row in normalized["quarantine"]:
        conn.execute(
            """
            INSERT INTO quarantine_items (
                quarantine_key, source_version, source_row_id, order_id, line_no,
                item_hint, item_id, reason_code, reason, raw_json, batch_no
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                row["raw_json"],
                batch_no,
            ),
        )
        quarantine_inserted += 1
    return {
        "orders_inserted": orders_inserted,
        "items_inserted": items_inserted,
        "quarantine_inserted": quarantine_inserted,
    }


def _migrate_source_range(
    conn: sqlite3.Connection,
    batch: dict[str, Any],
) -> dict[str, int]:
    rows = [
        dict(row)
        for row in conn.execute(
            """
            SELECT * FROM legacy_orders
            WHERE row_id BETWEEN ? AND ? AND migrated_batch IS NULL
            ORDER BY row_id
            """,
            (batch["row_start"], batch["row_end"]),
        )
    ]
    normalized = normalize_source_rows(rows)
    stats = _insert_normalized_batch(conn, normalized, batch["batch_no"])
    if rows:
        placeholders = ",".join("?" for _ in rows)
        conn.execute(
            f"UPDATE legacy_orders SET migrated_batch = ? WHERE row_id IN ({placeholders})",
            [batch["batch_no"], *[row["row_id"] for row in rows]],
        )
    stats["rows_migrated"] = len(rows)
    return stats


def _record_attribution(
    conn: sqlite3.Connection,
    event: dict[str, Any],
    batch_no: int,
    *,
    result: str,
    target_table: str | None,
    target_keys: dict[str, Any] | None,
    conversion: str,
    semantics: str,
    reason: str,
) -> None:
    conn.execute(
        """
        INSERT INTO write_attribution (
            event_seq, batch_no, at, source, op, result, target_table,
            target_keys_json, conversion, semantics, reason, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event["seq"],
            batch_no,
            event["at"],
            event["source"],
            event["op"],
            result,
            target_table,
            json.dumps(target_keys, ensure_ascii=False, sort_keys=True)
            if target_keys is not None
            else None,
            conversion,
            semantics,
            reason,
            json.dumps(event.get("payload") or {}, ensure_ascii=False, sort_keys=True),
        ),
    )


def _apply_events(
    conn: sqlite3.Connection,
    events: list[dict[str, Any]],
    batch_no: int,
    view_mode_at_start: str,
) -> dict[str, Any]:
    applied: list[int] = []
    kds_old_values: list[dict[str, Any]] = []
    for event in events:
        applied.append(event["seq"])
        _set_apply_context(conn, event["seq"])
        if event["source"] == "KDS_NEW" and event["op"] == "set_kitchen_batch":
            item_id = (event.get("payload") or {}).get("item_id")
            new_batch = (event.get("payload") or {}).get("kitchen_batch")
            prior = conn.execute(
                """
                SELECT kitchen_batch, origin_event_seq
                FROM order_items WHERE item_id = ?
                """,
                (item_id,),
            ).fetchone()
            if prior is None:
                reason = "厨房写入引用的明细尚不存在；拒绝而非创建无订单归属的明细。"
                conn.execute(
                    """
                    INSERT INTO rejected_writes (
                        event_seq, at, source, reason_code, reason, batch_no, raw_json
                    ) VALUES (?, ?, ?, 'UNKNOWN_ITEM_REFERENCE', ?, ?, ?)
                    """,
                    (
                        event["seq"],
                        event["at"],
                        event["source"],
                        reason,
                        batch_no,
                        json.dumps(event, ensure_ascii=False, sort_keys=True),
                    ),
                )
                _record_attribution(
                    conn,
                    event,
                    batch_no,
                    result="REJECTED",
                    target_table=None,
                    target_keys={"item_id": item_id},
                    conversion="NONE",
                    semantics="无法定位目标明细，语义未落地",
                    reason=reason,
                )
                continue
            conn.execute(
                """
                UPDATE order_items
                SET kitchen_batch = ?, origin_event_seq = ?
                WHERE item_id = ?
                """,
                (new_batch, event["seq"], item_id),
            )
            kds_old_values.append(
                {
                    "item_id": item_id,
                    "previous_kitchen_batch": prior["kitchen_batch"],
                    "previous_origin_event_seq": prior["origin_event_seq"],
                }
            )
            _record_attribution(
                conn,
                event,
                batch_no,
                result="DIRECT_TARGET_UPDATE",
                target_table="order_items",
                target_keys={"item_id": item_id, "order_id": None},
                conversion="TEXT_IDENTITY",
                semantics=f"kitchen_batch -> {new_batch}；订单归属不变。",
                reason="新版厨房应用直接读取并更新目标 order_items。",
            )
            continue

        normalized = normalize_pos_event(event)
        if normalized["result"] == "REJECTED":
            conn.execute(
                """
                INSERT INTO rejected_writes (
                    event_seq, at, source, reason_code, reason, batch_no, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["seq"],
                    event["at"],
                    event["source"],
                    normalized["reason_code"],
                    normalized["reason"],
                    batch_no,
                    json.dumps(event, ensure_ascii=False, sort_keys=True),
                ),
            )
            _record_attribution(
                conn,
                event,
                batch_no,
                result="REJECTED",
                target_table=None,
                target_keys=None,
                conversion="NONE",
                semantics="整条写入未落地，原事件保存在 rejected_writes。",
                reason=normalized["reason"],
            )
            continue

        order = normalized["order"]
        item = normalized["items"][0]
        for sidelined in normalized["sideline"]:
            conn.execute(
                """
                INSERT INTO sidelined_writes (
                    event_seq, source_column, raw_value, reason_code, reason,
                    action, batch_no
                ) VALUES (?, ?, ?, ?, ?, 'SIDELINED', ?)
                """,
                (
                    event["seq"],
                    sidelined["source_column"],
                    str(sidelined["raw_value"]),
                    sidelined["reason_code"],
                    sidelined["reason"],
                    batch_no,
                ),
            )
        conn.execute(
            """
            INSERT INTO pos_orders (
                order_id, order_time, dining_type, table_code, dish_id, dish_name,
                qty, unit_price_cents, line_total_cents, order_total_cents, order_note
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order["order_id"],
                order.get("created_at"),
                order.get("channel"),
                order.get("table_no"),
                item["dish_code"],
                item["dish_name"],
                item["quantity"],
                item["unit_price_cents"],
                item["line_amount_cents"],
                order["total_amount_cents"],
                order.get("note"),
            ),
        )
        conversion = (
            "YUAN_TO_CENTS_SCALE_100_ROUND_HALF_UP"
            if any(
                key in (event.get("payload") or {})
                for key in ("unit_price_yuan", "amount_yuan", "payable_amount_yuan")
            )
            else "IDENTITY_CENTS"
        )
        if view_mode_at_start == "legacy":
            result = "STAGED_VIA_LEGACY_COMPAT_VIEW"
            reason = (
                "旧 POS 经兼容视图写入 legacy_orders 暂存，后续批次按源行范围迁移；"
                "本事务同时切换视图，交提交后的新写入进入目标。"
            )
        else:
            result = "ROUTED_VIA_TARGET_COMPAT_VIEW"
            reason = "旧 POS 经 v1 兼容视图由 INSTEAD OF 触发器直接拆分写入目标订单头与明细。"
        semantics = "订单级字段归 orders；菜品字段归 order_items；厨房批次默认 KITCHEN-PENDING。"
        if normalized["sideline"]:
            result += "_WITH_SIDELINE"
            sidelined_names = "、".join(
                entry["source_column"] for entry in normalized["sideline"]
            )
            semantics += f" 无落点列（{sidelined_names}）已显式旁置。"
        _record_attribution(
            conn,
            event,
            batch_no,
            result=result,
            target_table="orders + order_items",
            target_keys={"order_id": order["order_id"], "item_id": item["item_id"]},
            conversion=conversion,
            semantics=semantics,
            reason=reason,
        )
    return {
        "event_seqs": applied,
        "kds_old_values": kds_old_values,
    }


def _record_batch_failure(
    conn: sqlite3.Connection,
    batch: dict[str, Any],
    before: dict[str, Any],
    event_seqs: list[int],
    status: str,
    note: str,
) -> None:
    attempt_no = conn.execute(
        "SELECT COUNT(*) + 1 FROM batch_attempts WHERE batch_no = ?",
        (batch["batch_no"],),
    ).fetchone()[0]
    check = json.dumps(checkpoint(before), ensure_ascii=False, sort_keys=True)
    conn.execute(
        """
        INSERT INTO batch_attempts (
            batch_no, attempt_no, status, started_at, finished_at,
            event_seq_from, event_seq_to, event_seqs_json, rows_migrated,
            orders_inserted, items_inserted, quarantine_inserted,
            checkpoint_before, checkpoint_after, view_before, view_after,
            undo_json, note
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, ?, ?, ?, NULL, ?)
        """,
        (
            batch["batch_no"],
            attempt_no,
            status,
            batch["switch_at"],
            SIMULATED_RUN_AT,
            min(event_seqs) if event_seqs else before["next_event_seq"],
            max(event_seqs) if event_seqs else before["next_event_seq"] - 1,
            json.dumps(event_seqs),
            check,
            check,
            before["view_mode"],
            before["view_mode"],
            note,
        ),
    )
    conn.execute(
        """
        INSERT INTO control_log (at, kind, batch_no, detail)
        VALUES (?, ?, ?, ?)
        """,
        (SIMULATED_RUN_AT, status, batch["batch_no"], note),
    )


def run_batch(
    conn: sqlite3.Connection,
    batch: dict[str, Any],
    events: list[dict[str, Any]],
    *,
    inject_failure: bool = False,
    inject_interrupt: bool = False,
    is_last_batch: bool = False,
) -> dict[str, Any]:
    before = get_state(conn)
    pending = [event for event in events if event["seq"] >= before["next_event_seq"]]
    if not is_last_batch:
        pending = [event for event in pending if event["at"] <= batch["switch_at"]]
    else:
        pending = pending

    event_seqs: list[int] = []
    stats: dict[str, int] = {}
    conn.execute("BEGIN IMMEDIATE")
    try:
        stats = _migrate_source_range(conn, batch)
        if inject_failure:
            raise RuntimeError("INJECTED_BATCH_FAILURE_AFTER_DATA_BEFORE_VIEW_SWITCH")
        install_view(conn, "target")
        # The view switch precedes event consumption. Events represent writes that
        # reached the transaction boundary during the batch and are therefore
        # drained through the new target view before COMMIT.
        event_result = _apply_events(
            conn, pending, batch["batch_no"], "target"
        )
        event_seqs = event_result["event_seqs"]
        if inject_interrupt:
            raise KeyboardInterrupt("INJECTED_INTERRUPTION_AFTER_EVENTS_BEFORE_COMMIT")
        new_hash = compute_state_hash(conn)
        next_event_seq = (
            max(event_seqs) + 1 if event_seqs else before["next_event_seq"]
        )
        after = {
            "committed_batch": batch["batch_no"],
            "view_mode": "target",
            "view_generation": batch["batch_no"],
            "next_event_seq": next_event_seq,
            "state_hash": new_hash,
        }
        conn.execute(
            """
            UPDATE migration_state
            SET committed_batch = ?, view_mode = 'target', view_generation = ?,
                next_event_seq = ?, state_hash = ?, updated_at = ?
            WHERE id = 1
            """,
            (
                batch["batch_no"],
                batch["batch_no"],
                next_event_seq,
                new_hash,
                SIMULATED_RUN_AT,
            ),
        )
        attempt_no = conn.execute(
            "SELECT COUNT(*) + 1 FROM batch_attempts WHERE batch_no = ?",
            (batch["batch_no"],),
        ).fetchone()[0]
        undo = {
            "migration_batch": batch["batch_no"],
            "event_seqs": event_seqs,
            "kds_old_values": event_result["kds_old_values"],
            "checkpoint_before": checkpoint(before),
        }
        conn.execute(
            """
            INSERT INTO batch_attempts (
                batch_no, attempt_no, status, started_at, finished_at,
                event_seq_from, event_seq_to, event_seqs_json, rows_migrated,
                orders_inserted, items_inserted, quarantine_inserted,
                checkpoint_before, checkpoint_after, view_before, view_after,
                undo_json, note
            ) VALUES (?, ?, 'COMMITTED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch["batch_no"],
                attempt_no,
                batch["switch_at"],
                SIMULATED_RUN_AT,
                min(event_seqs) if event_seqs else before["next_event_seq"],
                max(event_seqs) if event_seqs else before["next_event_seq"] - 1,
                json.dumps(event_seqs),
                stats["rows_migrated"],
                stats["orders_inserted"],
                stats["items_inserted"],
                stats["quarantine_inserted"],
                json.dumps(checkpoint(before), ensure_ascii=False, sort_keys=True),
                json.dumps(after, ensure_ascii=False, sort_keys=True),
                before["view_mode"],
                "target",
                json.dumps(undo, ensure_ascii=False, sort_keys=True),
                "data + events + view + checkpoint committed atomically",
            ),
        )
        conn.commit()
        return {
            "status": "COMMITTED",
            "batch_no": batch["batch_no"],
            "event_seqs": event_seqs,
            "stats": stats,
            "state": after,
        }
    except (Exception, KeyboardInterrupt) as exc:
        conn.rollback()
        interrupted = isinstance(exc, KeyboardInterrupt)
        status = "INTERRUPTED" if interrupted else "FAILED"
        detail = (
            "注入事务中断：迁移、事件与视图 DDL 已由 SQLite 回滚，位点保持批次前状态。"
            if interrupted
            else f"注入批次失败：{exc}；批数据在视图切换前回滚，事件保持未消费。"
        )
        _record_batch_failure(conn, batch, before, event_seqs, status, detail)
        return {
            "status": status,
            "batch_no": batch["batch_no"],
            "event_seqs": event_seqs,
            "stats": stats,
            "state": before,
            "detail": detail,
        }


def record_after_commit_interrupt(
    conn: sqlite3.Connection,
    batch: dict[str, Any],
) -> None:
    conn.execute(
        """
        INSERT INTO control_log (at, kind, batch_no, detail)
        VALUES (?, 'INTERRUPTED_AFTER_COMMIT', ?, ?)
        """,
        (
            SIMULATED_RUN_AT,
            batch["batch_no"],
            "批次已原子提交后模拟进程中断；位点与目标视图一致，续算从下一批开始。",
        ),
    )


def run_migration(
    conn: sqlite3.Connection,
    batches: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    fail_batch: int | None = None,
    interrupt_batch: int | None = None,
    interrupt_after_commit_batch: int | None = None,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    state = get_state(conn)
    for batch in batches:
        if batch["batch_no"] <= state["committed_batch"]:
            continue
        result = run_batch(
            conn,
            batch,
            events,
            inject_failure=(batch["batch_no"] == fail_batch),
            inject_interrupt=(batch["batch_no"] == interrupt_batch),
            is_last_batch=(batch["batch_no"] == batches[-1]["batch_no"]),
        )
        results.append(result)
        if result["status"] != "COMMITTED":
            return {"status": result["status"], "results": results, "state": get_state(conn)}
        if batch["batch_no"] == interrupt_after_commit_batch:
            record_after_commit_interrupt(conn, batch)
            return {
                "status": "INTERRUPTED_AFTER_COMMIT",
                "results": results,
                "state": get_state(conn),
            }
    return {"status": "COMPLETE", "results": results, "state": get_state(conn)}


def rollback_to(
    conn: sqlite3.Connection,
    target_batch: int,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    while True:
        state = get_state(conn)
        if state["committed_batch"] <= target_batch:
            break
        batch_no = state["committed_batch"]
        attempt = conn.execute(
            """
            SELECT * FROM batch_attempts
            WHERE batch_no = ? AND status = 'COMMITTED'
            ORDER BY attempt_id DESC LIMIT 1
            """,
            (batch_no,),
        ).fetchone()
        if attempt is None:
            raise RuntimeError(f"批次 {batch_no} 缺少已提交审计记录，无法回滚")
        undo = json.loads(attempt["undo_json"])
        before = undo["checkpoint_before"]
        event_seqs = list(undo["event_seqs"])
        placeholders = ",".join("?" for _ in event_seqs)
        conn.execute("BEGIN IMMEDIATE")
        try:
            removed_items = conn.execute(
                "DELETE FROM order_items WHERE provenance_batch = ?",
                (batch_no,),
            ).rowcount
            if event_seqs:
                removed_items += conn.execute(
                    f"""
                    DELETE FROM order_items
                    WHERE write_origin = 'EVENT_VIEW'
                      AND origin_event_seq IN ({placeholders})
                    """,
                    event_seqs,
                ).rowcount
            removed_orders = conn.execute(
                """
                DELETE FROM orders
                WHERE provenance_batch = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM order_items i WHERE i.order_id = orders.order_id
                  )
                """,
                (batch_no,),
            ).rowcount
            if event_seqs:
                removed_orders += conn.execute(
                    f"""
                    DELETE FROM orders
                    WHERE write_origin = 'EVENT_VIEW'
                      AND origin_event_seq IN ({placeholders})
                      AND NOT EXISTS (
                          SELECT 1 FROM order_items i WHERE i.order_id = orders.order_id
                      )
                    """,
                    event_seqs,
                ).rowcount
            for old in reversed(undo["kds_old_values"]):
                conn.execute(
                    """
                    UPDATE order_items
                    SET kitchen_batch = ?, origin_event_seq = ?
                    WHERE item_id = ?
                    """,
                    (
                        old["previous_kitchen_batch"],
                        old["previous_origin_event_seq"],
                        old["item_id"],
                    ),
                )
            removed_quarantine = conn.execute(
                "DELETE FROM quarantine_items WHERE batch_no = ?",
                (batch_no,),
            ).rowcount
            restored_legacy = conn.execute(
                "UPDATE legacy_orders SET migrated_batch = NULL WHERE migrated_batch = ?",
                (batch_no,),
            ).rowcount
            if event_seqs:
                conn.execute(
                    f"DELETE FROM legacy_orders WHERE _event_seq IN ({placeholders})",
                    event_seqs,
                )
                conn.execute(
                    f"DELETE FROM write_attribution WHERE event_seq IN ({placeholders})",
                    event_seqs,
                )
                conn.execute(
                    f"DELETE FROM rejected_writes WHERE event_seq IN ({placeholders})",
                    event_seqs,
                )
                conn.execute(
                    f"DELETE FROM sidelined_writes WHERE event_seq IN ({placeholders})",
                    event_seqs,
                )
            conn.execute(
                """
                UPDATE migration_state
                SET committed_batch = ?, view_mode = ?, view_generation = ?,
                    next_event_seq = ?, state_hash = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    before["committed_batch"],
                    before["view_mode"],
                    before["view_generation"],
                    before["next_event_seq"],
                    before["state_hash"],
                    SIMULATED_RUN_AT,
                ),
            )
            install_view(conn, before["view_mode"])
            actual_hash = compute_state_hash(conn)
            if actual_hash != before["state_hash"]:
                raise RuntimeError(
                    f"批次 {batch_no} 回滚后状态哈希不一致: "
                    f"{actual_hash} != {before['state_hash']}"
                )
            conn.execute(
                "UPDATE batch_attempts SET status = 'ROLLED_BACK' WHERE attempt_id = ?",
                (attempt["attempt_id"],),
            )
            conn.execute(
                """
                INSERT INTO rollback_log (
                    batch_no, attempt_id, rolled_back_at, removed_items,
                    removed_orders, removed_quarantine, restored_legacy_rows,
                    event_seqs_json, view_restored, checkpoint_restored,
                    state_hash_after, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_no,
                    attempt["attempt_id"],
                    SIMULATED_RUN_AT,
                    removed_items,
                    removed_orders,
                    removed_quarantine,
                    restored_legacy,
                    json.dumps(event_seqs),
                    before["view_mode"],
                    json.dumps(before, ensure_ascii=False, sort_keys=True),
                    actual_hash,
                    "逆序回滚：批次数据、事件副作用、兼容视图和位点原子恢复。",
                ),
            )
            conn.commit()
            records.append(
                {
                    "batch_no": batch_no,
                    "attempt_id": attempt["attempt_id"],
                    "removed_items": removed_items,
                    "removed_orders": removed_orders,
                    "removed_quarantine": removed_quarantine,
                    "restored_legacy_rows": restored_legacy,
                    "event_seqs": event_seqs,
                    "view_restored": before["view_mode"],
                    "checkpoint_restored": before,
                    "state_hash_after": actual_hash,
                }
            )
        except Exception:
            conn.rollback()
            raise
    return records


def state_consistency(conn: sqlite3.Connection, total_batches: int) -> dict[str, Any]:
    state = get_state(conn)
    view_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'pos_orders'"
    ).fetchone()
    view_sql = view_sql_row["sql"] if view_sql_row else ""
    expected_fragment = "legacy_orders" if state["committed_batch"] == 0 else "order_items"
    view_ok = expected_fragment in view_sql
    generation_ok = state["view_generation"] == state["committed_batch"]
    actual_hash = compute_state_hash(conn)
    hash_ok = actual_hash == state["state_hash"]
    future_target = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE provenance_batch > ?",
        (state["committed_batch"],),
    ).fetchone()[0]
    future_items = conn.execute(
        "SELECT COUNT(*) FROM order_items WHERE provenance_batch > ?",
        (state["committed_batch"],),
    ).fetchone()[0]
    future_legacy = conn.execute(
        "SELECT COUNT(*) FROM legacy_orders WHERE migrated_batch > ?",
        (state["committed_batch"],),
    ).fetchone()[0]
    orphan_items = conn.execute(
        """
        SELECT COUNT(*) FROM order_items i
        LEFT JOIN orders o ON o.order_id = i.order_id
        WHERE o.order_id IS NULL
        """
    ).fetchone()[0]
    completed = state["committed_batch"] == total_batches
    unmigrated_legacy = conn.execute(
        "SELECT COUNT(*) FROM legacy_orders WHERE migrated_batch IS NULL"
    ).fetchone()[0]
    return {
        "state": state,
        "expected_view_fragment": expected_fragment,
        "view_matches_checkpoint": view_ok,
        "view_generation_matches_committed_batch": generation_ok,
        "state_hash_matches_data": hash_ok,
        "target_rows_from_future_batch": future_target + future_items,
        "legacy_rows_from_future_batch": future_legacy,
        "orphan_items_in_target": orphan_items,
        "unmigrated_legacy_rows": unmigrated_legacy,
        "all_batches_complete": completed,
        "ok": bool(
            view_ok
            and generation_ok
            and hash_ok
            and future_target == 0
            and future_items == 0
            and future_legacy == 0
            and orphan_items == 0
            and (not completed or unmigrated_legacy == 0)
        ),
    }


def insert_seed_rows(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> None:
    columns = [
        "row_id",
        "source_version",
        "source_table",
        *LEGACY_COLUMNS,
    ]
    # LEGACY_COLUMNS duplicates source_version/source_table only once in the JSON rows.
    insert_columns: list[str] = []
    for column in columns:
        if column not in insert_columns:
            insert_columns.append(column)
    placeholders = ",".join("?" for _ in insert_columns)
    sql = (
        f"INSERT INTO legacy_orders ({','.join(insert_columns)}) "
        f"VALUES ({placeholders})"
    )
    values = [tuple(row.get(column) for column in insert_columns) for row in rows]
    conn.executemany(sql, values)

