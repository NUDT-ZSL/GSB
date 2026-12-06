"""SQLite 回取账目：命中块、块内偏移、来源区间、裁决记录与解码账目。

同一 query_id 重复回取时，子表在事务内整体替换为确定性内容，
因此账目快照（不含执行时间戳/执行次数）与首次完全一致。
"""
from __future__ import annotations
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .model import canonical_json

SCHEMA = """
CREATE TABLE IF NOT EXISTS query_runs (
    query_id TEXT PRIMARY KEY,
    station TEXT NOT NULL,
    channel TEXT NOT NULL,
    scenario TEXT,
    start_time TEXT,
    end_time TEXT,
    idx_start INTEGER NOT NULL,
    idx_end INTEGER NOT NULL,
    fragment_samples INTEGER NOT NULL,
    valid_samples INTEGER NOT NULL,
    repaired_samples INTEGER NOT NULL,
    gap_samples INTEGER NOT NULL,
    fragment_sha256 TEXT,
    blocks_hit INTEGER NOT NULL,
    blocks_read INTEGER NOT NULL,
    total_compressed_bytes INTEGER NOT NULL,
    total_raw_bytes INTEGER NOT NULL,
    window_raw_bytes INTEGER NOT NULL,
    repair_assist_blocks INTEGER NOT NULL DEFAULT 0,
    repair_extra_blocks INTEGER NOT NULL DEFAULT 0,
    repair_extra_bytes INTEGER NOT NULL DEFAULT 0,
    credibility_status TEXT,
    account_json TEXT,
    execution_count INTEGER NOT NULL DEFAULT 1,
    first_run_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS block_hits (
    query_id TEXT NOT NULL,
    hit_order INTEGER NOT NULL,
    block_id TEXT NOT NULL,
    station TEXT,
    channel TEXT,
    block_index INTEGER,
    seq_start INTEGER,
    seq_end INTEGER,
    offset_start INTEGER,
    decode_count INTEGER,
    block_raw_bytes INTEGER,
    block_payload_bytes INTEGER,
    codec TEXT,
    width INTEGER,
    digest_status TEXT,
    payload_sha_expected TEXT,
    payload_sha_actual TEXT,
    content_sha_expected TEXT,
    content_sha_actual TEXT,
    used_for_repair INTEGER NOT NULL DEFAULT 0,
    repair_slice_samples INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (query_id, block_id)
);

CREATE TABLE IF NOT EXISTS provenance_intervals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    interval_order INTEGER NOT NULL,
    seq_start INTEGER NOT NULL,
    seq_end INTEGER NOT NULL,
    kind TEXT NOT NULL,
    source_block_id TEXT,
    source_offset_start INTEGER,
    source_offset_end INTEGER,
    valid INTEGER NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS adjudications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    adjudication_order INTEGER NOT NULL,
    kind TEXT NOT NULL,
    seq_start INTEGER,
    seq_end INTEGER,
    winner_block_id TEXT,
    loser_block_ids TEXT,
    fault_block_id TEXT,
    source_block_id TEXT,
    rule TEXT,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS decode_account (
    query_id TEXT PRIMARY KEY,
    hit_blocks INTEGER,
    blocks_read INTEGER,
    blocks_missing INTEGER,
    hit_compressed_bytes INTEGER,
    hit_raw_bytes INTEGER,
    planned_slice_raw_bytes INTEGER,
    window_raw_bytes INTEGER,
    repair_assist_blocks INTEGER,
    repair_assist_compressed_bytes INTEGER,
    repair_extra_blocks INTEGER,
    repair_extra_compressed_bytes INTEGER,
    total_decoded_compressed_bytes INTEGER,
    total_decoded_raw_bytes INTEGER,
    query_block_compression_ratio REAL,
    baseline_archive_compressed_bytes INTEGER,
    baseline_archive_raw_bytes INTEGER,
    baseline_channel_compressed_bytes INTEGER,
    baseline_channel_raw_bytes INTEGER,
    savings_vs_archive_bytes INTEGER,
    savings_vs_archive_pct REAL,
    savings_vs_channel_bytes INTEGER,
    savings_vs_channel_pct REAL,
    account_json TEXT
);

CREATE TABLE IF NOT EXISTS execution_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    action TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_block_hits_query ON block_hits(query_id);
CREATE INDEX IF NOT EXISTS idx_provenance_query ON provenance_intervals(query_id, interval_order);
CREATE INDEX IF NOT EXISTS idx_adjudications_query ON adjudications(query_id, adjudication_order);
CREATE INDEX IF NOT EXISTS idx_exec_log_query ON execution_log(query_id);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Ledger:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def upsert_result(self, result: dict[str, Any], *, action: str = "query") -> None:
        """把一次完整回取结果写入/替换该 query_id 的账目。"""
        qid = str(result["query_id"])
        request = result["request"]
        conversion = result["index_conversion"]
        fragment = result["fragment"]
        credibility = result["credibility"]
        account = result["account"]
        hits = result["hit_blocks"]
        intervals = result["provenance_intervals"]
        adjudications = result.get("adjudications", [])

        with self.conn:  # 事务
            row = self.conn.execute(
                "SELECT execution_count, first_run_at FROM query_runs WHERE query_id=?",
                (qid,),
            ).fetchone()
            now = _utc_now_iso()
            execution_count = int(row["execution_count"]) + 1 if row else 1
            first_run_at = row["first_run_at"] if row else now

            self.conn.execute("DELETE FROM block_hits WHERE query_id=?", (qid,))
            self.conn.execute("DELETE FROM provenance_intervals WHERE query_id=?", (qid,))
            self.conn.execute("DELETE FROM adjudications WHERE query_id=?", (qid,))
            self.conn.execute("DELETE FROM decode_account WHERE query_id=?", (qid,))

            self.conn.execute(
                """
                INSERT INTO query_runs (
                    query_id, station, channel, scenario, start_time, end_time,
                    idx_start, idx_end, fragment_samples, valid_samples,
                    repaired_samples, gap_samples, fragment_sha256,
                    blocks_hit, blocks_read, total_compressed_bytes, total_raw_bytes,
                    window_raw_bytes, repair_assist_blocks, repair_extra_blocks,
                    repair_extra_bytes, credibility_status, account_json,
                    execution_count, first_run_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(query_id) DO UPDATE SET
                    station=excluded.station, channel=excluded.channel,
                    scenario=excluded.scenario, start_time=excluded.start_time,
                    end_time=excluded.end_time, idx_start=excluded.idx_start,
                    idx_end=excluded.idx_end, fragment_samples=excluded.fragment_samples,
                    valid_samples=excluded.valid_samples,
                    repaired_samples=excluded.repaired_samples,
                    gap_samples=excluded.gap_samples,
                    fragment_sha256=excluded.fragment_sha256,
                    blocks_hit=excluded.blocks_hit, blocks_read=excluded.blocks_read,
                    total_compressed_bytes=excluded.total_compressed_bytes,
                    total_raw_bytes=excluded.total_raw_bytes,
                    window_raw_bytes=excluded.window_raw_bytes,
                    repair_assist_blocks=excluded.repair_assist_blocks,
                    repair_extra_blocks=excluded.repair_extra_blocks,
                    repair_extra_bytes=excluded.repair_extra_bytes,
                    credibility_status=excluded.credibility_status,
                    account_json=excluded.account_json,
                    execution_count=excluded.execution_count,
                    updated_at=excluded.updated_at
                """,
                (
                    qid, request["station"], request["channel"], result.get("scenario"),
                    request["start_time"], request["end_time"],
                    conversion["idx_start"], conversion["idx_end"],
                    fragment["sample_count"], fragment["valid_count"],
                    fragment["repaired_count"], fragment["gap_count"],
                    fragment["sha256"],
                    account["hit_blocks"], account["blocks_read"],
                    account["total_decoded_compressed_bytes"],
                    account["total_decoded_raw_bytes"],
                    account["window_raw_bytes"],
                    account["repair_assist_blocks"],
                    account["repair_extra_blocks"],
                    account["repair_extra_compressed_bytes"],
                    credibility["status"],
                    canonical_json(result),
                    execution_count, first_run_at, now,
                ),
            )

            for hit in hits:
                decode = hit.get("decode", {})
                self.conn.execute(
                    """
                    INSERT INTO block_hits (
                        query_id, hit_order, block_id, station, channel, block_index,
                        seq_start, seq_end, offset_start, decode_count,
                        block_raw_bytes, block_payload_bytes, codec, width,
                        digest_status, payload_sha_expected, payload_sha_actual,
                        content_sha_expected, content_sha_actual,
                        used_for_repair, repair_slice_samples
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        qid, hit["hit_order"], hit["block_id"], hit["station"],
                        hit["channel"], hit["block_index"], hit["seq_start"],
                        hit["seq_end"], hit["offset_start"], hit["decode_count"],
                        hit["raw_bytes"], hit["payload_bytes"], hit["codec"],
                        hit.get("width"), decode.get("status"),
                        decode.get("payload_sha_expected"),
                        decode.get("payload_sha_actual"),
                        decode.get("content_sha_expected"),
                        decode.get("content_sha_actual"),
                        1 if hit.get("used_for_repair") else 0,
                        int(hit.get("repair_slice_samples", 0)),
                    ),
                )

            for interval in intervals:
                self.conn.execute(
                    """
                    INSERT INTO provenance_intervals (
                        query_id, interval_order, seq_start, seq_end, kind,
                        source_block_id, source_offset_start, source_offset_end,
                        valid, note
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        qid, interval["interval_order"], interval["seq_start"],
                        interval["seq_end"], interval["kind"],
                        interval.get("source_block_id"),
                        interval.get("source_offset_start"),
                        interval.get("source_offset_end"),
                        1 if interval.get("valid") else 0,
                        interval.get("note", ""),
                    ),
                )

            for order, adj in enumerate(adjudications):
                self.conn.execute(
                    """
                    INSERT INTO adjudications (
                        query_id, adjudication_order, kind, seq_start, seq_end,
                        winner_block_id, loser_block_ids, fault_block_id,
                        source_block_id, rule, detail
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        qid, order, adj["kind"], adj.get("seq_start"),
                        adj.get("seq_end"), adj.get("winner_block_id"),
                        json.dumps(adj.get("loser_block_ids", []), ensure_ascii=False),
                        adj.get("fault_block_id"), adj.get("source_block_id"),
                        adj.get("rule", ""), adj.get("detail", ""),
                    ),
                )

            acc = account
            baseline = result.get("baseline_comparison", {}) or {}
            self.conn.execute(
                """
                INSERT INTO decode_account (
                    query_id, hit_blocks, blocks_read, blocks_missing,
                    hit_compressed_bytes, hit_raw_bytes, planned_slice_raw_bytes,
                    window_raw_bytes, repair_assist_blocks,
                    repair_assist_compressed_bytes, repair_extra_blocks,
                    repair_extra_compressed_bytes, total_decoded_compressed_bytes,
                    total_decoded_raw_bytes, query_block_compression_ratio,
                    baseline_archive_compressed_bytes, baseline_archive_raw_bytes,
                    baseline_channel_compressed_bytes, baseline_channel_raw_bytes,
                    savings_vs_archive_bytes, savings_vs_archive_pct,
                    savings_vs_channel_bytes, savings_vs_channel_pct, account_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    qid, acc["hit_blocks"], acc["blocks_read"], acc["blocks_missing"],
                    acc["hit_compressed_bytes"], acc["hit_raw_bytes"],
                    acc["planned_slice_raw_bytes"], acc["window_raw_bytes"],
                    acc["repair_assist_blocks"], acc["repair_assist_compressed_bytes"],
                    acc["repair_extra_blocks"], acc["repair_extra_compressed_bytes"],
                    acc["total_decoded_compressed_bytes"],
                    acc["total_decoded_raw_bytes"],
                    acc.get("query_block_compression_ratio"),
                    baseline.get("baseline_archive_compressed_bytes"),
                    baseline.get("baseline_archive_raw_bytes"),
                    baseline.get("baseline_channel_compressed_bytes"),
                    baseline.get("baseline_channel_raw_bytes"),
                    baseline.get("savings_vs_archive_bytes"),
                    baseline.get("savings_vs_archive_pct"),
                    baseline.get("savings_vs_channel_bytes"),
                    baseline.get("savings_vs_channel_pct"),
                    canonical_json(acc),
                ),
            )

            self.conn.execute(
                "INSERT INTO execution_log (query_id, executed_at, action) VALUES (?,?,?)",
                (qid, now, action),
            )

    def list_queries(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT query_id, station, channel, scenario, idx_start, idx_end,
                   fragment_samples, valid_samples, gap_samples,
                   blocks_hit, total_compressed_bytes, credibility_status,
                   execution_count, updated_at
            FROM query_runs ORDER BY query_id
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def get_snapshot(self, query_id: str) -> dict[str, Any] | None:
        run = self.conn.execute(
            "SELECT * FROM query_runs WHERE query_id=?", (query_id,)
        ).fetchone()
        if run is None:
            return None
        hits = [
            dict(row)
            for row in self.conn.execute(
                "SELECT * FROM block_hits WHERE query_id=? ORDER BY hit_order", (query_id,)
            )
        ]
        intervals = [
            dict(row)
            for row in self.conn.execute(
                "SELECT * FROM provenance_intervals WHERE query_id=? ORDER BY interval_order",
                (query_id,),
            )
        ]
        adjudications = [
            dict(row)
            for row in self.conn.execute(
                "SELECT * FROM adjudications WHERE query_id=? ORDER BY adjudication_order",
                (query_id,),
            )
        ]
        account_row = self.conn.execute(
            "SELECT * FROM decode_account WHERE query_id=?", (query_id,)
        ).fetchone()
        return {
            "run": dict(run),
            "block_hits": hits,
            "provenance_intervals": intervals,
            "adjudications": adjudications,
            "decode_account": dict(account_row) if account_row else None,
        }

    def account_signature(self, query_id: str) -> str:
        """确定性账目签名：只比较业务行，不含执行时间/次数。"""
        snapshot = self.get_snapshot(query_id)
        if snapshot is None:
            return ""
        return canonical_json(
            {
                "run": {
                    k: snapshot["run"][k]
                    for k in (
                        "query_id", "station", "channel", "scenario", "start_time",
                        "end_time", "idx_start", "idx_end", "fragment_samples",
                        "valid_samples", "repaired_samples", "gap_samples",
                        "fragment_sha256", "blocks_hit", "blocks_read",
                        "total_compressed_bytes", "total_raw_bytes",
                        "window_raw_bytes", "repair_assist_blocks",
                        "repair_extra_blocks", "repair_extra_bytes",
                        "credibility_status",
                    )
                },
                "hits": [
                    {k: h[k] for k in (
                        "hit_order", "block_id", "block_index", "seq_start", "seq_end",
                        "offset_start", "decode_count", "block_raw_bytes",
                        "block_payload_bytes", "codec", "digest_status",
                        "payload_sha_expected", "payload_sha_actual",
                        "content_sha_expected", "content_sha_actual",
                        "used_for_repair", "repair_slice_samples",
                    )}
                    for h in snapshot["block_hits"]
                ],
                "intervals": [
                    {k: i[k] for k in (
                        "interval_order", "seq_start", "seq_end", "kind",
                        "source_block_id", "source_offset_start",
                        "source_offset_end", "valid", "note",
                    )}
                    for i in snapshot["provenance_intervals"]
                ],
                "adjudications": [
                    {k: a[k] for k in (
                        "adjudication_order", "kind", "seq_start", "seq_end",
                        "winner_block_id", "loser_block_ids", "fault_block_id",
                        "source_block_id", "rule", "detail",
                    )}
                    for a in snapshot["adjudications"]
                ],
                "account": (
                    {k: v for k, v in snapshot["decode_account"].items() if k != "account_json"}
                    if snapshot["decode_account"] else None
                ),
            }
        )
