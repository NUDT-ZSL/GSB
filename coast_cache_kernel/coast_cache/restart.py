"""进程重启后的 SQLite 快照恢复与版本序列匹配/丢弃演示。"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from typing import Any

from .kernel import CacheKernel
from .spec import cache_key, event_sequence_hash, parse_cache_key, write_json
from .store import (
    META_CAPACITY,
    META_EVENT_HASH,
    META_TTL,
    EventSequenceMismatch,
    SqliteStore,
)
from .timeline import sorted_events


def read_events_doc(events_path: str) -> tuple[str, list[dict]]:
    with open(events_path, "r", encoding="utf-8") as handle:
        doc = json.load(handle)
    events = doc["events"]
    expected = doc.get("event_sequence_hash") or event_sequence_hash(events)
    return expected, events


def _copy_db_file(src_db: str, dst_db: str) -> None:
    for suffix in ("", "-wal", "-shm"):
        src = src_db + suffix if suffix else src_db
        dst = dst_db + suffix if suffix else dst_db
        if os.path.exists(src):
            shutil.copyfile(src, dst)


def restore_scenario(db_path: str, events_path: str, out_path: str) -> dict[str, Any]:
    """全新进程打开状态库：校验事件序列指纹后按持久化归属恢复缓存。"""
    expected_hash, events = read_events_doc(events_path)
    store = SqliteStore(db_path)
    try:
        actual_hash = store.get_meta(META_EVENT_HASH)
        meta = store.all_meta()
        if actual_hash != expected_hash:
            report = {
                "scenario": "restore",
                "status": "REJECTED_SEQUENCE_MISMATCH",
                "db_path": os.path.abspath(db_path),
                "expected_event_sequence_hash": expected_hash,
                "actual_event_sequence_hash": actual_hash,
                "restored_entry_count": 0,
            }
            write_json(out_path, report)
            return report

        rows = store.list_entry_rows()
        capacity = int(meta.get(META_CAPACITY, "4"))
        ttl = float(meta.get(META_TTL, "240"))
        kernel = CacheKernel(capacity=capacity, ttl_seconds=ttl)
        restored_count = kernel.restore(rows)

        ownership_consistent = all(
            parse_cache_key(row["cache_key"]) == (row["region_code"], row["model_version"])
            for row in rows
        )
        reconstructed_keys_ok = all(
            cache_key(row["region_code"], row["model_version"]) == row["cache_key"]
            for row in rows
        )
        applied_ids = store.list_applied_event_ids()
        expected_ids = [event["event_id"] for event in sorted_events(events)]
        sequence_match = applied_ids == expected_ids

        entries_report = [
            {
                "cache_key": row["cache_key"],
                "key_hash": row["key_hash"],
                "region_code": row["region_code"],
                "model_version": row["model_version"],
                "level": row["level"],
                "entry_seq": row["entry_seq"],
                "hit_count": row["hit_count"],
                "last_access_at": row["last_access_at"],
                "last_hit_at": row["last_hit_at"],
                "first_terminal_id": row["first_terminal_id"],
            }
            for row in sorted(rows, key=lambda item: (item["region_code"], item["model_version"]))
        ]
        ownership_by_version: dict[str, int] = {}
        for row in rows:
            ownership_by_version[row["model_version"]] = (
                ownership_by_version.get(row["model_version"], 0) + 1
            )

        report = {
            "scenario": "restore",
            "status": "RESTORED",
            "db_path": os.path.abspath(db_path),
            "event_sequence_hash": expected_hash,
            "restored_entry_count": restored_count,
            "ownership_consistent": ownership_consistent and reconstructed_keys_ok,
            "applied_event_sequence_match": sequence_match,
            "applied_event_ids": applied_ids,
            "ownership_count_by_model_version": dict(sorted(ownership_by_version.items())),
            "restored_entries": entries_report,
        }
        write_json(out_path, report)
        return report
    finally:
        store.close()


def mismatch_scenario(
    db_path: str, events_path: str, copy_path: str, out_path: str
) -> dict[str, Any]:
    """模拟整份缓存快照被另一条版本序列替换：校验失败并丢弃旧归属记录。"""
    expected_hash, _events = read_events_doc(events_path)
    if os.path.exists(copy_path):
        for suffix in ("", "-wal", "-shm"):
            path = copy_path + suffix if suffix else copy_path
            if os.path.exists(path):
                os.remove(path)
    _copy_db_file(db_path, copy_path)

    foreign_hash = "sha256:" + hashlib.sha256(b"foreign-version-sequence-snapshot").hexdigest()
    store = SqliteStore(copy_path)
    try:
        entries_before = store.count_entries()
        store.overwrite_event_hash_for_demo(foreign_hash)
        mismatch_info: dict[str, Any] | None = None
        try:
            store.verify_event_sequence(expected_hash)
        except EventSequenceMismatch as exc:
            mismatch_info = {"expected": exc.expected, "actual": exc.actual}

        discarded = 0
        remaining = store.count_entries()
        if mismatch_info is not None:
            discarded = store.discard_ownership_records()
            remaining = store.count_entries()

        report = {
            "scenario": "snapshot_replaced_mismatch",
            "status": "DISCARDED_OLD_OWNERSHIP" if mismatch_info is not None else "UNEXPECTED_MATCH",
            "source_db": os.path.abspath(db_path),
            "foreign_snapshot_db": os.path.abspath(copy_path),
            "expected_event_sequence_hash": expected_hash,
            "tampered_event_sequence_hash": foreign_hash,
            "mismatch_detected": mismatch_info is not None,
            "mismatch_detail": mismatch_info,
            "ownership_entries_before_discard": entries_before,
            "discarded_ownership_entries": discarded,
            "remaining_entries_after_discard": remaining,
            "note": "快照事件序列与当前版本事件序列不匹配，恢复被拒绝并丢弃整份旧归属记录",
        }
        write_json(out_path, report)
        return report
    finally:
        store.close()
