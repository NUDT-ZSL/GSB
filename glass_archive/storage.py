from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ArchiveStore:
    def __init__(self, path: str) -> None:
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._initialize()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS confirmed_expansions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT NOT NULL,
                source TEXT NOT NULL,
                abbreviation_norm TEXT NOT NULL,
                surface_form TEXT NOT NULL,
                occurrence_index INTEGER NOT NULL,
                context_signature TEXT NOT NULL DEFAULT '',
                expansion TEXT NOT NULL,
                canonical_expansion TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT '',
                score REAL NOT NULL DEFAULT 0,
                margin REAL NOT NULL DEFAULT 0,
                evidence_json TEXT NOT NULL DEFAULT '{}',
                confirmation_origin TEXT NOT NULL DEFAULT 'automatic_high_confidence',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(record_id, source, abbreviation_norm, occurrence_index)
            );

            CREATE INDEX IF NOT EXISTS idx_confirmed_lookup
                ON confirmed_expansions(record_id, source, abbreviation_norm, occurrence_index);

            CREATE TABLE IF NOT EXISTS low_confidence_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_id TEXT NOT NULL,
                source TEXT NOT NULL,
                abbreviation_norm TEXT NOT NULL,
                surface_form TEXT NOT NULL,
                occurrence_index INTEGER NOT NULL,
                context_signature TEXT NOT NULL DEFAULT '',
                context_snippet TEXT NOT NULL DEFAULT '',
                selected_expansion TEXT NOT NULL DEFAULT '',
                selected_score REAL NOT NULL DEFAULT 0,
                margin REAL NOT NULL DEFAULT 0,
                reasons_json TEXT NOT NULL DEFAULT '[]',
                alternatives_json TEXT NOT NULL DEFAULT '[]',
                evidence_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(record_id, source, abbreviation_norm, occurrence_index)
            );

            CREATE INDEX IF NOT EXISTS idx_low_confidence_lookup
                ON low_confidence_queue(record_id, source, abbreviation_norm, occurrence_index);
            """
        )
        self.connection.commit()

    def get_confirmation(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        occurrence_index: int,
        context_signature: str = "",
    ) -> Optional[Dict[str, Any]]:
        row = self.connection.execute(
            """
            SELECT * FROM confirmed_expansions
            WHERE record_id = ? AND source = ? AND abbreviation_norm = ? AND occurrence_index = ?
            LIMIT 1
            """,
            (record_id, source, abbreviation_norm, occurrence_index),
        ).fetchone()
        if row is not None:
            return self._confirmed_row_to_dict(row)
        if context_signature:
            row = self.connection.execute(
                """
                SELECT * FROM confirmed_expansions
                WHERE record_id = ? AND source = ? AND abbreviation_norm = ?
                  AND context_signature = ?
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (record_id, source, abbreviation_norm, context_signature),
            ).fetchone()
            if row is not None:
                return self._confirmed_row_to_dict(row)
        return None

    def _confirmed_row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        result = dict(row)
        for key in ("evidence_json",):
            try:
                result[key] = json.loads(result.get(key) or "{}")
            except json.JSONDecodeError:
                result[key] = {}
        return result

    def save_confirmation(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        surface_form: str,
        occurrence_index: int,
        context_signature: str,
        expansion: str,
        canonical_expansion: str,
        domain: str,
        score: float,
        margin: float,
        evidence: Dict[str, Any],
        origin: str,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        now = utc_now()
        existing = self.get_confirmation(
            record_id, source, abbreviation_norm, occurrence_index, context_signature
        )
        if existing is not None and not overwrite:
            return existing
        evidence_json = json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        self.connection.execute(
            """
            INSERT INTO confirmed_expansions (
                record_id, source, abbreviation_norm, surface_form, occurrence_index,
                context_signature, expansion, canonical_expansion, domain, score,
                margin, evidence_json, confirmation_origin, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id, source, abbreviation_norm, occurrence_index)
            DO UPDATE SET
                surface_form = excluded.surface_form,
                context_signature = excluded.context_signature,
                expansion = excluded.expansion,
                canonical_expansion = excluded.canonical_expansion,
                domain = excluded.domain,
                score = excluded.score,
                margin = excluded.margin,
                evidence_json = excluded.evidence_json,
                confirmation_origin = excluded.confirmation_origin,
                updated_at = excluded.updated_at
            """,
            (
                record_id,
                source,
                abbreviation_norm,
                surface_form,
                occurrence_index,
                context_signature,
                expansion,
                canonical_expansion,
                domain,
                float(score),
                float(margin),
                evidence_json,
                origin,
                now,
                now,
            ),
        )
        self.connection.commit()
        return self.get_confirmation(
            record_id, source, abbreviation_norm, occurrence_index, context_signature
        ) or {}

    def delete_confirmation(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        occurrence_index: int,
    ) -> None:
        self.connection.execute(
            """
            DELETE FROM confirmed_expansions
            WHERE record_id = ? AND source = ? AND abbreviation_norm = ? AND occurrence_index = ?
            """,
            (record_id, source, abbreviation_norm, occurrence_index),
        )
        self.connection.commit()

    def upsert_low_confidence(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        surface_form: str,
        occurrence_index: int,
        context_signature: str,
        context_snippet: str,
        selected_expansion: str,
        selected_score: float,
        margin: float,
        reasons: List[str],
        alternatives: List[Dict[str, Any]],
        evidence: Dict[str, Any],
    ) -> Dict[str, Any]:
        now = utc_now()
        self.connection.execute(
            """
            INSERT INTO low_confidence_queue (
                record_id, source, abbreviation_norm, surface_form, occurrence_index,
                context_signature, context_snippet, selected_expansion, selected_score,
                margin, reasons_json, alternatives_json, evidence_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id, source, abbreviation_norm, occurrence_index)
            DO UPDATE SET
                surface_form = excluded.surface_form,
                context_signature = excluded.context_signature,
                context_snippet = excluded.context_snippet,
                selected_expansion = excluded.selected_expansion,
                selected_score = excluded.selected_score,
                margin = excluded.margin,
                reasons_json = excluded.reasons_json,
                alternatives_json = excluded.alternatives_json,
                evidence_json = excluded.evidence_json,
                updated_at = excluded.updated_at
            """,
            (
                record_id,
                source,
                abbreviation_norm,
                surface_form,
                occurrence_index,
                context_signature,
                context_snippet,
                selected_expansion,
                float(selected_score),
                float(margin),
                json.dumps(reasons, ensure_ascii=False),
                json.dumps(alternatives, ensure_ascii=False),
                json.dumps(evidence, ensure_ascii=False, sort_keys=True),
                now,
                now,
            ),
        )
        self.connection.commit()
        return self.get_low_confidence(
            record_id, source, abbreviation_norm, occurrence_index
        ) or {}

    def get_low_confidence(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        occurrence_index: int,
    ) -> Optional[Dict[str, Any]]:
        row = self.connection.execute(
            """
            SELECT * FROM low_confidence_queue
            WHERE record_id = ? AND source = ? AND abbreviation_norm = ? AND occurrence_index = ?
            LIMIT 1
            """,
            (record_id, source, abbreviation_norm, occurrence_index),
        ).fetchone()
        if row is None:
            return None
        return self._decode_queue_row(row)

    def _decode_queue_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        result = dict(row)
        for key in ("reasons_json", "alternatives_json", "evidence_json"):
            try:
                result[key] = json.loads(result.get(key) or ("[]" if key != "evidence_json" else "{}"))
            except json.JSONDecodeError:
                result[key] = [] if key != "evidence_json" else {}
        return result

    def delete_low_confidence(
        self,
        record_id: str,
        source: str,
        abbreviation_norm: str,
        occurrence_index: int,
    ) -> None:
        self.connection.execute(
            """
            DELETE FROM low_confidence_queue
            WHERE record_id = ? AND source = ? AND abbreviation_norm = ? AND occurrence_index = ?
            """,
            (record_id, source, abbreviation_norm, occurrence_index),
        )
        self.connection.commit()

    def list_low_confidence(
        self, record_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        if record_id:
            rows = self.connection.execute(
                """
                SELECT * FROM low_confidence_queue
                WHERE record_id = ?
                ORDER BY record_id, source, occurrence_index, abbreviation_norm
                """,
                (record_id,),
            ).fetchall()
        else:
            rows = self.connection.execute(
                """
                SELECT * FROM low_confidence_queue
                ORDER BY record_id, source, occurrence_index, abbreviation_norm
                """
            ).fetchall()
        return [self._decode_queue_row(row) for row in rows]

    def list_confirmations(self, record_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if record_id:
            rows = self.connection.execute(
                """
                SELECT * FROM confirmed_expansions
                WHERE record_id = ?
                ORDER BY record_id, source, occurrence_index, abbreviation_norm
                """,
                (record_id,),
            ).fetchall()
        else:
            rows = self.connection.execute(
                """
                SELECT * FROM confirmed_expansions
                ORDER BY record_id, source, occurrence_index, abbreviation_norm
                """
            ).fetchall()
        return [self._confirmed_row_to_dict(row) for row in rows]

    def close(self) -> None:
        self.connection.close()
