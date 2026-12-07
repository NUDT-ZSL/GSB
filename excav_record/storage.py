"""SQLite persistence for snapshots, merge/dedup/clip logs and review lists.

The database is a single local file (stdlib ``sqlite3``, no service).  Every
processing run writes an immutable-versioned ``snapshots`` row; child tables
are keyed by ``snapshot_id`` so results from different pipeline versions or
batches never overwrite each other.  Re-running the same batch/version/config
is idempotent (child rows are replaced inside one transaction).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import PIPELINE_VERSION, SCHEMA_VERSION

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id      TEXT PRIMARY KEY,
    batch_id         TEXT NOT NULL,
    batch_kind       TEXT,
    seed             INTEGER,
    title            TEXT,
    pipeline_version TEXT NOT NULL,
    schema_version   TEXT NOT NULL,
    config_hash      TEXT NOT NULL,
    audio_sha256     TEXT,
    truth_sha256     TEXT,
    n_samples        INTEGER,
    duration_sec     REAL,
    processed_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    snapshot_id       TEXT NOT NULL,
    seg_id            INTEGER NOT NULL,
    start_sample      INTEGER,
    end_sample        INTEGER,
    start_ms          REAL,
    end_ms            REAL,
    duration_ms       REAL,
    frame_start       INTEGER,
    frame_end         INTEGER,
    n_frames          INTEGER,
    mean_energy_db    REAL,
    mean_zcr          REAL,
    noise_floor_db    REAL,
    snr_db            REAL,
    flatness          REAL,
    confidence        REAL,
    decode_score      REAL,
    decode_margin     REAL,
    f0_hz             REAL,
    speaker_guess     TEXT,
    needs_review      INTEGER,
    transcript_text   TEXT,
    candidate_text    TEXT,
    alternative_text  TEXT,
    char_count        INTEGER,
    PRIMARY KEY (snapshot_id, seg_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS sentences (
    snapshot_id          TEXT NOT NULL,
    sentence_id          TEXT NOT NULL,
    paragraph_id         TEXT,
    seg_id               INTEGER NOT NULL,
    sent_index_in_seg    INTEGER,
    text                 TEXT,
    start_sample         INTEGER,
    end_sample           INTEGER,
    start_ms             INTEGER,
    end_ms               INTEGER,
    raw_start_sample     INTEGER,
    raw_end_sample       INTEGER,
    clip_start_samples   INTEGER,
    clip_end_samples     INTEGER,
    clip_samples         INTEGER,
    clip_ms              REAL,
    ms_snap_adjust_ms    INTEGER,
    char_count           INTEGER,
    decode_min_margin    REAL,
    alternative_text     TEXT,
    PRIMARY KEY (snapshot_id, sentence_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS merge_log (
    log_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id           TEXT NOT NULL,
    event_seq             INTEGER,
    event_kind            TEXT NOT NULL,
    accepted              INTEGER,
    seg_id_a              INTEGER,
    seg_id_b              INTEGER,
    sentence_id           TEXT,
    kept_sentence_id      TEXT,
    kept_seg_id           INTEGER,
    deleted_seg_id        INTEGER,
    gap_samples           INTEGER,
    gap_ms                REAL,
    similarity            REAL,
    sim_threshold         REAL,
    gap_threshold_samples INTEGER,
    gap_threshold_ms      REAL,
    clip_samples          INTEGER,
    clip_ms               REAL,
    kept_text             TEXT,
    deleted_text          TEXT,
    reason                TEXT,
    payload_json          TEXT,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS review_items (
    review_id         TEXT NOT NULL,
    snapshot_id       TEXT NOT NULL,
    batch_id          TEXT NOT NULL,
    seg_id            INTEGER,
    sentence_id       TEXT,
    start_sample      INTEGER,
    end_sample        INTEGER,
    start_ms          REAL,
    end_ms            REAL,
    trigger_reason    TEXT NOT NULL,
    confidence        REAL,
    snr_db            REAL,
    flatness          REAL,
    decode_margin     REAL,
    candidate_text    TEXT,
    alternative_text  TEXT,
    suggested_check   TEXT,
    detail_json       TEXT,
    PRIMARY KEY (snapshot_id, review_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE INDEX IF NOT EXISTS idx_merge_snapshot_seg
    ON merge_log(snapshot_id, seg_id_a, seg_id_b);
CREATE INDEX IF NOT EXISTS idx_merge_snapshot_sentence
    ON merge_log(snapshot_id, sentence_id, kept_sentence_id);
CREATE INDEX IF NOT EXISTS idx_review_snapshot_seg
    ON review_items(snapshot_id, seg_id);
CREATE INDEX IF NOT EXISTS idx_sentences_snapshot_seg
    ON sentences(snapshot_id, seg_id);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA_SQL)
    return conn


def snapshot_id_for(
    batch_id: str, pipeline_version: str, config_hash: str, audio_sha: str
) -> str:
    return (
        f"snap_{batch_id}_{pipeline_version}_"
        f"{config_hash}_{audio_sha[:12]}"
    )


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def persist_result(
    conn: sqlite3.Connection,
    result: dict[str, Any],
    *,
    audio_sha256: str,
    truth_sha256: str | None = None,
    seed: int | None = None,
    batch_kind: str | None = None,
    title: str | None = None,
    pipeline_version: str = PIPELINE_VERSION,
    processed_at: str | None = None,
) -> str:
    """Replace all rows for a deterministic snapshot and return its id."""
    batch_id = result["batch_id"]
    config_hash = result["config_hash"]
    snapshot_id = snapshot_id_for(
        batch_id, pipeline_version, config_hash, audio_sha256
    )
    processed_at = processed_at or _now()

    with conn:
        conn.execute("DELETE FROM merge_log WHERE snapshot_id = ?", (snapshot_id,))
        conn.execute("DELETE FROM review_items WHERE snapshot_id = ?", (snapshot_id,))
        conn.execute("DELETE FROM sentences WHERE snapshot_id = ?", (snapshot_id,))
        conn.execute("DELETE FROM segments WHERE snapshot_id = ?", (snapshot_id,))
        conn.execute("DELETE FROM snapshots WHERE snapshot_id = ?", (snapshot_id,))

        conn.execute(
            """
            INSERT INTO snapshots (
                snapshot_id, batch_id, batch_kind, seed, title,
                pipeline_version, schema_version, config_hash,
                audio_sha256, truth_sha256, n_samples, duration_sec, processed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_id,
                batch_id,
                batch_kind or result.get("batch_kind"),
                seed if seed is not None else result.get("seed"),
                title or result.get("title"),
                pipeline_version,
                SCHEMA_VERSION,
                config_hash,
                audio_sha256,
                truth_sha256,
                result.get("n_samples"),
                result.get("duration_sec"),
                processed_at,
            ),
        )

        for seg in result.get("segments", []):
            conn.execute(
                """
                INSERT INTO segments (
                    snapshot_id, seg_id, start_sample, end_sample, start_ms, end_ms,
                    duration_ms, frame_start, frame_end, n_frames, mean_energy_db,
                    mean_zcr, noise_floor_db, snr_db, flatness, confidence,
                    decode_score, decode_margin, f0_hz, speaker_guess, needs_review,
                    transcript_text, candidate_text, alternative_text, char_count
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    snapshot_id, seg["seg_id"], seg["start_sample"], seg["end_sample"],
                    seg.get("start_ms"), seg.get("end_ms"), seg.get("duration_ms"),
                    seg.get("frame_start"), seg.get("frame_end"), seg.get("n_frames"),
                    seg.get("mean_energy_db"), seg.get("mean_zcr"),
                    seg.get("noise_floor_db"), seg.get("snr_db"), seg.get("flatness"),
                    seg.get("confidence"), seg.get("decode_mean_score"),
                    seg.get("decode_mean_margin"), seg.get("f0_hz"),
                    seg.get("speaker_guess"), int(bool(seg.get("needs_review"))),
                    seg.get("transcript_text"), seg.get("candidate_text"),
                    seg.get("alternative_text"), seg.get("char_count"),
                ),
            )

        for sent in result.get("sentences", []):
            conn.execute(
                """
                INSERT INTO sentences (
                    snapshot_id, sentence_id, paragraph_id, seg_id,
                    sent_index_in_seg, text, start_sample, end_sample, start_ms,
                    end_ms, raw_start_sample, raw_end_sample, clip_start_samples,
                    clip_end_samples, clip_samples, clip_ms, ms_snap_adjust_ms,
                    char_count, decode_min_margin, alternative_text
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    snapshot_id, sent["sentence_id"], sent.get("paragraph_id"),
                    sent["seg_id"], sent.get("sent_index_in_seg"), sent["text"],
                    sent["start_sample"], sent["end_sample"], sent["start_ms"],
                    sent["end_ms"], sent.get("raw_start_sample"),
                    sent.get("raw_end_sample"), sent.get("clip_start_samples", 0),
                    sent.get("clip_end_samples", 0), sent.get("clip_samples", 0),
                    sent.get("clip_ms", 0.0), sent.get("ms_snap_adjust_ms", 0),
                    sent.get("char_count"), sent.get("decode_min_margin"),
                    sent.get("alternative_text"),
                ),
            )

        for event in result.get("merge_log", []):
            payload = {
                k: v for k, v in event.items()
                if k
                not in {
                    "event_seq", "event_kind", "accepted", "seg_id_a", "seg_id_b",
                    "sentence_id", "kept_sentence_id", "kept_seg_id",
                    "deleted_seg_id", "gap_samples", "gap_ms", "similarity",
                    "sim_threshold", "gap_threshold_samples", "gap_threshold_ms",
                    "clip_samples", "clip_ms", "kept_text", "deleted_text", "reason",
                }
            }
            conn.execute(
                """
                INSERT INTO merge_log (
                    snapshot_id, event_seq, event_kind, accepted, seg_id_a, seg_id_b,
                    sentence_id, kept_sentence_id, kept_seg_id, deleted_seg_id,
                    gap_samples, gap_ms, similarity, sim_threshold,
                    gap_threshold_samples, gap_threshold_ms, clip_samples, clip_ms,
                    kept_text, deleted_text, reason, payload_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    snapshot_id, event.get("event_seq"), event["event_kind"],
                    int(bool(event.get("accepted", True))),
                    event.get("seg_id_a"), event.get("seg_id_b"),
                    event.get("sentence_id"), event.get("kept_sentence_id"),
                    event.get("kept_seg_id"), event.get("deleted_seg_id"),
                    event.get("gap_samples"), event.get("gap_ms"),
                    event.get("similarity"), event.get("sim_threshold"),
                    event.get("gap_threshold_samples"), event.get("gap_threshold_ms"),
                    event.get("clip_samples"), event.get("clip_ms"),
                    event.get("kept_text"), event.get("deleted_text"),
                    event.get("reason"), json.dumps(payload, ensure_ascii=False,
                                                    default=str),
                ),
            )

        for item in result.get("review_items", []):
            detail = item.get("detail", {})
            conn.execute(
                """
                INSERT INTO review_items (
                    review_id, snapshot_id, batch_id, seg_id, sentence_id,
                    start_sample, end_sample, start_ms, end_ms, trigger_reason,
                    confidence, snr_db, flatness, decode_margin, candidate_text,
                    alternative_text, suggested_check, detail_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item["review_id"], snapshot_id, item["batch_id"],
                    item.get("seg_id"), item.get("sentence_id"),
                    item.get("start_sample"), item.get("end_sample"),
                    item.get("start_ms"), item.get("end_ms"),
                    item["trigger_reason"], item.get("confidence"),
                    item.get("snr_db"), item.get("flatness"),
                    item.get("decode_margin"), item.get("candidate_text"),
                    item.get("alternative_text"), item.get("suggested_check"),
                    json.dumps(detail, ensure_ascii=False, default=str),
                ),
            )
    return snapshot_id


