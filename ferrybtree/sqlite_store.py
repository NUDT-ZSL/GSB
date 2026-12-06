"""本地票务库（sqlite3）：验票事件落库，B+Tree 叶项保存流水号用于回表。"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .model import TicketEvent


SCHEMA = """
CREATE TABLE IF NOT EXISTS ticket_event (
    rowid INTEGER PRIMARY KEY AUTOINCREMENT,
    serial TEXT NOT NULL UNIQUE,
    voyage_id TEXT NOT NULL,
    dock_id TEXT NOT NULL,
    logic_time INTEGER NOT NULL,
    ticket_type TEXT NOT NULL,
    status TEXT NOT NULL,
    source_line INTEGER,
    ingested_op INTEGER,
    withdrawn_op INTEGER
);
CREATE INDEX IF NOT EXISTS idx_ticket_voyage_time
    ON ticket_event(voyage_id, logic_time);
"""


class TicketLibrary:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def insert_event(self, event: TicketEvent, op_seq: int) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO ticket_event
                (serial, voyage_id, dock_id, logic_time, ticket_type,
                 status, source_line, ingested_op)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.serial,
                event.voyage_id,
                event.dock_id,
                event.logic_time,
                event.ticket_type,
                event.status,
                event.line_no or None,
                op_seq,
            ),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    def insert_record_dict(self, record: dict[str, Any], op_seq: int) -> int:
        event = TicketEvent(
            serial=str(record["serial"]),
            voyage_id=str(record["voyage_id"]),
            dock_id=str(record.get("dock_id", "UNKNOWN_DOCK")),
            logic_time=int(record["logic_time"]),
            ticket_type=str(record.get("ticket_type", "UNKNOWN_TYPE")),
            status=str(record.get("status", "UNKNOWN_STATUS")),
            line_no=int(record.get("line_no", 0) or 0),
        )
        return self.insert_event(event, op_seq)

    def mark_withdrawn(self, serial: str, op_seq: int) -> bool:
        cursor = self.conn.execute(
            "UPDATE ticket_event SET status = 'WITHDRAWN', withdrawn_op = ? "
            "WHERE serial = ?",
            (op_seq, serial),
        )
        self.conn.commit()
        return cursor.rowcount > 0

    def fetch_by_serial(self, serial: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT rowid, serial, voyage_id, dock_id, logic_time, "
            "ticket_type, status, source_line, ingested_op, withdrawn_op "
            "FROM ticket_event WHERE serial = ?",
            (serial,),
        ).fetchone()
        return dict(row) if row is not None else None

    def table_lookup_path(self, serial: str, tree_path: list[str], leaf_page: str) -> dict[str, Any]:
        record = self.fetch_by_serial(serial)
        return {
            "storage": "sqlite3",
            "database": self.db_path.name,
            "table": "ticket_event",
            "index_key_reference": f"leaf_page={leaf_page} -> serial={serial}",
            "tree_path_root_to_leaf": tree_path,
            "lookup_sql": "SELECT rowid, * FROM ticket_event WHERE serial = ?;",
            "bind_parameters": [serial],
            "table_rowid": record["rowid"] if record else None,
            "resolved_record": record,
        }

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM ticket_event").fetchone()[0])

    def close(self) -> None:
        self.conn.close()
