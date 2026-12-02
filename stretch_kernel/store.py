"""SQLite 持久化: 段结果、逐词重映射表与历史版本。

重复提交同一段 (输入哈希 + 目标参数一致) 直接复用已有版本, 不重复计算。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import numpy as np
import soundfile as sf


SCHEMA = """
CREATE TABLE IF NOT EXISTS segment_runs (
    run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    seg_id          TEXT NOT NULL,
    version         INTEGER NOT NULL,
    input_sha256    TEXT NOT NULL,
    request_json    TEXT NOT NULL,
    request_hash    TEXT NOT NULL,
    report_json     TEXT NOT NULL,
    output_wav_path TEXT NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS word_remap (
    run_id              INTEGER NOT NULL,
    seg_id              TEXT NOT NULL,
    word_index          INTEGER NOT NULL,
    text                TEXT NOT NULL,
    original_start      INTEGER NOT NULL,
    original_end        INTEGER NOT NULL,
    mapped_start        INTEGER NOT NULL,
    mapped_end          INTEGER NOT NULL,
    applied_ratio       REAL NOT NULL,
    alignment_error     INTEGER NOT NULL,
    pitch_relative_dev  REAL NOT NULL,
    PRIMARY KEY (run_id, word_index),
    FOREIGN KEY (run_id) REFERENCES segment_runs(run_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_seg_version
    ON segment_runs(seg_id, version);
CREATE UNIQUE INDEX IF NOT EXISTS idx_request_dedup
    ON segment_runs(seg_id, request_hash);
"""


class ResultStore:
    def __init__(self, db_path: str | Path, audio_dir: str | Path):
        self.db_path = Path(db_path)
        self.audio_dir = Path(audio_dir)
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # ThreadingHTTPServer 会在工作线程中访问, 关闭同线程限制并用锁串行化
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def find_reusable(self, seg_id: str, request_hash: str) -> dict | None:
        """按段号 + 请求指纹查找可复用版本。"""
        with self._lock:
            row = self._conn.execute(
                "SELECT run_id, version, report_json, output_wav_path FROM segment_runs "
                "WHERE seg_id = ? AND request_hash = ? ORDER BY version DESC LIMIT 1",
                (seg_id, request_hash),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "version": row["version"],
            "report": json.loads(row["report_json"]),
            "output_wav_path": row["output_wav_path"],
            "reused": True,
        }

    def save_run(self,
                 seg_id: str,
                 request: dict,
                 request_hash: str,
                 report: dict,
                 output_pcm: np.ndarray,
                 sample_rate: int) -> dict:
        with self._lock:
            cur = self._conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM segment_runs WHERE seg_id = ?",
                (seg_id,),
            )
            next_version = int(cur.fetchone()["v"]) + 1
            run_id = self._conn.execute(
                "SELECT COALESCE(MAX(run_id), 0) + 1 AS rid FROM segment_runs"
            ).fetchone()["rid"]

            wav_path = self.audio_dir / f"{seg_id}_v{next_version}.wav"
            sf.write(str(wav_path), output_pcm.astype(np.float64), sample_rate, subtype="PCM_16")

            self._conn.execute(
                "INSERT INTO segment_runs (run_id, seg_id, version, input_sha256, "
                "request_json, request_hash, report_json, output_wav_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, seg_id, next_version, report["input_sha256"],
                    json.dumps(request, ensure_ascii=False, sort_keys=True),
                    request_hash, json.dumps(report, ensure_ascii=False, sort_keys=True),
                    str(wav_path),
                ),
            )
            for w in report["words"]:
                self._conn.execute(
                    "INSERT INTO word_remap (run_id, seg_id, word_index, text, "
                    "original_start, original_end, mapped_start, mapped_end, "
                    "applied_ratio, alignment_error, pitch_relative_dev) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id, seg_id, w["index"], w["text"],
                        w["original_start"], w["original_end"],
                        w["mapped_start"], w["mapped_end"],
                        w["applied_ratio"], w["alignment_error_samples"],
                        w["pitch"]["relative_deviation"],
                    ),
                )
            self._conn.commit()
        return {
            "run_id": run_id,
            "version": next_version,
            "report": report,
            "output_wav_path": str(wav_path),
            "reused": False,
        }

    def get_segment(self, seg_id: str, version: int | None = None) -> dict | None:
        with self._lock:
            if version is None:
                row = self._conn.execute(
                    "SELECT run_id, version, report_json, output_wav_path FROM segment_runs "
                    "WHERE seg_id = ? ORDER BY version DESC LIMIT 1",
                    (seg_id,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT run_id, version, report_json, output_wav_path FROM segment_runs "
                    "WHERE seg_id = ? AND version = ?",
                    (seg_id, version),
                ).fetchone()
            if row is None:
                return None
            words = self._conn.execute(
                "SELECT * FROM word_remap WHERE run_id = ? ORDER BY word_index",
                (row["run_id"],),
            ).fetchall()
        return {
            "run_id": row["run_id"],
            "version": row["version"],
            "report": json.loads(row["report_json"]),
            "output_wav_path": row["output_wav_path"],
            "word_remap": [dict(r) for r in words],
        }

    def list_versions(self, seg_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT run_id, version, created_at, input_sha256, request_hash "
                "FROM segment_runs WHERE seg_id = ? ORDER BY version",
                (seg_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_segments(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT seg_id FROM segment_runs ORDER BY seg_id"
            ).fetchall()
        return [r["seg_id"] for r in rows]

    def get_word_remap(self, seg_id: str, version: int | None = None) -> list[dict] | None:
        seg = self.get_segment(seg_id, version)
        return None if seg is None else seg["word_remap"]