def list_snapshots(
    conn: sqlite3.Connection, batch_id: str | None = None
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM snapshots"
    params: list[Any] = []
    if batch_id:
        sql += " WHERE batch_id = ?"
        params.append(batch_id)
    sql += " ORDER BY batch_id, pipeline_version, processed_at"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def resolve_snapshot(
    conn: sqlite3.Connection,
    batch_id: str | None = None,
    snapshot_id: str | None = None,
    pipeline_version: str | None = None,
) -> dict[str, Any]:
    if snapshot_id:
        row = conn.execute(
            "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown snapshot_id: {snapshot_id}")
        return dict(row)
    sql = "SELECT * FROM snapshots WHERE 1=1"
    params: list[Any] = []
    if batch_id:
        sql += " AND batch_id = ?"
        params.append(batch_id)
    if pipeline_version:
        sql += " AND pipeline_version = ?"
        params.append(pipeline_version)
    sql += " ORDER BY processed_at DESC LIMIT 1"
    row = conn.execute(sql, params).fetchone()
    if row is None:
        raise KeyError(f"no snapshot for batch={batch_id} version={pipeline_version}")
    return dict(row)


def query_merge_log(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str | None = None,
    batch_id: str | None = None,
    seg_id: int | None = None,
    sentence_id: str | None = None,
    event_kind: str | None = None,
) -> list[dict[str, Any]]:
    snap = resolve_snapshot(conn, batch_id=batch_id, snapshot_id=snapshot_id)
    sql = "SELECT * FROM merge_log WHERE snapshot_id = ?"
    params: list[Any] = [snap["snapshot_id"]]
    if seg_id is not None:
        sql += " AND (seg_id_a = ? OR seg_id_b = ? OR kept_seg_id = ? OR deleted_seg_id = ?)"
        params.extend([seg_id, seg_id, seg_id, seg_id])
    if sentence_id is not None:
        sql += " AND (sentence_id = ? OR kept_sentence_id = ?)"
        params.extend([sentence_id, sentence_id])
    if event_kind:
        sql += " AND event_kind = ?"
        params.append(event_kind)
    sql += " ORDER BY event_seq, log_id"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def query_review_items(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str | None = None,
    batch_id: str | None = None,
    seg_id: int | None = None,
    sentence_id: str | None = None,
) -> list[dict[str, Any]]:
    snap = resolve_snapshot(conn, batch_id=batch_id, snapshot_id=snapshot_id)
    sql = "SELECT * FROM review_items WHERE snapshot_id = ?"
    params: list[Any] = [snap["snapshot_id"]]
    if seg_id is not None:
        sql += " AND seg_id = ?"
        params.append(seg_id)
    if sentence_id is not None:
        sql += " AND sentence_id = ?"
        params.append(sentence_id)
    sql += " ORDER BY review_id"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def query_segments(
    conn: sqlite3.Connection,
    *,
    snapshot_id: str | None = None,
    batch_id: str | None = None,
    seg_id: int | None = None,
) -> list[dict[str, Any]]:
    snap = resolve_snapshot(conn, batch_id=batch_id, snapshot_id=snapshot_id)
    sql = "SELECT * FROM segments WHERE snapshot_id = ?"
    params: list[Any] = [snap["snapshot_id"]]
    if seg_id is not None:
        sql += " AND seg_id = ?"
        params.append(seg_id)
    sql += " ORDER BY seg_id"
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


def version_change_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT batch_id, COUNT(DISTINCT pipeline_version) AS version_count,
               GROUP_CONCAT(DISTINCT pipeline_version) AS versions,
               COUNT(*) AS snapshot_count
        FROM snapshots
        GROUP BY batch_id
        ORDER BY batch_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def dump_table(conn: sqlite3.Connection, table: str, snapshot_id: str) -> list[dict]:
    allowed = {"segments", "sentences", "merge_log", "review_items", "snapshots"}
    if table not in allowed:
        raise ValueError(f"table not allowed for dump: {table}")
    rows = conn.execute(
        f"SELECT * FROM {table} WHERE snapshot_id = ? ORDER BY 1",
        (snapshot_id,),
    ).fetchall()
    return [dict(row) for row in rows]
