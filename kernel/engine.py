"""Deterministic replay kernel.

The engine replays the fixed feeds as a stable-merged timeline per partition.
Each merged item is applied inside one SQLite transaction together with its
checkpoint advance, so an interrupted run resumes from the last persisted
position and converges to the same accounts as a single full run.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from . import storage
from .ingest import input_fingerprint, parse_ts

KIND_ARRIVAL = "message_arrival"
KIND_FETCH = "fetch"
KIND_CONFIRM_SUCCESS = "confirm_success"
KIND_CONFIRM_LOST = "confirm_lost"
KIND_REBALANCE = "rebalance"
KIND_CONSUMED = "consumed"

REASON_OLD = "old_version"
REASON_DUP = "duplicate_version"
REASON_TOMBSTONE = "tombstone_hit"


# ---------------------------------------------------------------------------
# Timeline construction
# ---------------------------------------------------------------------------


def build_timeline(
    messages: list[dict[str, Any]], events: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    """Stable-merge arrivals and consumer events per partition.

    Sort key is ``(logical_time, tie_group, tie_index)`` where event tie index
    is the physical event-file sequence (file appearance order) and message
    tie index is the message file line. Python's sort is stable; identical
    logical times inside one event file keep their file order.
    """
    messages_by_partition: dict[int, list[dict[str, Any]]] = {}
    for message in messages:
        messages_by_partition.setdefault(message["partition"], []).append(message)

    by_partition: dict[int, list[dict[str, Any]]] = {}
    partitions = set(messages_by_partition)
    partitions.update(int(event["partition"]) for event in events)

    for partition in sorted(partitions):
        items: list[dict[str, Any]] = []
        for message in messages_by_partition.get(partition, []):
            items.append(
                {
                    "partition": partition,
                    "logical_time": int(message["arrival_time"]),
                    "kind": KIND_ARRIVAL,
                    "source_event_seq": None,
                    "tie_group": 1,
                    "tie_index": int(message["line_no"]),
                    "payload": message,
                }
            )
        for event in events:
            if int(event["partition"]) != partition:
                continue
            items.append(
                {
                    "partition": partition,
                    "logical_time": int(event["logical_time"]),
                    "kind": str(event["kind"]),
                    "source_event_seq": int(event["event_seq"]),
                    "tie_group": 0,
                    "tie_index": int(event["event_seq"]),
                    "payload": event,
                }
            )
        items.sort(key=lambda item: (item["logical_time"], item["tie_group"], item["tie_index"]))
        for pseq, item in enumerate(items, start=1):
            item["pseq"] = pseq
        by_partition[partition] = items

    all_items = [item for items in by_partition.values() for item in items]
    all_items.sort(key=lambda item: (item["logical_time"], item["partition"], item["pseq"]))
    for gseq, item in enumerate(all_items, start=1):
        item["gseq"] = gseq
    return all_items, by_partition


# ---------------------------------------------------------------------------
# Input persistence
# ---------------------------------------------------------------------------


def persist_inputs(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    messages: list[dict[str, Any]],
    rejects: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> None:
    for message in messages:
        conn.execute(
            """
            INSERT OR IGNORE INTO message(
                partition, offset_value, msg_id, barcode, version, scan_ts,
                arrival_time, source_file, line_no
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message["partition"], message["offset_value"], message["msg_id"],
                message["barcode"], message["version"], message["scan_ts"],
                message["arrival_time"], message["source_file"], message["line_no"],
            ),
        )

    for reject in rejects:
        storage.add_reject(
            conn,
            code=reject["code"],
            source=reject["source"],
            source_file=reject.get("source_file"),
            line_no=reject.get("line_no"),
            reason=reject["reason"],
            partition=reject.get("partition"),
            offset_value=reject.get("offset_value"),
            raw=reject.get("raw"),
        )

    for event in events:
        conn.execute(
            """
            INSERT OR IGNORE INTO event_record(
                event_seq, logical_time, partition, kind, consumer, batch_id,
                start_offset, end_offset, reason, raw
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_seq"], int(event["logical_time"]), int(event["partition"]),
                str(event["kind"]), event.get("consumer"), event.get("batch_id"),
                event.get("start_offset"), event.get("end_offset"), event.get("reason"),
                json.dumps(event, ensure_ascii=False),
            ),
        )

    fingerprint = input_fingerprint(config, Path(config["_samples_dir"]))
    storage.set_meta(conn, "input_fingerprint", fingerprint)
    storage.set_meta(conn, "schema_version", str(config.get("schema_version", 1)))
    conn.commit()

    for partition_cfg in config["partitions"]:
        partition = int(partition_cfg["partition"])
        end = max(
            (m["offset_value"] for m in messages if m["partition"] == partition),
            default=-1,
        )
        conn.execute(
            """
            INSERT INTO partition_state(partition, committed_offset, message_end)
            VALUES (?, -1, ?)
            ON CONFLICT(partition) DO UPDATE SET message_end = excluded.message_end
            """,
            (partition, end),
        )
    conn.commit()


# ---------------------------------------------------------------------------
# Per-item state machine
# ---------------------------------------------------------------------------


def _partition_state(conn: sqlite3.Connection, partition: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT committed_offset, message_end FROM partition_state WHERE partition = ?",
        (partition,),
    ).fetchone()
    if row is None:
        raise RuntimeError(f"partition {partition} state missing; run persist_inputs first")
    return row


def _message_at(
    conn: sqlite3.Connection, partition: int, offset: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM message WHERE partition = ? AND offset_value = ?",
        (partition, offset),
    ).fetchone()


def _tombstone_sets(config: dict[str, Any]) -> tuple[set[str], set[str]]:
    tombstones = config.get("tombstones", {})
    return set(tombstones.get("barcodes", [])), set(tombstones.get("msg_ids", []))


def _upsert_batch_fetch(
    conn: sqlite3.Connection, item: dict[str, Any], event: dict[str, Any], status: str,
    reject_code: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO batch(
            partition, batch_id, consumer, start_offset, end_offset,
            fetch_pseq, fetch_event_seq, fetch_logical_time, status, reject_code
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(partition, batch_id) DO UPDATE SET
            consumer = excluded.consumer,
            start_offset = excluded.start_offset,
            end_offset = excluded.end_offset,
            fetch_pseq = excluded.fetch_pseq,
            fetch_event_seq = excluded.fetch_event_seq,
            fetch_logical_time = excluded.fetch_logical_time
        """,
        (
            item["partition"], event.get("batch_id"), event.get("consumer"),
            event.get("start_offset"), event.get("end_offset"),
            item["pseq"], event["event_seq"], event["logical_time"], status, reject_code,
        ),
    )


