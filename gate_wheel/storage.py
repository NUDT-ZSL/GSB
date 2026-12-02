from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .errors import config_error
from .generator import canonical_json_bytes
from .models import EngineState, WheelConfig, WheelMessage

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    alarm_id TEXT PRIMARY KEY,
    source_event_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    created_minute INTEGER NOT NULL,
    due_minute INTEGER NOT NULL,
    delay_minutes INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    rounds INTEGER NOT NULL,
    insert_seq INTEGER NOT NULL,
    status TEXT NOT NULL,
    wheel_active INTEGER NOT NULL,
    delivered_minute INTEGER,
    cancel_event_id TEXT,
    canceled_minute INTEGER,
    formula TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS insertions (
    seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    alarm_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    created_minute INTEGER NOT NULL,
    due_minute INTEGER NOT NULL,
    delay_minutes INTEGER NOT NULL,
    offset_ticks INTEGER NOT NULL,
    target_step INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    rounds INTEGER NOT NULL,
    insert_seq INTEGER NOT NULL,
    formula TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS steps (
    seq INTEGER PRIMARY KEY,
    from_minute INTEGER NOT NULL,
    to_minute INTEGER NOT NULL,
    pointer_before INTEGER NOT NULL,
    pointer_after INTEGER NOT NULL,
    traversed_slots_json TEXT NOT NULL,
    ticks_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS judgments (
    seq INTEGER PRIMARY KEY,
    step_seq INTEGER NOT NULL,
    alarm_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    scan_minute INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    due_minute INTEGER NOT NULL,
    rounds_before INTEGER NOT NULL,
    rounds_after INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    basis TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    seq INTEGER PRIMARY KEY,
    alarm_id TEXT NOT NULL,
    delivery_minute INTEGER NOT NULL,
    due_minute INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    insert_seq INTEGER NOT NULL,
    basis TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cancellations (
    seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    alarm_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    sensor_id TEXT NOT NULL,
    canceled_minute INTEGER NOT NULL,
    due_minute INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    rounds INTEGER NOT NULL,
    basis TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_id TEXT PRIMARY KEY,
    event_order INTEGER NOT NULL,
    logical_minute INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    processing_seq INTEGER NOT NULL UNIQUE
);
"""


class StateStore:
    def __init__(self, path: str | Path, connection: sqlite3.Connection):
        self.path = Path(path)
        self.conn = connection

    @classmethod
    def open(cls, path: str | Path, config: WheelConfig) -> "StateStore":
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(DDL)
        store = cls(path, conn)
        stored = store.get_meta("config")
        if stored is None:
            store.set_meta_many(
                {
                    "schema_version": str(SCHEMA_VERSION),
                    "config": canonical_json_bytes(config.to_dict()).decode("utf-8"),
                    "current_minute": str(config.start_minute),
                    "pointer": str(config.initial_pointer),
                    "next_insert_seq": "1",
                    "next_step_seq": "1",
                    "next_judgment_seq": "1",
                    "next_delivery_seq": "1",
                    "next_cancel_seq": "1",
                    "next_processing_seq": "1",
                    "last_resume": "{}",
                }
            )
        else:
            try:
                existing = json.loads(stored)
            except json.JSONDecodeError as exc:
                raise config_error(
                    "SQLite 中保存的 config 无法解析",
                    field="config",
                    value=str(exc),
                )
            if existing != config.to_dict():
                raise config_error(
                    "SQLite 中保存的 config 与当前时间轮规格不一致",
                    field="config",
                    value={"stored": existing, "current": config.to_dict()},
                )
            version = store.get_meta("schema_version")
            if version != str(SCHEMA_VERSION):
                raise config_error(
                    "SQLite 状态库 schema_version 不受支持",
                    field="schema_version",
                    value=version,
                )
        return store

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "StateStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def get_meta_json(self, key: str, default: Any) -> Any:
        raw = self.get_meta(key)
        return default if raw is None else json.loads(raw)

    def set_meta_many(self, values: dict[str, str]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                list(values.items()),
            )

    def load_state(self, config: WheelConfig) -> EngineState:
        current_minute = int(self.get_meta("current_minute"))
        pointer = int(self.get_meta("pointer"))
        messages: dict[str, WheelMessage] = {}
        for row in self.conn.execute("SELECT * FROM messages ORDER BY insert_seq"):
            message = WheelMessage(
                alarm_id=row["alarm_id"],
                source_event_id=row["source_event_id"],
                station_id=row["station_id"],
                sensor_id=row["sensor_id"],
                created_minute=row["created_minute"],
                due_minute=row["due_minute"],
                delay_minutes=row["delay_minutes"],
                slot=row["slot"],
                rounds=row["rounds"],
                insert_seq=row["insert_seq"],
                status=row["status"],
                wheel_active=bool(row["wheel_active"]),
                delivered_minute=row["delivered_minute"],
                cancel_event_id=row["cancel_event_id"],
                canceled_minute=row["canceled_minute"],
                formula=row["formula"],
            )
            messages[message.alarm_id] = message
        return EngineState(
            config=config,
            current_minute=current_minute,
            pointer=pointer,
            messages=messages,
            next_insert_seq=int(self.get_meta("next_insert_seq")),
            next_step_seq=int(self.get_meta("next_step_seq")),
            next_judgment_seq=int(self.get_meta("next_judgment_seq")),
            next_delivery_seq=int(self.get_meta("next_delivery_seq")),
            next_cancel_seq=int(self.get_meta("next_cancel_seq")),
            next_processing_seq=int(self.get_meta("next_processing_seq")),
        )

    def processed_events(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for row in self.conn.execute(
            "SELECT * FROM processed_events ORDER BY processing_seq"
        ):
            result[row["event_id"]] = {
                "event_order": row["event_order"],
                "logical_minute": row["logical_minute"],
                "event_type": row["event_type"],
                "fingerprint": row["fingerprint"],
                "processing_seq": row["processing_seq"],
            }
        return result

    def checkpoint(
        self,
        state: EngineState,
        new_insertions: Iterable[dict[str, Any]],
        new_steps: Iterable[dict[str, Any]],
        new_judgments: Iterable[dict[str, Any]],
        new_deliveries: Iterable[dict[str, Any]],
        new_cancellations: Iterable[dict[str, Any]],
        new_processed_events: Iterable[dict[str, Any]],
    ) -> None:
        message_rows = []
        for message in sorted(state.messages.values(), key=lambda item: item.insert_seq):
            message_rows.append(
                (
                    message.alarm_id,
                    message.source_event_id,
                    message.station_id,
                    message.sensor_id,
                    message.created_minute,
                    message.due_minute,
                    message.delay_minutes,
                    message.slot,
                    message.rounds,
                    message.insert_seq,
                    message.status,
                    int(message.wheel_active),
                    message.delivered_minute,
                    message.cancel_event_id,
                    message.canceled_minute,
                    message.formula,
                )
            )
        with self.conn:
            self.conn.executemany(
                """
                INSERT INTO messages(
                    alarm_id, source_event_id, station_id, sensor_id,
                    created_minute, due_minute, delay_minutes, slot, rounds,
                    insert_seq, status, wheel_active, delivered_minute,
                    cancel_event_id, canceled_minute, formula
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alarm_id) DO UPDATE SET
                    source_event_id = excluded.source_event_id,
                    station_id = excluded.station_id,
                    sensor_id = excluded.sensor_id,
                    created_minute = excluded.created_minute,
                    due_minute = excluded.due_minute,
                    delay_minutes = excluded.delay_minutes,
                    slot = excluded.slot,
                    rounds = excluded.rounds,
                    insert_seq = excluded.insert_seq,
                    status = excluded.status,
                    wheel_active = excluded.wheel_active,
                    delivered_minute = excluded.delivered_minute,
                    cancel_event_id = excluded.cancel_event_id,
                    canceled_minute = excluded.canceled_minute,
                    formula = excluded.formula
                """,
                message_rows,
            )
            self.conn.executemany(
                """
                INSERT INTO insertions(
                    seq, event_id, alarm_id, station_id, sensor_id,
                    created_minute, due_minute, delay_minutes, offset_ticks,
                    target_step, slot, rounds, insert_seq, formula
                ) VALUES(:seq, :event_id, :alarm_id, :station_id, :sensor_id,
                         :created_minute, :due_minute, :delay_minutes,
                         :offset_ticks, :target_step, :slot, :rounds,
                         :insert_seq, :formula)
                """,
                list(new_insertions),
            )
            self.conn.executemany(
                """
                INSERT INTO steps(
                    seq, from_minute, to_minute, pointer_before,
                    pointer_after, traversed_slots_json, ticks_json
                ) VALUES(:seq, :from_minute, :to_minute, :pointer_before,
                         :pointer_after, :traversed_slots_json, :ticks_json)
                """,
                list(new_steps),
            )
            self.conn.executemany(
                """
                INSERT INTO judgments(
                    seq, step_seq, alarm_id, station_id, sensor_id,
                    scan_minute, slot, due_minute, rounds_before,
                    rounds_after, outcome, basis
                ) VALUES(:seq, :step_seq, :alarm_id, :station_id, :sensor_id,
                         :scan_minute, :slot, :due_minute, :rounds_before,
                         :rounds_after, :outcome, :basis)
                """,
                list(new_judgments),
            )
            self.conn.executemany(
                """
                INSERT INTO deliveries(
                    seq, alarm_id, delivery_minute, due_minute, slot,
                    insert_seq, basis
                ) VALUES(:seq, :alarm_id, :delivery_minute, :due_minute,
                         :slot, :insert_seq, :basis)
                """,
                list(new_deliveries),
            )
            self.conn.executemany(
                """
                INSERT INTO cancellations(
                    seq, event_id, alarm_id, station_id, sensor_id,
                    canceled_minute, due_minute, slot, rounds, basis
                ) VALUES(:seq, :event_id, :alarm_id, :station_id, :sensor_id,
                         :canceled_minute, :due_minute, :slot, :rounds, :basis)
                """,
                list(new_cancellations),
            )
            self.conn.executemany(
                """
                INSERT INTO processed_events(
                    event_id, event_order, logical_minute, event_type,
                    fingerprint, processing_seq
                ) VALUES(:event_id, :event_order, :logical_minute, :event_type,
                         :fingerprint, :processing_seq)
                """,
                list(new_processed_events),
            )
            self.conn.executemany(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [
                    ("current_minute", str(state.current_minute)),
                    ("pointer", str(state.pointer)),
                    ("next_insert_seq", str(state.next_insert_seq)),
                    ("next_step_seq", str(state.next_step_seq)),
                    ("next_judgment_seq", str(state.next_judgment_seq)),
                    ("next_delivery_seq", str(state.next_delivery_seq)),
                    ("next_cancel_seq", str(state.next_cancel_seq)),
                    ("next_processing_seq", str(state.next_processing_seq)),
                ],
            )

    def set_resume(self, resume: dict[str, Any]) -> None:
        self.set_meta_many(
            {"last_resume": canonical_json_bytes(resume).decode("utf-8")}
        )

    def build_trace(self) -> dict[str, Any]:
        config = self.get_meta_json("config", {})
        resume = self.get_meta_json("last_resume", {})
        current_minute = int(self.get_meta("current_minute"))
        pointer = int(self.get_meta("pointer"))

        insertions = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM insertions ORDER BY seq")
        ]
        steps = []
        for row in self.conn.execute("SELECT * FROM steps ORDER BY seq"):
            item = dict(row)
            item["traversed_slots"] = json.loads(item.pop("traversed_slots_json"))
            item["traversed_slot_set"] = sorted(set(item["traversed_slots"]))
            item["ticks"] = json.loads(item.pop("ticks_json"))
            steps.append(item)
        judgments = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM judgments ORDER BY seq")
        ]
        deliveries = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM deliveries ORDER BY seq")
        ]
        cancellations = [
            dict(row)
            for row in self.conn.execute("SELECT * FROM cancellations ORDER BY seq")
        ]
        messages = []
        slots: dict[str, list[dict[str, Any]]] = {
            str(index): [] for index in range(int(config["slots"]))
        }
        for row in self.conn.execute("SELECT * FROM messages ORDER BY insert_seq"):
            item = dict(row)
            item["wheel_active"] = bool(item["wheel_active"])
            messages.append(item)
            if item["wheel_active"]:
                slots[str(item["slot"])].append(
                    {
                        "alarm_id": item["alarm_id"],
                        "due_minute": item["due_minute"],
                        "rounds": item["rounds"],
                        "status": item["status"],
                        "insert_seq": item["insert_seq"],
                    }
                )
        processed_events = [
            dict(row)
            for row in self.conn.execute(
                "SELECT * FROM processed_events ORDER BY processing_seq"
            )
        ]

        delivered_ids = {item["alarm_id"] for item in deliveries}
        cancelled_ids = {item["alarm_id"] for item in cancellations}
        expected_pointer = (
            (current_minute - int(config.get("start_minute", 0)))
            // int(config["tick_minutes"])
        ) % int(config["slots"])
        delivery_order = [
            (item["delivery_minute"], item["insert_seq"]) for item in deliveries
        ]
        active_messages = [item for item in messages if item["wheel_active"]]
        verification = {
            "delivery_time_equals_fixed_due": all(
                item["delivery_minute"] == item["due_minute"] for item in deliveries
            ),
            "delivery_order_is_due_then_insert_sequence": delivery_order
            == sorted(delivery_order),
            "cancelled_messages_never_delivered": not bool(
                delivered_ids.intersection(cancelled_ids)
            ),
            "pointer_matches_logical_time": pointer == expected_pointer,
            "active_cancelled_messages_wait_for_scan": all(
                item["status"] != "CANCELED"
                or item["due_minute"] >= current_minute
                for item in active_messages
            ),
            "active_pending_rounds_are_non_negative": all(
                item["rounds"] >= 0 for item in active_messages
            ),
        }
        verification["ok"] = all(verification.values())

        return {
            "schema_version": SCHEMA_VERSION,
            "config": config,
            "resume": resume,
            "insertions": insertions,
            "steps": steps,
            "judgments": judgments,
            "deliveries": deliveries,
            "cancellations": cancellations,
            "messages": messages,
            "slots": slots,
            "processed_events": processed_events,
            "final_state": {
                "current_minute": current_minute,
                "pointer": pointer,
                "expected_pointer": expected_pointer,
            },
            "summary": {
                "processed_events": len(processed_events),
                "insertions": len(insertions),
                "steps": len(steps),
                "judgments": len(judgments),
                "deliveries": len(deliveries),
                "cancellations": len(cancellations),
                "pending": sum(item["status"] == "PENDING" for item in messages),
                "delivered": sum(item["status"] == "DELIVERED" for item in messages),
                "canceled": sum(item["status"] == "CANCELED" for item in messages),
                "active_slot_messages": len(active_messages),
            },
            "verification": verification,
            "formula": (
                "target_step=(logical_minute-start_minute)/tick_minutes"
                "+delay_minutes/tick_minutes; slot=target_step%slots; "
                "rounds=floor((delay_minutes/tick_minutes-1)/slots); "
                "due_minute=logical_minute+delay_minutes"
            ),
        }

