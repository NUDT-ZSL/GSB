from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if self.path.parent:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;

                CREATE TABLE IF NOT EXISTS speakers (
                    speaker_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS embeddings (
                    segment_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    embedding_json TEXT NOT NULL,
                    embedding_dim INTEGER NOT NULL,
                    raw_cepstral_mean_json TEXT NOT NULL,
                    feature_version TEXT NOT NULL,
                    effective_voice_seconds REAL NOT NULL,
                    quality TEXT NOT NULL,
                    quality_reason TEXT,
                    fallback_global_mean INTEGER NOT NULL DEFAULT 0,
                    channels INTEGER NOT NULL,
                    sample_rate INTEGER NOT NULL,
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    audio_fingerprint TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (segment_id, channel)
                );

                CREATE TABLE IF NOT EXISTS registrations (
                    speaker_id TEXT NOT NULL,
                    segment_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    channels INTEGER NOT NULL,
                    sample_rate INTEGER NOT NULL,
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    quality TEXT NOT NULL,
                    quality_reason TEXT,
                    effective_voice_seconds REAL NOT NULL,
                    fallback_global_mean INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (speaker_id, segment_id, channel)
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    speaker_id TEXT NOT NULL,
                    recording_id TEXT NOT NULL,
                    target_far REAL NOT NULL,
                    threshold REAL,
                    calibration_json TEXT,
                    registration_revision TEXT,
                    overall_score REAL,
                    overall_decision TEXT,
                    overall_confidence REAL,
                    version INTEGER NOT NULL DEFAULT 0,
                    latest_fingerprint TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (speaker_id, recording_id)
                );

                CREATE TABLE IF NOT EXISTS task_probes (
                    task_id TEXT NOT NULL,
                    segment_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    channels INTEGER NOT NULL,
                    sample_rate INTEGER NOT NULL,
                    start_time REAL NOT NULL,
                    end_time REAL NOT NULL,
                    quality TEXT NOT NULL,
                    quality_reason TEXT,
                    effective_voice_seconds REAL NOT NULL,
                    fallback_global_mean INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (task_id, segment_id, channel),
                    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS task_decisions (
                    task_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    fingerprint TEXT NOT NULL,
                    overall_score REAL,
                    overall_decision TEXT NOT NULL,
                    overall_confidence REAL,
                    threshold REAL NOT NULL,
                    target_far REAL NOT NULL,
                    report_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (task_id, version),
                    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS score_cache (
                    task_id TEXT NOT NULL,
                    probe_segment_id TEXT NOT NULL,
                    probe_channel TEXT NOT NULL,
                    registration_revision TEXT NOT NULL,
                    feature_version TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (
                        task_id, probe_segment_id, probe_channel,
                        registration_revision, feature_version
                    ),
                    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_registrations_speaker
                    ON registrations(speaker_id, channel, segment_id);
                CREATE INDEX IF NOT EXISTS idx_task_probes_task
                    ON task_probes(task_id);
                """
            )

    def upsert_speaker(self, speaker_id: str) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO speakers(speaker_id, created_at, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(speaker_id) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (speaker_id, now, now),
            )

    def get_embedding(
        self,
        segment_id: str,
        channel: str,
        feature_version: str,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM embeddings
                WHERE segment_id = ? AND channel = ? AND feature_version = ?
                """,
                (segment_id, channel, feature_version),
            ).fetchone()
        return _decode_embedding_row(row) if row else None

    def save_embedding(self, record: dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO embeddings(
                    segment_id, channel, embedding_json, embedding_dim,
                    raw_cepstral_mean_json, feature_version,
                    effective_voice_seconds, quality, quality_reason,
                    fallback_global_mean, channels, sample_rate, start_time,
                    end_time, audio_fingerprint, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(segment_id, channel) DO UPDATE SET
                    embedding_json = excluded.embedding_json,
                    embedding_dim = excluded.embedding_dim,
                    raw_cepstral_mean_json = excluded.raw_cepstral_mean_json,
                    feature_version = excluded.feature_version,
                    effective_voice_seconds = excluded.effective_voice_seconds,
                    quality = excluded.quality,
                    quality_reason = excluded.quality_reason,
                    fallback_global_mean = excluded.fallback_global_mean,
                    channels = excluded.channels,
                    sample_rate = excluded.sample_rate,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    audio_fingerprint = excluded.audio_fingerprint,
                    updated_at = excluded.updated_at
                """,
                (
                    record["segment_id"],
                    record["channel"],
                    json.dumps(record["embedding"], separators=(",", ":")),
                    int(record["embedding_dim"]),
                    json.dumps(record["raw_cepstral_mean"], separators=(",", ":")),
                    record["feature_version"],
                    float(record["effective_voice_seconds"]),
                    record["quality"],
                    record.get("quality_reason"),
                    1 if record.get("fallback_global_mean") else 0,
                    int(record["channels"]),
                    int(record["sample_rate"]),
                    float(record["start_time"]),
                    float(record["end_time"]),
                    record["audio_fingerprint"],
                    now,
                    now,
                ),
            )

    def upsert_registration(self, speaker_id: str, record: dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO registrations(
                    speaker_id, segment_id, channel, channels, sample_rate,
                    start_time, end_time, quality, quality_reason,
                    effective_voice_seconds, fallback_global_mean,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(speaker_id, segment_id, channel) DO UPDATE SET
                    channels = excluded.channels,
                    sample_rate = excluded.sample_rate,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    quality = excluded.quality,
                    quality_reason = excluded.quality_reason,
                    effective_voice_seconds = excluded.effective_voice_seconds,
                    fallback_global_mean = excluded.fallback_global_mean,
                    updated_at = excluded.updated_at
                """,
                (
                    speaker_id,
                    record["segment_id"],
                    record["channel"],
                    int(record["channels"]),
                    int(record["sample_rate"]),
                    float(record["start_time"]),
                    float(record["end_time"]),
                    record["quality"],
                    record.get("quality_reason"),
                    float(record["effective_voice_seconds"]),
                    1 if record.get("fallback_global_mean") else 0,
                    now,
                    now,
                ),
            )

    def list_registrations(self, speaker_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT r.*, e.embedding_json, e.embedding_dim,
                       e.raw_cepstral_mean_json, e.feature_version,
                       e.audio_fingerprint
                FROM registrations r
                LEFT JOIN embeddings e
                    ON e.segment_id = r.segment_id AND e.channel = r.channel
                WHERE r.speaker_id = ?
                ORDER BY r.channel, r.segment_id
                """,
                (speaker_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["embedding"] = (
                json.loads(item.pop("embedding_json"))
                if item.get("embedding_json") is not None
                else None
            )
            item.pop("raw_cepstral_mean_json", None)
            result.append(item)
        return result

    def get_cepstral_means(
        self,
        *,
        speaker_id: str | None = None,
        task_id: str | None = None,
        segment_ids: list[str] | None = None,
        feature_version: str,
    ) -> list[tuple[str, list[float]]]:
        clauses = ["e.feature_version = ?"]
        params: list[Any] = [feature_version]
        if speaker_id is not None:
            clauses.append("r.speaker_id = ?")
            params.append(speaker_id)
            from_table = "registrations r JOIN embeddings e ON e.segment_id = r.segment_id AND e.channel = r.channel"
        elif task_id is not None:
            clauses.append("t.task_id = ?")
            params.append(task_id)
            from_table = "task_probes t JOIN embeddings e ON e.segment_id = t.segment_id AND e.channel = t.channel"
        else:
            from_table = "embeddings e"
        if segment_ids:
            placeholders = ",".join("?" for _ in segment_ids)
            clauses.append(f"e.segment_id IN ({placeholders})")
            params.extend(segment_ids)
        query = f"SELECT e.channel, e.raw_cepstral_mean_json FROM {from_table} WHERE {' AND '.join(clauses)}"
        with self.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [(row["channel"], json.loads(row["raw_cepstral_mean_json"])) for row in rows]

    def find_task(self, speaker_id: str, recording_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE speaker_id = ? AND recording_id = ?",
                (speaker_id, recording_id),
            ).fetchone()
        return dict(row) if row else None

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
        return dict(row) if row else None

    def create_task(
        self,
        *,
        task_id: str,
        speaker_id: str,
        recording_id: str,
        target_far: float,
        calibration: dict[str, Any] | None,
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO tasks(
                    task_id, speaker_id, recording_id, target_far,
                    calibration_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    speaker_id,
                    recording_id,
                    float(target_far),
                    json.dumps(calibration, separators=(",", ":"))
                    if calibration is not None
                    else None,
                    now,
                    now,
                ),
            )
        task = self.get_task(task_id)
        assert task is not None
        return task

    def update_task_configuration(
        self,
        task_id: str,
        *,
        target_far: float,
        calibration: dict[str, Any] | None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE tasks
                SET target_far = ?, calibration_json = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    float(target_far),
                    json.dumps(calibration, separators=(",", ":"))
                    if calibration is not None
                    else None,
                    utc_now(),
                    task_id,
                ),
            )

    def upsert_task_probe(self, task_id: str, record: dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO task_probes(
                    task_id, segment_id, channel, channels, sample_rate,
                    start_time, end_time, quality, quality_reason,
                    effective_voice_seconds, fallback_global_mean,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id, segment_id, channel) DO UPDATE SET
                    channels = excluded.channels,
                    sample_rate = excluded.sample_rate,
                    start_time = excluded.start_time,
                    end_time = excluded.end_time,
                    quality = excluded.quality,
                    quality_reason = excluded.quality_reason,
                    effective_voice_seconds = excluded.effective_voice_seconds,
                    fallback_global_mean = excluded.fallback_global_mean,
                    updated_at = excluded.updated_at
                """,
                (
                    task_id,
                    record["segment_id"],
                    record["channel"],
                    int(record["channels"]),
                    int(record["sample_rate"]),
                    float(record["start_time"]),
                    float(record["end_time"]),
                    record["quality"],
                    record.get("quality_reason"),
                    float(record["effective_voice_seconds"]),
                    1 if record.get("fallback_global_mean") else 0,
                    now,
                    now,
                ),
            )

    def list_task_probes(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT p.*, e.embedding_json, e.embedding_dim,
                       e.raw_cepstral_mean_json, e.feature_version,
                       e.audio_fingerprint
                FROM task_probes p
                LEFT JOIN embeddings e
                    ON e.segment_id = p.segment_id AND e.channel = p.channel
                WHERE p.task_id = ?
                ORDER BY p.channel, p.segment_id
                """,
                (task_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["embedding"] = (
                json.loads(item.pop("embedding_json"))
                if item.get("embedding_json") is not None
                else None
            )
            item.pop("raw_cepstral_mean_json", None)
            result.append(item)
        return result

    def get_score_cache(
        self,
        task_id: str,
        segment_id: str,
        channel: str,
        registration_revision: str,
        feature_version: str,
    ) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT evidence_json FROM score_cache
                WHERE task_id = ? AND probe_segment_id = ? AND probe_channel = ?
                  AND registration_revision = ? AND feature_version = ?
                """,
                (
                    task_id,
                    segment_id,
                    channel,
                    registration_revision,
                    feature_version,
                ),
            ).fetchone()
        return json.loads(row["evidence_json"]) if row else None

    def save_score_cache(
        self,
        task_id: str,
        segment_id: str,
        channel: str,
        registration_revision: str,
        feature_version: str,
        evidence: dict[str, Any],
    ) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO score_cache(
                    task_id, probe_segment_id, probe_channel,
                    registration_revision, feature_version,
                    evidence_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(
                    task_id, probe_segment_id, probe_channel,
                    registration_revision, feature_version
                ) DO UPDATE SET
                    evidence_json = excluded.evidence_json,
                    updated_at = excluded.updated_at
                """,
                (
                    task_id,
                    segment_id,
                    channel,
                    registration_revision,
                    feature_version,
                    json.dumps(evidence, separators=(",", ":")),
                    now,
                    now,
                ),
            )

    def latest_decision(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM task_decisions WHERE task_id = ? ORDER BY version DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["report"] = json.loads(result.pop("report_json"))
        return result

    def decision_by_version(self, task_id: str, version: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM task_decisions WHERE task_id = ? AND version = ?",
                (task_id, version),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["report"] = json.loads(result.pop("report_json"))
        return result

    def list_decision_summaries(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT version, overall_score, overall_decision,
                       overall_confidence, threshold, target_far,
                       created_at
                FROM task_decisions
                WHERE task_id = ?
                ORDER BY version
                """,
                (task_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def append_decision(
        self,
        *,
        task_id: str,
        version: int,
        fingerprint: str,
        threshold: float,
        target_far: float,
        overall_score: float | None,
        overall_decision: str,
        overall_confidence: float | None,
        report: dict[str, Any],
    ) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO task_decisions(
                    task_id, version, fingerprint, overall_score,
                    overall_decision, overall_confidence, threshold,
                    target_far, report_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    version,
                    fingerprint,
                    overall_score,
                    overall_decision,
                    overall_confidence,
                    float(threshold),
                    float(target_far),
                    json.dumps(report, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )
            connection.execute(
                """
                UPDATE tasks
                SET threshold = ?, overall_score = ?, overall_decision = ?,
                    overall_confidence = ?, version = ?, latest_fingerprint = ?,
                    updated_at = ?
                WHERE task_id = ?
                """,
                (
                    float(threshold),
                    overall_score,
                    overall_decision,
                    overall_confidence,
                    version,
                    fingerprint,
                    now,
                    task_id,
                ),
            )

    def update_task_state(
        self,
        task_id: str,
        *,
        threshold: float,
        overall_score: float | None,
        overall_decision: str,
        overall_confidence: float | None,
        fingerprint: str,
        registration_revision: str,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE tasks
                SET threshold = ?, overall_score = ?, overall_decision = ?,
                    overall_confidence = ?, latest_fingerprint = ?,
                    registration_revision = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    float(threshold),
                    overall_score,
                    overall_decision,
                    overall_confidence,
                    fingerprint,
                    registration_revision,
                    utc_now(),
                    task_id,
                ),
            )

    def set_registration_revision(self, task_id: str, revision: str) -> None:
        with self.connect() as connection:
            connection.execute(
                "UPDATE tasks SET registration_revision = ?, updated_at = ? WHERE task_id = ?",
                (revision, utc_now(), task_id),
            )

    def delete_task_scores(self, task_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM score_cache WHERE task_id = ?", (task_id,))

    def delete_task(self, task_id: str) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM task_decisions WHERE task_id = ?", (task_id,))
            connection.execute("DELETE FROM score_cache WHERE task_id = ?", (task_id,))
            connection.execute("DELETE FROM task_probes WHERE task_id = ?", (task_id,))
            connection.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))


def _decode_embedding_row(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    result["embedding"] = json.loads(result.pop("embedding_json"))
    result["raw_cepstral_mean"] = json.loads(result.pop("raw_cepstral_mean_json"))
    result["fallback_global_mean"] = bool(result["fallback_global_mean"])
    return result