def _record_fetch_rejection(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    item: dict[str, Any],
    event: dict[str, Any],
    reason: str,
) -> None:
    storage.add_reject(
        conn,
        code="E_FETCH_RANGE",
        source="events",
        source_file=config["events_file"],
        line_no=event["event_seq"],
        reason=reason,
        partition=item["partition"],
        batch_id=event.get("batch_id"),
        start_offset=event.get("start_offset"),
        end_offset=event.get("end_offset"),
        raw=json.dumps(event, ensure_ascii=False),
        created_gseq=item["gseq"],
    )
    _upsert_batch_fetch(conn, item, event, status="rejected", reject_code="E_FETCH_RANGE")


def _handle_fetch(conn: sqlite3.Connection, config: dict[str, Any], item: dict[str, Any]) -> None:
    event = item["payload"]
    partition = item["partition"]
    start = event.get("start_offset")
    end = event.get("end_offset")
    state = _partition_state(conn, partition)
    committed = int(state["committed_offset"])
    message_end = int(state["message_end"])

    rejection: str | None = None
    if not isinstance(start, int) or not isinstance(end, int) or start > end:
        rejection = f"拉取区间非法: start={start}, end={end}"
    elif start <= committed:
        rejection = (
            f"E_FETCH_RANGE 交叉越界：拉取起点 {start} 落在已确认位点 {committed} 之前"
            f"（批次 {event.get('batch_id')}）"
        )
    elif end > message_end:
        rejection = (
            f"E_FETCH_RANGE 交叉越界：拉取终点 {end} 超出分区消息末尾 {message_end}"
            f"（批次 {event.get('batch_id')}）"
        )

    if rejection is not None:
        _record_fetch_rejection(conn, config, item, event, rejection)
        return

    _upsert_batch_fetch(conn, item, event, status="fetched")

    for offset in range(int(start), int(end) + 1):
        message = _message_at(conn, partition, offset)
        if message is None:
            continue
        conn.execute(
            """
            INSERT OR IGNORE INTO admission(
                partition, batch_id, offset_value, msg_id, barcode, version,
                fetch_pseq, fetch_event_seq, consumer, fetch_logical_time, outcome_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                partition, event.get("batch_id"), offset, message["msg_id"],
                message["barcode"], message["version"], item["pseq"],
                event["event_seq"], event.get("consumer"), event["logical_time"],
            ),
        )


def _adjudicate_message(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    item: dict[str, Any],
    event: dict[str, Any],
    message: sqlite3.Row,
) -> None:
    tomb_barcodes, tomb_msg_ids = _tombstone_sets(config)
    partition = int(message["partition"])
    offset = int(message["offset_value"])

    if message["barcode"] in tomb_barcodes or message["msg_id"] in tomb_msg_ids:
        reason_code = REASON_TOMBSTONE
        reason = (
            f"消息 {message['msg_id']} / 包裹 {message['barcode']} 命中保留窗口墓碑配置，"
            "裁决为墓碑抑制"
        )
    else:
        current = conn.execute(
            "SELECT version FROM barcode_state WHERE barcode = ?",
            (message["barcode"],),
        ).fetchone()
        current_version = int(current["version"]) if current is not None else None

        if current_version is None or int(message["version"]) > current_version:
            conn.execute(
                """
                INSERT INTO barcode_state(
                    barcode, version, msg_id, partition, offset_value,
                    support_event_seq, support_pseq, support_batch_id, logical_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(barcode) DO UPDATE SET
                    version = excluded.version,
                    msg_id = excluded.msg_id,
                    partition = excluded.partition,
                    offset_value = excluded.offset_value,
                    support_event_seq = excluded.support_event_seq,
                    support_pseq = excluded.support_pseq,
                    support_batch_id = excluded.support_batch_id,
                    logical_time = excluded.logical_time
                """,
                (
                    message["barcode"], int(message["version"]), message["msg_id"],
                    partition, offset, event["event_seq"], item["pseq"],
                    event.get("batch_id"), event["logical_time"],
                ),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO visibility_log(
                    barcode, version, msg_id, partition, offset_value,
                    event_seq, pseq, batch_id, logical_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message["barcode"], int(message["version"]), message["msg_id"],
                    partition, offset, event["event_seq"], item["pseq"],
                    event.get("batch_id"), event["logical_time"],
                ),
            )
            return

        if int(message["version"]) == current_version:
            reason_code = REASON_DUP
            reason = (
                f"消息版本 v{message['version']} 不高于当前可见版本 v{current_version}，"
                "按重复版本抑制（同一扫描被重复处理）"
            )
        else:
            reason_code = REASON_OLD
            reason = (
                f"消息版本 v{message['version']} 低于当前可见版本 v{current_version}，"
                "按旧版本抑制，防止旧状态覆盖新状态"
            )

    conn.execute(
        """
        INSERT OR IGNORE INTO suppression(
            partition, pseq, gseq, logical_time, event_seq, batch_id,
            offset_value, msg_id, barcode, version, reason_code, reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            partition, item["pseq"], item["gseq"], item["logical_time"],
            event["event_seq"], event.get("batch_id"), offset, message["msg_id"],
            message["barcode"], int(message["version"]), reason_code, reason,
        ),
    )


def _handle_confirm_success(
    conn: sqlite3.Connection, config: dict[str, Any], item: dict[str, Any]
) -> None:
    event = item["payload"]
    partition = item["partition"]
    batch_id = event.get("batch_id")

    batch = conn.execute(
        "SELECT * FROM batch WHERE partition = ? AND batch_id = ?",
        (partition, batch_id),
    ).fetchone()
    if batch is None:
        _upsert_batch_fetch(conn, item, event, status="fetched")
        batch = conn.execute(
            "SELECT * FROM batch WHERE partition = ? AND batch_id = ?",
            (partition, batch_id),
        ).fetchone()

    conn.execute(
        "UPDATE batch SET outcome_event_seq = ?, outcome_pseq = ?, outcome_logical_time = ? "
        "WHERE partition = ? AND batch_id = ?",
        (event["event_seq"], item["pseq"], event["logical_time"], partition, batch_id),
    )

    if batch["status"] == "rejected":
        return

    state = _partition_state(conn, partition)
    from_offset = int(state["committed_offset"])
    to_offset = int(event["end_offset"])

    conn.execute(
        "UPDATE partition_state SET committed_offset = ?, last_logical_time = ? WHERE partition = ?",
        (to_offset, event["logical_time"], partition),
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO advance_entry(
            partition, pseq, gseq, logical_time, event_seq, consumer, batch_id,
            start_offset, end_offset, from_offset, to_offset
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            partition, item["pseq"], item["gseq"], item["logical_time"],
            event["event_seq"], event.get("consumer"), batch_id,
            event.get("start_offset"), event.get("end_offset"), from_offset, to_offset,
        ),
    )

    conn.execute(
        """
        INSERT INTO consumer_state(
            partition, consumer, last_success_offset, last_success_event_seq,
            last_success_batch_id
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(partition, consumer) DO UPDATE SET
            last_success_offset = excluded.last_success_offset,
            last_success_event_seq = excluded.last_success_event_seq,
            last_success_batch_id = excluded.last_success_batch_id
        """,
        (
            partition, event.get("consumer"), to_offset, event["event_seq"], batch_id,
        ),
    )

    conn.execute(
        "UPDATE batch SET status = 'confirmed' WHERE partition = ? AND batch_id = ?",
        (partition, batch_id),
    )
    conn.execute(
        "UPDATE admission SET outcome_status = 'confirmed', outcome_event_seq = ? "
        "WHERE partition = ? AND batch_id = ?",
        (event["event_seq"], partition, batch_id),
    )

    for offset in range(int(event["start_offset"]), to_offset + 1):
        message = _message_at(conn, partition, offset)
        if message is not None:
            _adjudicate_message(conn, config, item, event, message)


def _handle_confirm_lost(
    conn: sqlite3.Connection, config: dict[str, Any], item: dict[str, Any]
) -> None:
    event = item["payload"]
    partition = item["partition"]
    batch_id = event.get("batch_id")

    conn.execute(
        "UPDATE batch SET status = 'lost', outcome_event_seq = ?, outcome_pseq = ?, "
        "outcome_logical_time = ? WHERE partition = ? AND batch_id = ?",
        (event["event_seq"], item["pseq"], event["logical_time"], partition, batch_id),
    )
    conn.execute(
        "UPDATE admission SET outcome_status = 'lost', outcome_event_seq = ? "
        "WHERE partition = ? AND batch_id = ?",
        (event["event_seq"], partition, batch_id),
    )

    for offset in range(int(event["start_offset"]), int(event["end_offset"]) + 1):
        message = _message_at(conn, partition, offset)
        if message is None:
            continue
        conn.execute(
            """
            INSERT OR IGNORE INTO offset_pending(
                partition, offset_value, batch_id, reason, pseq, event_seq
            ) VALUES (?, ?, ?, 'confirm_ack_lost', ?, ?)
            """,
            (partition, offset, batch_id, item["pseq"], event["event_seq"]),
        )


def _handle_rebalance(conn: sqlite3.Connection, item: dict[str, Any]) -> None:
    event = item["payload"]
    partition = item["partition"]
    consumer = str(event.get("consumer") or "unknown-consumer")

    state = _partition_state(conn, partition)
    before = int(state["committed_offset"])
    consumer_row = conn.execute(
        "SELECT last_success_offset FROM consumer_state WHERE partition = ? AND consumer = ?",
        (partition, consumer),
    ).fetchone()
    if consumer_row is not None and consumer_row["last_success_offset"] is not None:
        after = int(consumer_row["last_success_offset"])
    else:
        after = before

    reason = str(event.get("reason") or f"rebalance:{consumer}")
    conn.execute(
        """
        INSERT OR IGNORE INTO rollback_record(
            partition, pseq, gseq, logical_time, event_seq, consumer, reason,
            before_offset, after_offset
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            partition, item["pseq"], item["gseq"], item["logical_time"],
            event["event_seq"], consumer, reason, before, after,
        ),
    )
    conn.execute(
        "UPDATE partition_state SET committed_offset = ?, last_logical_time = ? WHERE partition = ?",
        (after, event["logical_time"], partition),
    )


def _handle_consumed(conn: sqlite3.Connection, item: dict[str, Any]) -> None:
    event = item["payload"]
    partition = item["partition"]
    for offset in range(int(event["start_offset"]), int(event["end_offset"]) + 1):
        message = _message_at(conn, partition, offset)
        conn.execute(
            """
            INSERT OR IGNORE INTO consumed_mark(
                partition, event_seq, logical_time, consumer, offset_value, msg_id, barcode
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                partition, event["event_seq"], event["logical_time"],
                event.get("consumer"), offset,
                message["msg_id"] if message is not None else None,
                message["barcode"] if message is not None else None,
            ),
        )


def process_item(
    conn: sqlite3.Connection, config: dict[str, Any], item: dict[str, Any]
) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO processed_item(
            gseq, partition, pseq, logical_time, kind, source_event_seq, batch_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            item["gseq"], item["partition"], item["pseq"], item["logical_time"],
            item["kind"], item["source_event_seq"], item["payload"].get("batch_id"),
        ),
    )
    kind = item["kind"]
    if kind == KIND_ARRIVAL:
        return
    if kind == KIND_FETCH:
        _handle_fetch(conn, config, item)
    elif kind == KIND_CONFIRM_SUCCESS:
        _handle_confirm_success(conn, config, item)
    elif kind == KIND_CONFIRM_LOST:
        _handle_confirm_lost(conn, config, item)
    elif kind == KIND_REBALANCE:
        _handle_rebalance(conn, item)
    elif kind == KIND_CONSUMED:
        _handle_consumed(conn, item)
    else:
        raise ValueError(f"未知时间线条目类型: {kind}")


