from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import Clause, Document, RelationCandidate
from .normalization import normalize_date


SCHEMA_VERSION = 1


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS documents (
            contract_fingerprint TEXT NOT NULL,
            document_id TEXT NOT NULL,
            relative_path TEXT NOT NULL,
            title TEXT NOT NULL,
            document_type TEXT NOT NULL,
            contract_no TEXT,
            parent_contract_no TEXT,
            version_label TEXT,
            version_parts TEXT NOT NULL,
            signing_date TEXT,
            effective_date TEXT,
            content_hash TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            missing_metadata_json TEXT NOT NULL,
            PRIMARY KEY (contract_fingerprint, document_id)
        );

        CREATE TABLE IF NOT EXISTS clauses (
            contract_fingerprint TEXT NOT NULL,
            clause_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            clause_no TEXT NOT NULL,
            ordinal INTEGER NOT NULL,
            title TEXT NOT NULL,
            clause_type TEXT NOT NULL,
            topic TEXT NOT NULL,
            type_label TEXT NOT NULL,
            effective_start TEXT,
            effective_end TEXT,
            version_status TEXT NOT NULL,
            version_status_reason TEXT NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            quote TEXT NOT NULL,
            text TEXT NOT NULL,
            elements_json TEXT NOT NULL,
            missing_elements_json TEXT NOT NULL,
            superseded_by_json TEXT NOT NULL,
            PRIMARY KEY (contract_fingerprint, clause_id),
            FOREIGN KEY (contract_fingerprint, document_id)
                REFERENCES documents(contract_fingerprint, document_id)
        );

        CREATE TABLE IF NOT EXISTS relations (
            contract_fingerprint TEXT NOT NULL,
            relation_id TEXT NOT NULL,
            relation_type TEXT NOT NULL,
            source_clause_id TEXT NOT NULL,
            target_clause_id TEXT NOT NULL,
            source_document_id TEXT NOT NULL,
            source_clause_no TEXT NOT NULL,
            source_line INTEGER NOT NULL,
            template_id TEXT NOT NULL,
            evidence TEXT NOT NULL,
            valid_from TEXT,
            status TEXT NOT NULL,
            PRIMARY KEY (contract_fingerprint, relation_id)
        );

        CREATE TABLE IF NOT EXISTS relation_reviews (
            contract_fingerprint TEXT NOT NULL,
            relation_id TEXT NOT NULL,
            relation_json TEXT NOT NULL,
            PRIMARY KEY (contract_fingerprint, relation_id)
        );

        CREATE TABLE IF NOT EXISTS conflicts (
            contract_fingerprint TEXT NOT NULL,
            conflict_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            conflict_type TEXT NOT NULL,
            conflict_json TEXT NOT NULL,
            PRIMARY KEY (contract_fingerprint, conflict_id)
        );

        CREATE TABLE IF NOT EXISTS snapshots (
            run_id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_fingerprint TEXT NOT NULL UNIQUE,
            as_of TEXT NOT NULL,
            node_count INTEGER NOT NULL,
            edge_count INTEGER NOT NULL,
            conflict_count INTEGER NOT NULL,
            snapshot_json TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_clauses_topic_interval
            ON clauses(contract_fingerprint, topic, effective_start, effective_end);
        CREATE INDEX IF NOT EXISTS idx_relations_source
            ON relations(contract_fingerprint, source_clause_id);
        CREATE INDEX IF NOT EXISTS idx_relations_target
            ON relations(contract_fingerprint, target_clause_id);
        """
    )
    connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    connection.commit()


def persist_graph(
    db_path: Path,
    contract_fingerprint: str,
    documents: list[Document],
    clauses: list[Clause],
    confirmed_relations: list[RelationCandidate],
    review_relations: list[RelationCandidate],
    conflicts: list[dict[str, Any]],
    snapshot: dict[str, Any],
) -> None:
    connection = _connect(db_path)
    try:
        initialize_schema(connection)
        with connection:
            for table in ("conflicts", "relation_reviews", "relations", "clauses", "documents"):
                connection.execute(
                    f"DELETE FROM {table} WHERE contract_fingerprint = ?",
                    (contract_fingerprint,),
                )
            for document in documents:
                connection.execute(
                    """
                    INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        contract_fingerprint,
                        document.doc_id,
                        document.relative_path,
                        document.title,
                        document.doc_type,
                        document.contract_no,
                        document.parent_contract_no,
                        document.version_label,
                        json.dumps(document.version_parts, ensure_ascii=False),
                        document.signing_date,
                        document.effective_date,
                        document.content_hash,
                        json.dumps(document.metadata, ensure_ascii=False, sort_keys=True),
                        json.dumps(document.missing_metadata, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for clause in clauses:
                connection.execute(
                    """
                    INSERT INTO clauses VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        contract_fingerprint,
                        clause.clause_id,
                        clause.doc_id,
                        clause.clause_no,
                        clause.ordinal,
                        clause.title,
                        clause.clause_type,
                        clause.topic,
                        clause.type_label,
                        clause.effective_start,
                        clause.effective_end,
                        clause.version_status,
                        clause.version_status_reason,
                        clause.line_start,
                        clause.line_end,
                        clause.quote,
                        clause.body,
                        json.dumps(clause.elements, ensure_ascii=False, sort_keys=True),
                        json.dumps(clause.missing_elements, ensure_ascii=False, sort_keys=True),
                        json.dumps(clause.superseded_by, ensure_ascii=False),
                    ),
                )
            for relation in confirmed_relations:
                assert relation.source_clause_id and relation.target_clause_id
                source = next(
                    clause for clause in clauses if clause.clause_id == relation.source_clause_id
                )
                connection.execute(
                    """
                    INSERT INTO relations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        contract_fingerprint,
                        relation.relation_id,
                        relation.relation_type,
                        relation.source_clause_id,
                        relation.target_clause_id,
                        source.doc_id,
                        source.clause_no,
                        source.line_start,
                        relation.template_id,
                        relation.evidence,
                        source.effective_start,
                        relation.status,
                    ),
                )
            for relation in review_relations:
                connection.execute(
                    """
                    INSERT INTO relation_reviews VALUES (?, ?, ?)
                    """,
                    (
                        contract_fingerprint,
                        relation.relation_id,
                        json.dumps(relation.to_dict(), ensure_ascii=False, sort_keys=True),
                    ),
                )
            for conflict in conflicts:
                connection.execute(
                    """
                    INSERT INTO conflicts VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        contract_fingerprint,
                        conflict["conflict_id"],
                        conflict["topic"],
                        conflict["conflict_type"],
                        json.dumps(conflict, ensure_ascii=False, sort_keys=True),
                    ),
                )
            connection.execute(
                """
                INSERT INTO snapshots (
                    contract_fingerprint, as_of, node_count, edge_count,
                    conflict_count, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(contract_fingerprint) DO UPDATE SET
                    as_of = excluded.as_of,
                    node_count = excluded.node_count,
                    edge_count = excluded.edge_count,
                    conflict_count = excluded.conflict_count,
                    snapshot_json = excluded.snapshot_json
                """,
                (
                    contract_fingerprint,
                    snapshot["as_of"],
                    snapshot["graph"]["node_count"],
                    snapshot["graph"]["edge_count"],
                    snapshot["conflict_count"],
                    json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
                ),
            )
    finally:
        connection.close()


def _topic_clause_ids(snapshot: dict[str, Any], topic: str) -> list[str]:
    for item in snapshot.get("current_versions", []):
        if item.get("topic") == topic:
            return list(item.get("current_clause_ids", []))
    return []


def query_graph(
    db_path: Path,
    topic: str,
    as_of: str,
    contract_fingerprint: str | None = None,
) -> dict[str, Any]:
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite 图谱不存在: {db_path}")
    normalized_as_of = normalize_date(as_of)
    if normalized_as_of is None:
        raise ValueError(f"无法解析查询时点: {as_of}")
    as_of = normalized_as_of
    connection = _connect(db_path)
    try:
        initialize_schema(connection)
        if contract_fingerprint:
            snapshot_row = connection.execute(
                "SELECT * FROM snapshots WHERE contract_fingerprint = ?",
                (contract_fingerprint,),
            ).fetchone()
        else:
            snapshot_row = connection.execute(
                "SELECT * FROM snapshots ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
        if snapshot_row is None:
            raise ValueError("图谱中尚无快照，请先执行 review")
        fingerprint = snapshot_row["contract_fingerprint"]

        rows = connection.execute(
            """
            SELECT * FROM clauses
            WHERE contract_fingerprint = ?
              AND topic = ?
              AND effective_start IS NOT NULL
              AND effective_start <= ?
              AND (effective_end IS NULL OR ? < effective_end)
            ORDER BY effective_start DESC, clause_id
            """,
            (fingerprint, topic, as_of, as_of),
        ).fetchall()
        active_ids = [row["clause_id"] for row in rows]
        relation_rows: list[sqlite3.Row] = []
        if active_ids:
            placeholders = ",".join("?" for _ in active_ids)
            relation_rows = connection.execute(
                f"""
                SELECT * FROM relations
                WHERE contract_fingerprint = ?
                  AND source_clause_id IN ({placeholders})
                ORDER BY source_clause_id, relation_type, target_clause_id
                """,
                (fingerprint, *active_ids),
            ).fetchall()
        snapshot = json.loads(snapshot_row["snapshot_json"])
        result = {
            "contract_fingerprint": fingerprint,
            "topic": topic,
            "as_of": as_of,
            "active_clause_ids": active_ids,
            "clauses": [
                {
                    "clause_id": row["clause_id"],
                    "document_id": row["document_id"],
                    "clause_no": row["clause_no"],
                    "title": row["title"],
                    "clause_type": row["clause_type"],
                    "topic": row["topic"],
                    "effective_start": row["effective_start"],
                    "effective_end": row["effective_end"],
                    "elements": json.loads(row["elements_json"]),
                    "quote": row["quote"],
                }
                for row in rows
            ],
            "edges": [
                {
                    "relation_id": row["relation_id"],
                    "relation_type": row["relation_type"],
                    "source_clause_id": row["source_clause_id"],
                    "target_clause_id": row["target_clause_id"],
                    "source_location": {
                        "document_id": row["source_document_id"],
                        "clause_no": row["source_clause_no"],
                        "line": row["source_line"],
                    },
                    "evidence": row["evidence"],
                }
                for row in relation_rows
            ],
            "snapshot_current_clause_ids": _topic_clause_ids(snapshot, topic),
        }
        return result
    finally:
        connection.close()
