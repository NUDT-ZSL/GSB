"""Export ledger tables to machine-readable JSON and CSV artifacts."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

from . import storage

EXPORT_SPECS: list[tuple[str, str, str]] = [
    (
        "reject_list",
        "SELECT dedup_key, code, source, source_file, line_no, partition, batch_id, "
        "offset_value, start_offset, end_offset, reason FROM reject_record "
        "ORDER BY code, source_file, line_no",
        "拒收清单（E_STREAM_FORMAT 流格式 + E_FETCH_RANGE 拉取越界）",
    ),
    (
        "advance_sequence",
        "SELECT partition, pseq, gseq, logical_time, event_seq, consumer, batch_id, "
        "start_offset, end_offset, from_offset, to_offset FROM advance_entry "
        "ORDER BY partition, pseq",
        "逐分区已确认位点推进序列",
    ),
    (
        "rollback_records",
        "SELECT partition, pseq, gseq, logical_time, event_seq, consumer, reason, "
        "before_offset, after_offset FROM rollback_record ORDER BY partition, pseq",
        "重平衡位点回退记录（含回退前/后位点与原因）",
    ),
    (
        "suppression_list",
        "SELECT partition, pseq, logical_time, event_seq, batch_id, offset_value, "
        "msg_id, barcode, version, reason_code, reason FROM suppression "
        "ORDER BY partition, pseq, offset_value",
        "抑制清单（old_version / duplicate_version / tombstone_hit）",
    ),
    (
        "visible_state",
        "SELECT s.barcode, s.version, s.msg_id, s.partition, s.offset_value, "
        "s.support_event_seq, s.support_pseq, s.support_batch_id, s.logical_time, "
        "m.scan_ts FROM barcode_state s "
        "LEFT JOIN message m ON m.partition = s.partition AND m.offset_value = s.offset_value "
        "ORDER BY s.barcode",
        "每个包裹条码的最新可见扫描状态与支撑确认",
    ),
    (
        "resend_plan",
        "SELECT plan_id, barcode, version, msg_id, partition, target_offset, "
        "reason_code, reason, status, revoke, created_logical_time FROM resend_plan "
        "ORDER BY partition, target_offset, barcode",
        "补发计划与回执状态（success=已补发；failed/timeout=保留并置撤销标记）",
    ),
    (
        "archive_list",
        "SELECT partition, offset_value, msg_id, barcode, version, scan_ts, "
        "reason_code, reason FROM archive_entry ORDER BY partition, offset_value",
        "保留窗口外消息归档清单",
    ),
    (
        "duplicate_delivery",
        "SELECT partition, msg_id, barcode, offset_value, version, accept_count, "
        "sources_json, source_detail_json, trail_json FROM duplicate_delivery "
        "ORDER BY partition, accept_count DESC, msg_id",
        "重复投递清单与确认丢失/重平衡归因",
    ),
    (
        "lost_messages",
        "SELECT partition, msg_id, barcode, offset_value, version, scan_ts, reason "
        "FROM lost_message ORDER BY partition, offset_value",
        "裁决接纳次数为零的丢失消息",
    ),
    (
        "verification_violations",
        "SELECT dedup_key, code, severity, partition, event_seq, msg_id, barcode, "
        "offset_value, detail FROM verification_violation "
        "ORDER BY severity DESC, event_seq, offset_value",
        "核验报告中的语义违规与警告条目",
    ),
]


def _rows(conn: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(sql).fetchall()]


def write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def export_all(conn: sqlite3.Connection, output_dir: str | Path) -> list[Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for name, sql, _description in EXPORT_SPECS:
        rows = _rows(conn, sql)
        json_path = out / f"{name}.json"
        csv_path = out / f"{name}.csv"
        write_json(json_path, rows)
        write_csv(csv_path, rows)
        written.extend([json_path, csv_path])

    snapshot_path = out / "accounts_snapshot.json"
    write_json(snapshot_path, storage.canonical_snapshot(conn))
    written.append(snapshot_path)
    return written


def write_verification_report(output_dir: str | Path, report: dict[str, Any]) -> Path:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "verification_report.json"
    write_json(path, report)
    return path