# ---------------------------------------------------------------------------
# Finalization: archive, resend plans/receipts, duplicate attribution, audit
# ---------------------------------------------------------------------------


def _build_archive(conn: sqlite3.Connection, config: dict[str, Any]) -> None:
    window = config["retention_window"]
    start = parse_ts(window["start"])
    end = parse_ts(window["end"])
    inclusive = bool(window.get("inclusive", True))

    for message in conn.execute("SELECT * FROM message ORDER BY partition, offset_value"):
        scanned = parse_ts(message["scan_ts"])
        inside = (start <= scanned <= end) if inclusive else (start < scanned < end)
        if inside:
            continue
        if scanned < start:
            boundary = "早于窗口起点"
        else:
            boundary = "晚于窗口终点"
        reason = (
            f"扫描时刻 {message['scan_ts']} {boundary}，不在保留窗口 "
            f"[{window['start']}, {window['end']}] 内，归入归档清单"
        )
        conn.execute(
            """
            INSERT INTO archive_entry(
                partition, offset_value, msg_id, barcode, version, scan_ts,
                reason_code, reason
            ) VALUES (?, ?, ?, ?, ?, ?, 'outside_retention_window', ?)
            ON CONFLICT(partition, offset_value) DO UPDATE SET
                msg_id = excluded.msg_id, barcode = excluded.barcode,
                version = excluded.version, scan_ts = excluded.scan_ts, reason = excluded.reason
            """,
            (
                message["partition"], message["offset_value"], message["msg_id"],
                message["barcode"], message["version"], message["scan_ts"], reason,
            ),
        )


