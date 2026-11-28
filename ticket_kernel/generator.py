"""Deterministic sample generation for the ticket kernel."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any


def _column(name: str, column_type: str, *, pk: bool = False, required: bool = False) -> dict[str, Any]:
    return {
        "name": name,
        "type": column_type,
        "primary_key": pk,
        "not_null": pk or required,
    }


def build_tables_document() -> dict[str, Any]:
    return {
        "version": 1,
        "tables": [
            {
                "name": "venue",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("name", "TEXT", required=True),
                    _column("parent_id", "TEXT"),
                    _column("capacity", "INTEGER"),
                ],
            },
            {
                "name": "session",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("venue_id", "TEXT", required=True),
                    _column("name", "TEXT", required=True),
                    _column("starts_at", "TEXT", required=True),
                ],
            },
            {
                "name": "seat",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("session_id", "TEXT", required=True),
                    _column("seat_no", "TEXT", required=True),
                    _column("status", "TEXT", required=True),
                    _column("released_at", "TEXT"),
                ],
            },
            {
                "name": "order",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("session_id", "TEXT", required=True),
                    _column("buyer_name", "TEXT", required=True),
                    _column("status", "TEXT", required=True),
                    _column("total_cents", "INTEGER", required=True),
                    _column("created_at", "TEXT", required=True),
                    _column("paid_at", "TEXT"),
                    _column("closed_at", "TEXT"),
                ],
            },
            {
                "name": "ticket",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("order_id", "TEXT", required=True),
                    _column("session_id", "TEXT", required=True),
                    _column("seat_id", "TEXT"),
                    _column("status", "TEXT", required=True),
                    _column("price_cents", "INTEGER", required=True),
                    _column("updated_at", "TEXT", required=True),
                ],
            },
            {
                "name": "checkin",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("ticket_id", "TEXT", required=True),
                    _column("session_id", "TEXT", required=True),
                    _column("gate", "TEXT", required=True),
                    _column("result", "TEXT", required=True),
                    _column("checked_at", "TEXT", required=True),
                ],
            },
            {
                "name": "refund_application",
                "columns": [
                    _column("id", "TEXT", pk=True),
                    _column("order_id", "TEXT", required=True),
                    _column("ticket_id", "TEXT"),
                    _column("status", "TEXT", required=True),
                    _column("reason", "TEXT", required=True),
                    _column("requested_at", "TEXT", required=True),
                    _column("closed_at", "TEXT"),
                ],
            },
        ],
    }


def build_foreign_keys_document() -> dict[str, Any]:
    return {
        "version": 1,
        "foreign_keys": [
            {
                "id": "fk_venue_parent",
                "from_table": "venue",
                "from_columns": ["parent_id"],
                "to_table": "venue",
                "to_columns": ["id"],
                "on_delete": "SET NULL",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_session_venue",
                "from_table": "session",
                "from_columns": ["venue_id"],
                "to_table": "venue",
                "to_columns": ["id"],
                "on_delete": "RESTRICT",
                "on_update": "RESTRICT",
                "deferrable": False,
                "initially_deferred": False,
                "timing": "IMMEDIATE",
            },
            {
                "id": "fk_seat_session",
                "from_table": "seat",
                "from_columns": ["session_id"],
                "to_table": "session",
                "to_columns": ["id"],
                "on_delete": "CASCADE",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_order_session",
                "from_table": "order",
                "from_columns": ["session_id"],
                "to_table": "session",
                "to_columns": ["id"],
                "on_delete": "RESTRICT",
                "on_update": "RESTRICT",
                "deferrable": False,
                "initially_deferred": False,
                "timing": "IMMEDIATE",
            },
            {
                "id": "fk_ticket_order",
                "from_table": "ticket",
                "from_columns": ["order_id"],
                "to_table": "order",
                "to_columns": ["id"],
                "on_delete": "CASCADE",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_ticket_session",
                "from_table": "ticket",
                "from_columns": ["session_id"],
                "to_table": "session",
                "to_columns": ["id"],
                "on_delete": "NO ACTION",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_ticket_seat",
                "from_table": "ticket",
                "from_columns": ["seat_id"],
                "to_table": "seat",
                "to_columns": ["id"],
                "on_delete": "SET NULL",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_refund_order",
                "from_table": "refund_application",
                "from_columns": ["order_id"],
                "to_table": "order",
                "to_columns": ["id"],
                "on_delete": "CASCADE",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_refund_ticket",
                "from_table": "refund_application",
                "from_columns": ["ticket_id"],
                "to_table": "ticket",
                "to_columns": ["id"],
                "on_delete": "SET NULL",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_checkin_ticket",
                "from_table": "checkin",
                "from_columns": ["ticket_id"],
                "to_table": "ticket",
                "to_columns": ["id"],
                "on_delete": "NO ACTION",
                "on_update": "CASCADE",
                "deferrable": True,
                "initially_deferred": True,
                "timing": "DEFERRED",
            },
            {
                "id": "fk_checkin_session",
                "from_table": "checkin",
                "from_columns": ["session_id"],
                "to_table": "session",
                "to_columns": ["id"],
                "on_delete": "NO ACTION",
                "on_update": "CASCADE",
                "deferrable": False,
                "initially_deferred": False,
                "timing": "IMMEDIATE",
            },
        ],
    }


def build_schema_document() -> dict[str, Any]:
    tables = build_tables_document()
    foreign_keys = build_foreign_keys_document()
    return {
        "version": 1,
        "tables": tables["tables"],
        "foreign_keys": foreign_keys["foreign_keys"],
    }


def build_cascades_document() -> dict[str, Any]:
    return {
        "version": 1,
        "rules": [
            {
                "id": "order.close",
                "event": "order_close",
                "root_table": "order",
                "description": (
                    "Close open refunds first, void every ticket of the order, then "
                    "release the linked seats. This follows the declared child-before-parent "
                    "dependency order and never releases a seat before its ticket is VOID."
                ),
                "steps": [
                    {
                        "id": "close_refunds",
                        "target": "refund_application",
                        "operation": "update",
                        "match": {
                            "order_id": "$order.id",
                            "status": "OPEN",
                        },
                        "set": {
                            "status": "CLOSED",
                            "closed_at": "$event.occurred_at",
                        },
                    },
                    {
                        "id": "void_tickets",
                        "target": "ticket",
                        "operation": "update",
                        "match": {
                            "order_id": "$order.id",
                        },
                        "set": {
                            "status": "VOID",
                            "updated_at": "$event.occurred_at",
                        },
                        "depends_on": ["close_refunds"],
                    },
                    {
                        "id": "release_seats",
                        "target": "seat",
                        "operation": "update",
                        "via": {
                            "table": "ticket",
                            "match": {
                                "order_id": "$order.id",
                                "status": "VOID",
                            },
                            "target_match": {
                                "id": "$via.seat_id",
                            },
                        },
                        "match": {},
                        "set": {
                            "status": "RELEASED",
                            "released_at": "$event.occurred_at",
                        },
                        "depends_on": ["void_tickets"],
                    },
                ],
            }
        ],
    }


def _insert_event(event_id: str, table: str, row: dict[str, Any], snapshot: bool = False) -> dict[str, Any]:
    return {
        "id": event_id,
        "type": "insert",
        "snapshot": snapshot,
        "data": {"table": table, "row": row},
    }


def build_events_document(seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    buyers = ["林舟", "陈望", "周宁", "许川", "顾言", "沈青"]
    gates = ["G1", "G2", "G3"]
    buyer1, buyer2, buyer3 = rng.sample(buyers, 3)
    gate1, gate2, gate3 = rng.sample(gates, 3)
    # The event values are drawn from the seeded RNG, but their structure and
    # ordering stay fixed so every run has the same transaction trace.
    del rng
    events: list[dict[str, Any]] = []

    def add(event: dict[str, Any]) -> None:
        events.append(event)

    add(_insert_event("E001", "venue", {"id": "V1", "name": "滨江馆", "parent_id": None, "capacity": 4}))
    add(_insert_event("E002", "venue", {"id": "V2", "name": "云岭馆", "parent_id": "V1", "capacity": 4}))
    add(
        _insert_event(
            "E003",
            "session",
            {
                "id": "S1",
                "venue_id": "V1",
                "name": "2026-12-12 夜场",
                "starts_at": "2026-12-12T19:30:00+08:00",
            },
        )
    )
    add(
        _insert_event(
            "E004",
            "session",
            {
                "id": "S2",
                "venue_id": "V2",
                "name": "2026-12-13 午场",
                "starts_at": "2026-12-13T14:00:00+08:00",
            },
        )
    )
    for offset, seat_no in enumerate(["A1", "A2", "A3"], start=5):
        add(
            _insert_event(
                f"E{offset:03d}",
                "seat",
                {
                    "id": f"SEAT-S1-{seat_no}",
                    "session_id": "S1",
                    "seat_no": seat_no,
                    "status": "AVAILABLE",
                    "released_at": None,
                },
            )
        )
    for offset, seat_no in enumerate(["B1", "B2", "B3"], start=8):
        add(
            _insert_event(
                f"E{offset:03d}",
                "seat",
                {
                    "id": f"SEAT-S2-{seat_no}",
                    "session_id": "S2",
                    "seat_no": seat_no,
                    "status": "AVAILABLE",
                    "released_at": None,
                },
            )
        )

    add(
        {
            "id": "E011",
            "type": "order_create",
            "snapshot": True,
            "data": {
                "occurred_at": "2026-11-29T10:00:00+08:00",
                "order": {
                    "id": "O1",
                    "session_id": "S1",
                    "buyer_name": buyer1,
                    "status": "CREATED",
                    "created_at": "2026-11-29T10:00:00+08:00",
                },
                "tickets": [
                    {"id": "T1", "seat_id": "SEAT-S1-A1", "price_cents": 28000},
                    {"id": "T2", "seat_id": "SEAT-S1-A2", "price_cents": 28000},
                ],
            },
        }
    )
    add(
        {
            "id": "E012",
            "type": "order_pay",
            "snapshot": True,
            "data": {"order_id": "O1", "occurred_at": "2026-11-29T10:02:00+08:00"},
        }
    )
    add(
        {
            "id": "E013",
            "type": "refund_request",
            "snapshot": True,
            "data": {
                "id": "R1",
                "order_id": "O1",
                "ticket_id": "T1",
                "reason": "行程变更",
                "requested_at": "2026-11-29T10:05:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E014",
            "type": "entry_record",
            "snapshot": True,
            "data": {
                "id": "C1",
                "ticket_id": "T2",
                "session_id": "S1",
                "gate": gate1,
                "result": "ADMITTED",
                "checked_at": "2026-11-29T10:10:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E015",
            "type": "checkin",
            "snapshot": True,
            "data": {
                "ticket_id": "T2",
                "checkin_id": "C1",
                "gate": gate1,
                "occurred_at": "2026-11-29T10:11:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E016",
            "type": "order_close",
            "snapshot": True,
            "data": {"order_id": "O1", "occurred_at": "2026-11-29T10:20:00+08:00"},
        }
    )
    add(
        {
            "id": "E017",
            "type": "checkin",
            "snapshot": True,
            "data": {
                "ticket_id": "T2",
                "checkin_id": "C1",
                "gate": gate2,
                "occurred_at": "2026-11-29T10:21:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E018",
            "type": "order_create",
            "snapshot": True,
            "data": {
                "occurred_at": "2026-11-29T11:00:00+08:00",
                "order": {
                    "id": "O2",
                    "session_id": "S1",
                    "buyer_name": buyer2,
                    "status": "CREATED",
                    "created_at": "2026-11-29T11:00:00+08:00",
                },
                "tickets": [
                    {"id": "T3", "seat_id": "SEAT-S1-A3", "price_cents": 32000},
                ],
            },
        }
    )
    add(
        {
            "id": "E019",
            "type": "order_pay",
            "snapshot": True,
            "data": {"order_id": "O2", "occurred_at": "2026-11-29T11:01:00+08:00"},
        }
    )
    add(
        {
            "id": "E020",
            "type": "update",
            "snapshot": True,
            "data": {
                "table": "ticket",
                "pk": {"id": "T3"},
                "values": {"session_id": "S-MISSING"},
            },
        }
    )
    add(
        {
            "id": "E021",
            "type": "delete",
            "snapshot": True,
            "data": {"table": "venue", "pk": {"id": "V1"}},
        }
    )
    add(
        {
            "id": "E022",
            "type": "order_create",
            "snapshot": True,
            "data": {
                "occurred_at": "2026-11-29T12:00:00+08:00",
                "order": {
                    "id": "O3",
                    "session_id": "S2",
                    "buyer_name": buyer3,
                    "status": "CREATED",
                    "created_at": "2026-11-29T12:00:00+08:00",
                },
                "tickets": [
                    {"id": "T4", "seat_id": "SEAT-S2-B1", "price_cents": 24000},
                ],
            },
        }
    )
    add(
        {
            "id": "E023",
            "type": "order_pay",
            "snapshot": True,
            "data": {"order_id": "O3", "occurred_at": "2026-11-29T12:01:00+08:00"},
        }
    )
    add(
        {
            "id": "E024",
            "type": "entry_record",
            "snapshot": True,
            "data": {
                "id": "C2",
                "ticket_id": "T4",
                "session_id": "S2",
                "gate": gate3,
                "result": "ADMITTED",
                "checked_at": "2026-11-29T12:05:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E025",
            "type": "delete",
            "snapshot": True,
            "data": {"table": "ticket", "pk": {"id": "T4"}},
        }
    )
    add(
        _insert_event(
            "E026",
            "session",
            {
                "id": "S-TMP",
                "venue_id": "V2",
                "name": "级联测试场次",
                "starts_at": "2026-12-14T10:00:00+08:00",
            },
            snapshot=False,
        )
    )
    add(
        _insert_event(
            "E027",
            "seat",
            {
                "id": "SEAT-TMP-1",
                "session_id": "S-TMP",
                "seat_no": "T1",
                "status": "AVAILABLE",
                "released_at": None,
            },
            snapshot=False,
        )
    )
    add(
        {
            "id": "E028",
            "type": "delete",
            "snapshot": True,
            "data": {"table": "session", "pk": {"id": "S-TMP"}},
        }
    )
    add(
        {
            "id": "E029",
            "type": "checkin",
            "snapshot": True,
            "data": {
                "ticket_id": "T3",
                "gate": gate2,
                "occurred_at": "2026-11-29T12:30:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E030",
            "type": "order_close",
            "snapshot": True,
            "data": {"order_id": "O3", "occurred_at": "2026-11-29T12:40:00+08:00"},
        }
    )
    add(
        {
            "id": "E031",
            "type": "checkin",
            "snapshot": True,
            "data": {
                "ticket_id": "T4",
                "checkin_id": "C2",
                "gate": gate3,
                "occurred_at": "2026-11-29T12:41:00+08:00",
            },
        }
    )
    add(
        {
            "id": "E032",
            "type": "order_create",
            "snapshot": True,
            "purpose": "exercise ON DELETE SET NULL and ON DELETE CASCADE without touching main history",
            "data": {
                "occurred_at": "2026-11-29T13:00:00+08:00",
                "order": {
                    "id": "O4",
                    "session_id": "S2",
                    "buyer_name": buyer2,
                    "status": "CREATED",
                    "created_at": "2026-11-29T13:00:00+08:00",
                },
                "tickets": [
                    {"id": "T5", "seat_id": "SEAT-S2-B2", "price_cents": 26000},
                ],
            },
        }
    )
    add(
        {
            "id": "E033",
            "type": "order_pay",
            "snapshot": True,
            "data": {"order_id": "O4", "occurred_at": "2026-11-29T13:01:00+08:00"},
        }
    )
    add(
        {
            "id": "E034",
            "type": "delete",
            "snapshot": True,
            "purpose": "ON DELETE SET NULL: ticket.seat_id becomes NULL",
            "data": {"table": "seat", "pk": {"id": "SEAT-S2-B2"}},
        }
    )
    add(
        {
            "id": "E035",
            "type": "order_close",
            "snapshot": True,
            "data": {"order_id": "O4", "occurred_at": "2026-11-29T13:05:00+08:00"},
        }
    )
    add(
        {
            "id": "E036",
            "type": "delete",
            "snapshot": True,
            "purpose": "ON DELETE CASCADE: deleting the disposable order removes its ticket",
            "data": {"table": "order", "pk": {"id": "O4"}},
        }
    )
    return {
        "version": 1,
        "seed": seed,
        "events": events,
    }


def write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(document, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def generate_sample(out_dir: str | Path, seed: int = 20261129) -> dict[str, Path]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    paths = {
        "schema": target / "schema.json",
        "tables": target / "tables.json",
        "foreign_keys": target / "foreign_keys.json",
        "cascades": target / "cascades.json",
        "events": target / "events.json",
        "manifest": target / "manifest.json",
    }
    write_json(paths["schema"], build_schema_document())
    write_json(paths["tables"], build_tables_document())
    write_json(paths["foreign_keys"], build_foreign_keys_document())
    write_json(paths["cascades"], build_cascades_document())
    write_json(paths["events"], build_events_document(seed))
    write_json(
        paths["manifest"],
        {
            "seed": seed,
            "files": {
                key: value.name
                for key, value in paths.items()
                if key != "manifest"
            },
            "run": (
                "python3 -m ticket_kernel.cli run "
                "--schema samples/schema.json "
                "--events samples/events.json "
                "--cascades samples/cascades.json "
                "--output out/ticket_run.json"
            ),
        },
    )
    return paths
