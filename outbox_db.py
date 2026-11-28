from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from generator import canonical_event_payload
from models import DispatchInstruction, StationReceipt


SCHEMA_PATH = Path(__file__).with_name("schema.sql")


class InjectedTransactionRollback(RuntimeError):
    """Raised after both writes but before COMMIT to prove rollback atomicity."""


@dataclass(frozen=True)
class IngestReport:
    requested_count: int
    committed: tuple[dict[str, Any], ...]
    rolled_back: tuple[dict[str, Any], ...]
    rollback_event_seq: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_count": self.requested_count,
            "committed_count": len(self.committed),
            "rolled_back_count": len(self.rolled_back),
            "rollback_event_seq": self.rollback_event_seq,
            "committed_instruction_ids": [
                item["instruction_id"] for item in self.committed
            ],
            "rolled_back_instruction_ids": [
                item["instruction_id"] for item in self.rolled_back
            ],
        }


def connect_database(database: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        str(database),
        timeout=30.0,
        isolation_level=None,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise


def _remove_database_files(database: str | Path) -> None:
    database_path = Path(database)
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{database_path}{suffix}").unlink(missing_ok=True)


def initialize_database(database: str | Path, *, reset: bool = False) -> None:
    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        _remove_database_files(database_path)

    connection = connect_database(database_path)
    try:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        connection.executescript(schema)
    finally:
        connection.close()


def _instruction_record(instruction: DispatchInstruction) -> dict[str, Any]:
    return instruction.to_dict()


def store_instruction_atomic(
    connection: sqlite3.Connection,
    instruction: DispatchInstruction,
    *,
    inject_rollback: bool = False,
) -> None:
    """Write instruction and outbox row in one transaction."""
    with transaction(connection):
        connection.execute(
            """
            INSERT INTO instructions (
                instruction_id,
                event_seq,
                pipeline_section,
                station_code,
                action_type,
                target_flow_m3h,
                effective_at,
                operator
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                instruction.instruction_id,
                instruction.event_seq,
                instruction.pipeline_section,
                instruction.station_code,
                instruction.action_type,
                instruction.target_flow_m3h,
                instruction.effective_at,
                instruction.operator,
            ),
        )
        connection.execute(
            """
            INSERT INTO outbox_events (
                event_seq,
                instruction_id,
                payload,
                send_status
            ) VALUES (?, ?, ?, '未发送')
            """,
            (
                instruction.event_seq,
                instruction.instruction_id,
                canonical_event_payload(instruction),
            ),
        )
        if inject_rollback:
            raise InjectedTransactionRollback(
                f"注入回滚：{instruction.instruction_id}"
            )


def ingest_instructions(
    database: str | Path,
    instructions: Sequence[DispatchInstruction],
    *,
    rollback_event_seq: int | None = None,
) -> IngestReport:
    """Atomically persist each instruction; optionally roll one targeted row back."""
    if rollback_event_seq is not None and not any(
        instruction.event_seq == rollback_event_seq
        for instruction in instructions
    ):
        raise ValueError("rollback_event_seq 不在待写入指令流中")

    connection = connect_database(database)
    committed: list[dict[str, Any]] = []
    rolled_back: list[dict[str, Any]] = []
    try:
        for instruction in instructions:
            record = _instruction_record(instruction)
            try:
                store_instruction_atomic(
                    connection,
                    instruction,
                    inject_rollback=instruction.event_seq == rollback_event_seq,
                )
            except InjectedTransactionRollback:
                rolled_back.append(record)
            else:
                committed.append(record)
    finally:
        connection.close()

    return IngestReport(
        requested_count=len(instructions),
        committed=tuple(committed),
        rolled_back=tuple(rolled_back),
        rollback_event_seq=rollback_event_seq,
    )


def merge_ingest_reports(reports: Sequence[IngestReport]) -> IngestReport:
    committed: list[dict[str, Any]] = []
    rolled_back: list[dict[str, Any]] = []
    rollback_event_seq: int | None = None
    for report in reports:
        committed.extend(report.committed)
        rolled_back.extend(report.rolled_back)
        if report.rollback_event_seq is not None:
            rollback_event_seq = report.rollback_event_seq
    return IngestReport(
        requested_count=sum(report.requested_count for report in reports),
        committed=tuple(committed),
        rolled_back=tuple(rolled_back),
        rollback_event_seq=rollback_event_seq,
    )


def atomic_consistency_snapshot(database: str | Path) -> dict[str, Any]:
    connection = connect_database(database)
    try:
        instruction_rows = connection.execute(
            "SELECT instruction_id, event_seq FROM instructions ORDER BY event_seq"
        ).fetchall()
        outbox_rows = connection.execute(
            """
            SELECT position, instruction_id, event_seq, send_status
            FROM outbox_events
            ORDER BY position
            """
        ).fetchall()
        joined_rows = connection.execute(
            """
            SELECT
                i.instruction_id,
                i.event_seq,
                i.pipeline_section,
                i.station_code,
                o.position,
                o.send_status
            FROM instructions AS i
            LEFT JOIN outbox_events AS o
                ON o.instruction_id = i.instruction_id
            ORDER BY i.event_seq
            """
        ).fetchall()
        last_sent_position = int(
            connection.execute(
                "SELECT last_sent_position FROM publisher_state WHERE singleton_id = 1"
            ).fetchone()[0]
        )
    finally:
        connection.close()

    instruction_ids = {row["instruction_id"] for row in instruction_rows}
    outbox_ids = {row["instruction_id"] for row in outbox_rows}
    instruction_only = sorted(instruction_ids - outbox_ids)
    outbox_only = sorted(outbox_ids - instruction_ids)

    return {
        "instruction_count": len(instruction_rows),
        "outbox_count": len(outbox_rows),
        "instruction_only_ids": instruction_only,
        "outbox_only_ids": outbox_only,
        "counts_equal": len(instruction_rows) == len(outbox_rows),
        "id_sets_equal": instruction_ids == outbox_ids,
        "matched": (
            len(instruction_rows) == len(outbox_rows)
            and instruction_ids == outbox_ids
        ),
        "last_sent_position": last_sent_position,
        "rows": [dict(row) for row in joined_rows],
        "outbox_statuses": [dict(row) for row in outbox_rows],
    }


def render_atomic_report(
    ingest_report: IngestReport,
    snapshot: dict[str, Any],
) -> str:
    lines = [
        "指令记录与出站事件记录对照表",
        (
            "instruction_id | event_seq | pipeline_section | station_code | "
            "position | send_status"
        ),
    ]
    for row in snapshot["rows"]:
        lines.append(
            f"{row['instruction_id']} | {row['event_seq']} | "
            f"{row['pipeline_section']} | {row['station_code']} | "
            f"{row['position']} | {row['send_status']}"
        )
    lines.extend(
        [
            (
                f"条数核对: instructions={snapshot['instruction_count']} "
                f"outbox={snapshot['outbox_count']} "
                f"counts_equal={snapshot['counts_equal']}"
            ),
            (
                "指令号集合核对: "
                f"id_sets_equal={snapshot['id_sets_equal']} "
                f"instruction_only={snapshot['instruction_only_ids']} "
                f"outbox_only={snapshot['outbox_only_ids']}"
            ),
            (
                f"本次写入: requested={ingest_report.requested_count} "
                f"committed={len(ingest_report.committed)} "
                f"rolled_back={len(ingest_report.rolled_back)}"
            ),
            (
                "回滚目标: "
                f"event_seq={ingest_report.rollback_event_seq} "
                "instruction_ids="
                f"{[item['instruction_id'] for item in ingest_report.rolled_back]}"
            ),
        ]
    )
    return "\n".join(lines)


def get_last_sent_position(database: str | Path) -> int:
    connection = connect_database(database)
    try:
        row = connection.execute(
            "SELECT last_sent_position FROM publisher_state WHERE singleton_id = 1"
        ).fetchone()
        return int(row[0])
    finally:
        connection.close()


def instruction_exists(
    database: str | Path,
    instruction_id: str,
) -> bool:
    connection = connect_database(database)
    try:
        row = connection.execute(
            "SELECT 1 FROM instructions WHERE instruction_id = ?",
            (instruction_id,),
        ).fetchone()
        return row is not None
    finally:
        connection.close()


def outbox_event_exists(
    database: str | Path,
    instruction_id: str,
) -> bool:
    connection = connect_database(database)
    try:
        row = connection.execute(
            "SELECT 1 FROM outbox_events WHERE instruction_id = ?",
            (instruction_id,),
        ).fetchone()
        return row is not None
    finally:
        connection.close()


def list_outbox_events(
    database: str | Path,
    *,
    send_status: str | None = None,
) -> list[dict[str, Any]]:
    connection = connect_database(database)
    try:
        if send_status is None:
            rows = connection.execute(
                "SELECT * FROM outbox_events ORDER BY position"
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM outbox_events
                WHERE send_status = ?
                ORDER BY position
                """,
                (send_status,),
            ).fetchall()
    finally:
        connection.close()

    events: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        events.append(item)
    return events


def list_instructions(database: str | Path) -> list[dict[str, Any]]:
    connection = connect_database(database)
    try:
        rows = connection.execute(
            "SELECT * FROM instructions ORDER BY event_seq"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def list_receipts(database: str | Path) -> list[dict[str, Any]]:
    connection = connect_database(database)
    try:
        rows = connection.execute(
            "SELECT * FROM station_receipts ORDER BY receipt_id"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def save_receipts(
    database: str | Path,
    receipts: Iterable[StationReceipt],
) -> int:
    receipt_list = list(receipts)
    connection = connect_database(database)
    try:
        with transaction(connection):
            connection.executemany(
                """
                INSERT INTO station_receipts (
                    instruction_id,
                    event_seq,
                    station_code,
                    exec_result,
                    received_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (
                        receipt.instruction_id,
                        receipt.event_seq,
                        receipt.station_code,
                        receipt.exec_result,
                        receipt.received_at,
                    )
                    for receipt in receipt_list
                ],
            )
    finally:
        connection.close()
    return len(receipt_list)


def list_publish_attempts(database: str | Path) -> list[dict[str, Any]]:
    connection = connect_database(database)
    try:
        rows = connection.execute(
            "SELECT * FROM publish_attempts ORDER BY attempt_id"
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]