def _build_resend_plans(
    conn: sqlite3.Connection, config: dict[str, Any], max_logical_time: int
) -> list[dict[str, Any]]:
    window = config["retention_window"]
    start = parse_ts(window["start"])
    end = parse_ts(window["end"])
    inclusive = bool(window.get("inclusive", True))
    tomb_barcodes, tomb_msg_ids = _tombstone_sets(config)
    skip_tombstoned = bool(config.get("resend", {}).get("skip_tombstoned", True))
    reason_code = config.get("resend", {}).get(
        "reason_code", "FINAL_WINDOW_STATE_UNCONFIRMED"
    )

    window_messages: dict[str, list[tuple[sqlite3.Row, datetime]]] = {}
    for message in conn.execute("SELECT * FROM message"):
        scanned = parse_ts(message["scan_ts"])
        inside = (start <= scanned <= end) if inclusive else (start < scanned < end)
        if inside:
            window_messages.setdefault(message["barcode"], []).append((message, scanned))

    plans: list[dict[str, Any]] = []
    for barcode, candidates in sorted(window_messages.items()):
        final_message, final_ts = max(
            candidates,
            key=lambda pair: (int(pair[0]["version"]), pair[1], int(pair[0]["offset_value"])),
        )
        if skip_tombstoned and (
            barcode in tomb_barcodes or final_message["msg_id"] in tomb_msg_ids
        ):
            continue
        confirmed = conn.execute(
            "SELECT 1 FROM admission WHERE msg_id = ? AND outcome_status = 'confirmed' LIMIT 1",
            (final_message["msg_id"],),
        ).fetchone()
        if confirmed is not None:
            continue

        plan_id = f"RP-{barcode}-v{final_message['version']}"
        reason = (
            f"包裹 {barcode} 在保留窗口内的最终状态为 v{final_message['version']}"
            f"（消息 {final_message['msg_id']} @分区{final_message['partition']}:"
            f"位点{final_message['offset_value']}，扫描时刻 {final_message['scan_ts']}），"
            "该位点没有至少一次确认成功的投递记录，生成补发计划"
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO resend_plan(
                plan_id, barcode, version, msg_id, partition, target_offset,
                reason_code, reason, status, revoke, created_logical_time
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?)
            """,
            (
                plan_id, barcode, int(final_message["version"]), final_message["msg_id"],
                final_message["partition"], int(final_message["offset_value"]),
                reason_code, reason, max_logical_time,
            ),
        )
        row = conn.execute(
            "SELECT * FROM resend_plan WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        plans.append(dict(row))
    return plans


def _apply_receipts(
    conn: sqlite3.Connection, receipts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for receipt in receipts:
        conn.execute(
            """
            INSERT OR IGNORE INTO resend_receipt(
                receipt_seq, plan_id, barcode, version, status, note, logical_time, applied
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                receipt["receipt_seq"], receipt.get("plan_id"), receipt.get("barcode"),
                receipt.get("version"), str(receipt["status"]), receipt.get("note"),
                receipt.get("logical_time"),
            ),
        )

        plan = None
        if receipt.get("plan_id"):
            plan = conn.execute(
                "SELECT * FROM resend_plan WHERE plan_id = ?", (receipt["plan_id"],)
            ).fetchone()
        if plan is None and receipt.get("barcode") is not None and receipt.get("version") is not None:
            plan = conn.execute(
                "SELECT * FROM resend_plan WHERE barcode = ? AND version = ?",
                (receipt["barcode"], int(receipt["version"])),
            ).fetchone()

        if plan is None:
            warnings.append(
                {
                    "code": "E_RESEND_RECEIPT_UNKNOWN",
                    "severity": "warning",
                    "event_seq": receipt["receipt_seq"],
                    "barcode": receipt.get("barcode"),
                    "detail": (
                        f"补发回执 {receipt['receipt_seq']}（{receipt.get('status')}）"
                        "找不到对应补发计划"
                    ),
                }
            )
            continue

        status = str(receipt["status"])
        if status == "success":
            conn.execute(
                "UPDATE resend_plan SET status = 'resent', revoke = 0 WHERE plan_id = ?",
                (plan["plan_id"],),
            )
        elif status in ("failed", "timeout"):
            conn.execute(
                "UPDATE resend_plan SET revoke = 1 WHERE plan_id = ? AND status = 'pending'",
                (plan["plan_id"],),
            )
        else:
            warnings.append(
                {
                    "code": "E_RESEND_RECEIPT_STATUS",
                    "severity": "warning",
                    "event_seq": receipt["receipt_seq"],
                    "barcode": receipt.get("barcode"),
                    "detail": f"未知补发回执状态: {status}",
                }
            )
    return warnings


def _build_delivery_accounts(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM duplicate_delivery")
    conn.execute("DELETE FROM lost_message")

    counts = {
        row["msg_id"]: int(row["c"])
        for row in conn.execute(
            "SELECT msg_id, COUNT(*) AS c FROM admission GROUP BY msg_id"
        ).fetchall()
    }

    for message in conn.execute("SELECT * FROM message ORDER BY partition, offset_value"):
        msg_id = message["msg_id"]
        accept_count = counts.get(msg_id, 0)
        if accept_count == 0:
            conn.execute(
                """
                INSERT INTO lost_message(
                    partition, msg_id, barcode, offset_value, version, scan_ts, reason
                ) VALUES (?, ?, ?, ?, ?, ?, 'no_valid_fetch_admission')
                """,
                (
                    message["partition"], msg_id, message["barcode"],
                    message["offset_value"], message["version"], message["scan_ts"],
                ),
            )
            continue

        if accept_count <= 1:
            continue

        trail = [
            dict(row)
            for row in conn.execute(
                """
                SELECT batch_id, fetch_pseq, fetch_event_seq, consumer,
                       fetch_logical_time, outcome_status, outcome_event_seq
                FROM admission WHERE msg_id = ? ORDER BY fetch_pseq, id
                """,
                (msg_id,),
            ).fetchall()
        ]
        sources: set[str] = set()
        source_detail: dict[str, Any] = {}

        lost_trail = [entry for entry in trail if entry["outcome_status"] == "lost"]
        if lost_trail:
            sources.add("confirm_lost")
            source_detail["confirm_lost"] = [
                {
                    "batch_id": entry["batch_id"],
                    "fetch_event_seq": entry["fetch_event_seq"],
                    "outcome_event_seq": entry["outcome_event_seq"],
                }
                for entry in lost_trail
            ]

        rollback_hits: list[dict[str, Any]] = []
        for rollback in conn.execute(
            "SELECT * FROM rollback_record WHERE partition = ? ORDER BY pseq",
            (message["partition"],),
        ).fetchall():
            before = rollback["before_offset"]
            after = rollback["after_offset"]
            if before is None or after is None:
                continue
            reopened = after < int(message["offset_value"]) <= before
            redelivered_after = any(
                entry["fetch_pseq"] is not None
                and int(entry["fetch_pseq"]) > int(rollback["pseq"])
                for entry in trail
            )
            if reopened and redelivered_after:
                rollback_hits.append(
                    {
                        "event_seq": rollback["event_seq"],
                        "pseq": rollback["pseq"],
                        "consumer": rollback["consumer"],
                        "reason": rollback["reason"],
                        "before_offset": before,
                        "after_offset": after,
                    }
                )
        if rollback_hits:
            sources.add("rebalance")
            source_detail["rebalance"] = rollback_hits

        conn.execute(
            """
            INSERT INTO duplicate_delivery(
                partition, msg_id, barcode, offset_value, version, accept_count,
                sources_json, source_detail_json, trail_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message["partition"], msg_id, message["barcode"],
                message["offset_value"], message["version"], accept_count,
                json.dumps(sorted(sources), ensure_ascii=False),
                json.dumps(source_detail, ensure_ascii=False),
                json.dumps(trail, ensure_ascii=False, default=str),
            ),
        )


def _build_violations(
    conn: sqlite3.Connection, receipt_warnings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    conn.execute("DELETE FROM verification_violation")
    violations: list[dict[str, Any]] = []

    for mark in conn.execute(
        "SELECT * FROM consumed_mark ORDER BY event_seq, offset_value"
    ).fetchall():
        supported = conn.execute(
            """
            SELECT 1 FROM admission
            WHERE partition = ? AND offset_value = ? AND outcome_status = 'confirmed'
            LIMIT 1
            """,
            (mark["partition"], mark["offset_value"]),
        ).fetchone()
        if supported is not None:
            continue
        key = (
            f"E_CONSUMED_WITHOUT_SUCCESS:{mark['partition']}:"
            f"{mark['event_seq']}:{mark['offset_value']}"
        )
        violation = {
            "dedup_key": key,
            "code": "E_CONSUMED_WITHOUT_SUCCESS",
            "severity": "error",
            "partition": mark["partition"],
            "event_seq": mark["event_seq"],
            "msg_id": mark["msg_id"],
            "barcode": mark["barcode"],
            "offset_value": mark["offset_value"],
            "detail": (
                f"位点 {mark['partition']}:{mark['offset_value']} 被消费者事件 "
                f"{mark['event_seq']}（{mark['consumer']}）标记为已消费，但缺少至少一次"
                "确认成功的最后投递记录，按语义违规进入核验报告"
            ),
        }
        violations.append(violation)
        conn.execute(
            """
            INSERT OR IGNORE INTO verification_violation(
                dedup_key, code, severity, partition, event_seq, msg_id, barcode,
                offset_value, detail
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                violation["dedup_key"], violation["code"], violation["severity"],
                violation["partition"], violation["event_seq"], violation["msg_id"],
                violation["barcode"], violation["offset_value"], violation["detail"],
            ),
        )

    for warning in receipt_warnings:
        key = f"{warning['code']}:{warning['event_seq']}"
        conn.execute(
            """
            INSERT OR IGNORE INTO verification_violation(
                dedup_key, code, severity, partition, event_seq, msg_id, barcode,
                offset_value, detail
            ) VALUES (?, ?, 'warning', NULL, ?, NULL, ?, NULL, ?)
            """,
            (key, warning["code"], warning["event_seq"], warning.get("barcode"),
             warning["detail"]),
        )
        violations.append({**warning, "dedup_key": key})

    return violations


def invariant_checks(
    conn: sqlite3.Connection, timeline_total: int | None = None
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    checkpoint = storage.get_meta(conn, "checkpoint_gseq")
    if timeline_total is not None:
        ok = checkpoint is not None and int(checkpoint) == timeline_total
        checks.append(
            {
                "name": "checkpoint_reached_timeline_end",
                "ok": ok,
                "detail": f"checkpoint_gseq={checkpoint}, timeline_total={timeline_total}",
            }
        )

    broken_support: list[str] = []
    for state in conn.execute("SELECT * FROM barcode_state"):
        event = conn.execute(
            "SELECT kind FROM event_record WHERE event_seq = ?",
            (state["support_event_seq"],),
        ).fetchone()
        advance = conn.execute(
            "SELECT 1 FROM advance_entry WHERE partition = ? AND pseq = ?",
            (state["partition"], state["support_pseq"]),
        ).fetchone()
        admitted = conn.execute(
            """
            SELECT 1 FROM admission
            WHERE msg_id = ? AND outcome_status = 'confirmed'
            LIMIT 1
            """,
            (state["msg_id"],),
        ).fetchone()
        if event is None or event["kind"] != KIND_CONFIRM_SUCCESS or advance is None or admitted is None:
            broken_support.append(
                f"{state['barcode']} v{state['version']} -> {state['msg_id']} "
                f"support_event_seq={state['support_event_seq']}"
            )
    checks.append(
        {
            "name": "visible_state_supported_by_success_confirmation",
            "ok": not broken_support,
            "detail": "全部可见状态均能回溯到确认成功事件、位点推进条目与成功接纳记录"
            if not broken_support else "、".join(broken_support),
        }
    )

    dup_plans = conn.execute(
        "SELECT barcode, version, COUNT(*) AS c FROM resend_plan GROUP BY barcode, version HAVING c > 1"
    ).fetchall()
    checks.append(
        {
            "name": "resend_plan_unique_barcode_version",
            "ok": not dup_plans,
            "detail": "同一包裹条码同一状态版本至多一个补发计划项"
            if not dup_plans else f"重复计划: {[dict(r) for r in dup_plans]}",
        }
    )

    missing_targets = [
        row["plan_id"]
        for row in conn.execute(
            """
            SELECT p.plan_id FROM resend_plan p
            LEFT JOIN message m ON m.partition = p.partition AND m.offset_value = p.target_offset
            WHERE m.msg_id IS NULL
            """
        ).fetchall()
    ]
    checks.append(
        {
            "name": "resend_plan_target_traceable",
            "ok": not missing_targets,
            "detail": "全部计划项目标位点可回溯到合法消息"
            if not missing_targets else f"不可追溯计划: {missing_targets}",
        }
    )

    orphan_suppressions = conn.execute(
        """
        SELECT s.msg_id FROM suppression s
        LEFT JOIN message m ON m.partition = s.partition AND m.offset_value = s.offset_value
        WHERE m.msg_id IS NULL
        """
    ).fetchall()
    checks.append(
        {
            "name": "suppression_traceable_to_message",
            "ok": not orphan_suppressions,
            "detail": "全部抑制条目保存的分区/位点均对应合法消息"
            if not orphan_suppressions else f"孤儿抑制: {[r['msg_id'] for r in orphan_suppressions]}",
        }
    )

    bad_advance_events = conn.execute(
        """
        SELECT a.partition, a.pseq FROM advance_entry a
        LEFT JOIN event_record e ON e.event_seq = a.event_seq
        WHERE e.kind != 'confirm_success' OR e.event_seq IS NULL
        """
    ).fetchall()
    checks.append(
        {
            "name": "advance_entries_backed_by_confirm_success",
            "ok": not bad_advance_events,
            "detail": "每条位点推进均来自确认成功事件"
            if not bad_advance_events else f"异常推进: {[dict(r) for r in bad_advance_events]}",
        }
    )

    return checks


def collect_report(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    timeline_total: int | None = None,
) -> dict[str, Any]:
    def scalar(sql: str, args: tuple[Any, ...] = ()) -> int:
        return int(conn.execute(sql, args).fetchone()[0])

    rejection_breakdown = [
        dict(row)
        for row in conn.execute(
            "SELECT code, COUNT(*) AS count FROM reject_record GROUP BY code ORDER BY code"
        ).fetchall()
    ]
    suppression_breakdown = [
        dict(row)
        for row in conn.execute(
            "SELECT reason_code, COUNT(*) AS count FROM suppression GROUP BY reason_code ORDER BY reason_code"
        ).fetchall()
    ]
    plan_breakdown = [
        dict(row)
        for row in conn.execute(
            "SELECT status, revoke, COUNT(*) AS count FROM resend_plan GROUP BY status, revoke ORDER BY status, revoke"
        ).fetchall()
    ]
    violations = [
        dict(row)
        for row in conn.execute(
            "SELECT code, severity, partition, event_seq, msg_id, barcode, offset_value, detail "
            "FROM verification_violation ORDER BY severity DESC, event_seq, offset_value"
        ).fetchall()
    ]
    checks = invariant_checks(conn, timeline_total)
    error_violations = [v for v in violations if v["severity"] == "error"]
    warnings = [v for v in violations if v["severity"] == "warning"]
    all_checks_ok = all(bool(check["ok"]) for check in checks)

    return {
        "report": "parcel-scan-kernel-verification",
        "schema_version": config.get("schema_version", 1),
        "input_fingerprint": storage.get_meta(conn, "input_fingerprint"),
        "checkpoint": {
            "checkpoint_gseq": storage.get_meta(conn, "checkpoint_gseq"),
            "checkpoint_logical_time": storage.get_meta(conn, "checkpoint_logical_time"),
            "processed_items": storage.get_meta(conn, "processed_items"),
            "timeline_total": timeline_total,
        },
        "counts": {
            "valid_messages": scalar("SELECT COUNT(*) FROM message"),
            "stream_reject_records": scalar(
                "SELECT COUNT(*) FROM reject_record WHERE code = 'E_STREAM_FORMAT'"
            ),
            "fetch_range_rejects": scalar(
                "SELECT COUNT(*) FROM reject_record WHERE code = 'E_FETCH_RANGE'"
            ),
            "timeline_items": scalar("SELECT COUNT(*) FROM processed_item"),
            "advance_entries": scalar("SELECT COUNT(*) FROM advance_entry"),
            "rollback_records": scalar("SELECT COUNT(*) FROM rollback_record"),
            "suppression_entries": scalar("SELECT COUNT(*) FROM suppression"),
            "visible_barcodes": scalar("SELECT COUNT(*) FROM barcode_state"),
            "resend_plans": scalar("SELECT COUNT(*) FROM resend_plan"),
            "resent_plans": scalar("SELECT COUNT(*) FROM resend_plan WHERE status = 'resent'"),
            "revoked_plans": scalar("SELECT COUNT(*) FROM resend_plan WHERE revoke = 1"),
            "archive_entries": scalar("SELECT COUNT(*) FROM archive_entry"),
            "duplicate_messages": scalar("SELECT COUNT(*) FROM duplicate_delivery"),
            "lost_messages": scalar("SELECT COUNT(*) FROM lost_message"),
            "consumed_marks": scalar("SELECT COUNT(*) FROM consumed_mark"),
            "semantic_violations": len(error_violations),
            "warnings": len(warnings),
        },
        "rejection_breakdown": rejection_breakdown,
        "suppression_breakdown": suppression_breakdown,
        "resend_plan_breakdown": plan_breakdown,
        "invariant_checks": checks,
        "semantic_violations": error_violations,
        "warnings": warnings,
        "status": "violations_found"
        if error_violations or not all_checks_ok
        else "ok",
    }


def finalize(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    receipts: list[dict[str, Any]],
    timeline_total: int,
) -> dict[str, Any]:
    max_logical = int(
        conn.execute("SELECT COALESCE(MAX(logical_time), 0) FROM processed_item").fetchone()[0]
    )
    with conn:
        _build_archive(conn, config)
        _build_resend_plans(conn, config, max_logical)
        warnings = _apply_receipts(conn, receipts)
        _build_delivery_accounts(conn)
        _build_violations(conn, warnings)
    return collect_report(conn, config, timeline_total)


# ---------------------------------------------------------------------------
# Top-level run
# ---------------------------------------------------------------------------


def run_pipeline(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    messages: list[dict[str, Any]],
    rejects: list[dict[str, Any]],
    events: list[dict[str, Any]],
    receipts: list[dict[str, Any]],
    stop_after: int | None = None,
) -> dict[str, Any]:
    persist_inputs(conn, config, messages, rejects, events)
    timeline, _by_partition = build_timeline(messages, events)
    total = len(timeline)

    last_gseq = int(storage.get_meta(conn, "checkpoint_gseq", "0") or 0)
    target = total if stop_after is None else min(int(stop_after), total)
    processed_now = 0

    for item in timeline:
        if int(item["gseq"]) <= last_gseq:
            continue
        if int(item["gseq"]) > target:
            break
        with conn:
            process_item(conn, config, item)
            storage.set_meta(conn, "checkpoint_gseq", item["gseq"])
            storage.set_meta(conn, "checkpoint_logical_time", item["logical_time"])
            storage.set_meta(conn, "processed_items", item["gseq"])
        processed_now += 1

    current_gseq = int(storage.get_meta(conn, "checkpoint_gseq", "0") or 0)
    if stop_after is not None and current_gseq < total:
        return {
            "status": "interrupted",
            "total": total,
            "last_gseq": current_gseq,
            "last_logical_time": storage.get_meta(conn, "checkpoint_logical_time"),
            "processed_now": processed_now,
        }

    report = finalize(conn, config, receipts, total)
    storage.set_meta(conn, "last_status", report["status"])
    conn.commit()
    return {"status": "completed", "total": total, "report": report}


# ---------------------------------------------------------------------------
# Barcode query
# ---------------------------------------------------------------------------


def query_barcode(conn: sqlite3.Connection, barcode: str) -> dict[str, Any]:
    state = conn.execute(
        "SELECT * FROM barcode_state WHERE barcode = ?", (barcode,)
    ).fetchone()
    plans = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM resend_plan WHERE barcode = ? ORDER BY version, plan_id",
            (barcode,),
        ).fetchall()
    ]

    if state is None:
        return {
            "found": False,
            "code": "E_NO_VISIBLE_STATE",
            "barcode": barcode,
            "message": (
                f"包裹 {barcode} 没有经确认裁决的最新可见扫描状态；"
                "可能所有消息均被抑制、命中墓碑或尚未获得成功确认"
            ),
            "resend_plans": plans,
            "pending_resends": [plan for plan in plans if plan["status"] == "pending"],
        }

    message = _message_at(conn, int(state["partition"]), int(state["offset_value"]))
    support_event = conn.execute(
        "SELECT * FROM event_record WHERE event_seq = ?",
        (state["support_event_seq"],),
    ).fetchone()
    advance = conn.execute(
        "SELECT * FROM advance_entry WHERE partition = ? AND pseq = ?",
        (state["partition"], state["support_pseq"]),
    ).fetchone()

    return {
        "found": True,
        "barcode": barcode,
        "visible_state": {
            "version": int(state["version"]),
            "msg_id": state["msg_id"],
            "partition": int(state["partition"]),
            "offset": int(state["offset_value"]),
            "position": f"{state['partition']}:{state['offset_value']}",
            "scan_ts": message["scan_ts"] if message is not None else None,
            "arrival_logical_time": message["arrival_time"] if message is not None else None,
            "adjudication_logical_time": state["logical_time"],
        },
        "basis": {
            "message_id": state["msg_id"],
            "partition": int(state["partition"]),
            "offset": int(state["offset_value"]),
            "position": f"{state['partition']}:{state['offset_value']}",
            "confirm_event_seq": int(state["support_event_seq"]),
            "confirm_pseq": state["support_pseq"],
            "batch_id": state["support_batch_id"],
        },
        "support_confirmation": dict(support_event) if support_event is not None else None,
        "advance_entry": dict(advance) if advance is not None else None,
        "pending_resends": [plan for plan in plans if plan["status"] == "pending"],
        "resend_plans": plans,
    }
