"""重排结果与证据快照的 SQLite 持久化与回看。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .errors import EvidenceNotFoundError, VersionMismatchError
from .graph import GraphResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    method TEXT NOT NULL,
    total_weight REAL NOT NULL,
    coherence_score REAL NOT NULL,
    baseline_score REAL NOT NULL,
    order_json TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sentences (
    run_id TEXT NOT NULL,
    sent_id TEXT NOT NULL,
    item_no INTEGER,
    position INTEGER NOT NULL,
    representation_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sent_id)
);
CREATE TABLE IF NOT EXISTS clues (
    run_id TEXT NOT NULL,
    clue_id TEXT NOT NULL,
    clue_type TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    weight REAL NOT NULL,
    reliability REAL NOT NULL,
    evidence TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (run_id, clue_id)
);
CREATE TABLE IF NOT EXISTS edges (
    run_id TEXT NOT NULL,
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    weight REAL NOT NULL,
    cross_item INTEGER NOT NULL,
    weak INTEGER NOT NULL,
    clue_ids_json TEXT NOT NULL,
    selected INTEGER NOT NULL,
    PRIMARY KEY (run_id, source, target)
);
CREATE TABLE IF NOT EXISTS reviews (
    run_id TEXT NOT NULL,
    sent_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS revisions (
    revision_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    target_sentence TEXT NOT NULL,
    closure_json TEXT NOT NULL,
    consistency INTEGER NOT NULL,
    first_divergence TEXT,
    created_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def save_run(
        self,
        *,
        run_id: str,
        version_id: str,
        content_hash: str,
        created_at: str,
        graph: GraphResult,
        reorder_result: dict,
        confidence: list[dict],
        coherence: dict,
        baseline_coherence: dict,
        reviews: list,
        payload: dict,
    ) -> None:
        serializable_payload = {
            key: value
            for key, value in payload.items()
            if not key.startswith("_")
        }
        order = reorder_result["order"]
        positions = {sent_id: idx for idx, sent_id in enumerate(order)}
        selected_pairs = set(zip(order, order[1:]))
        conn = self.conn
        conn.execute(
            "INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                version_id,
                content_hash,
                created_at,
                reorder_result["method"],
                reorder_result["total_weight"],
                coherence["coherence_score"],
                baseline_coherence["coherence_score"],
                json.dumps(order, ensure_ascii=False),
                json.dumps(serializable_payload, ensure_ascii=False),
            ),
        )
        for sentence in graph.sentences:
            conn.execute(
                "INSERT OR REPLACE INTO sentences VALUES (?,?,?,?,?)",
                (
                    run_id,
                    sentence.sent_id,
                    sentence.item_no,
                    positions[sentence.sent_id],
                    json.dumps(sentence.to_dict(), ensure_ascii=False),
                ),
            )
        for clue in graph.clues:
            if clue.weight <= 0:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO clues VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    clue.clue_id,
                    clue.clue_type,
                    clue.source,
                    clue.target,
                    clue.weight,
                    clue.reliability,
                    clue.evidence,
                    json.dumps(clue.detail, ensure_ascii=False),
                ),
            )
        for edge in graph.edges:
            conn.execute(
                "INSERT OR REPLACE INTO edges VALUES (?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    edge.source,
                    edge.target,
                    edge.weight,
                    int(edge.cross_item),
                    int(edge.weak),
                    json.dumps(edge.clue_ids, ensure_ascii=False),
                    int((edge.source, edge.target) in selected_pairs),
                ),
            )
        for review in reviews:
            conn.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?)",
                (
                    run_id,
                    review.sent_id,
                    review.kind,
                    review.severity,
                    json.dumps(review.to_dict(), ensure_ascii=False),
                ),
            )
        conn.commit()

    def latest_run(self, version_id: str | None = None) -> sqlite3.Row | None:
        if version_id is None:
            cursor = self.conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC, run_id DESC LIMIT 1"
            )
        else:
            cursor = self.conn.execute(
                "SELECT * FROM runs WHERE version_id=? "
                "ORDER BY created_at DESC, run_id DESC LIMIT 1",
                (version_id,),
            )
        return cursor.fetchone()

    def require_run(
        self, run_id: str | None = None, version_id: str | None = None
    ) -> sqlite3.Row:
        if run_id is not None:
            row = self.conn.execute(
                "SELECT * FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                raise EvidenceNotFoundError(
                    f"数据库中不存在运行记录 {run_id}",
                    hint="先执行 reorder 子命令生成快照",
                )
            return row
        row = self.latest_run(version_id)
        if row is None:
            raise EvidenceNotFoundError(
                f"没有可回看的运行记录（version_id={version_id}）",
                hint="先执行 reorder 子命令生成快照",
            )
        return row

    def assert_version(self, row: sqlite3.Row, version_id: str) -> None:
        if row["version_id"] != version_id:
            raise VersionMismatchError(
                f"快照版本 {row['version_id']} 与请求版本 {version_id} 不一致",
                hint="版本标识变化时请对新版本重新运行 reorder，避免混用证据快照",
            )

    def evidence_for_sentence(self, run_id: str, sent_id: str) -> dict:
        sentence_row = self.conn.execute(
            "SELECT * FROM sentences WHERE run_id=? AND sent_id=?",
            (run_id, sent_id),
        ).fetchone()
        if sentence_row is None:
            raise EvidenceNotFoundError(
                f"运行 {run_id} 中不存在句子 {sent_id}",
                hint="检查句子编号或先重新生成快照",
            )
        clue_rows = self.conn.execute(
            "SELECT * FROM clues WHERE run_id=? AND (source=? OR target=?) "
            "ORDER BY clue_id",
            (run_id, sent_id, sent_id),
        ).fetchall()
        edge_rows = self.conn.execute(
            "SELECT * FROM edges WHERE run_id=? AND (source=? OR target=?) "
            "ORDER BY selected DESC, weight DESC",
            (run_id, sent_id, sent_id),
        ).fetchall()
        if not clue_rows and not edge_rows:
            raise EvidenceNotFoundError(
                f"句子 {sent_id} 没有任何衔接证据，拒绝输出无依据结论",
                hint="该句可能为篇章首句或锚点未解析",
            )
        return {
            "run_id": run_id,
            "sent_id": sent_id,
            "position": sentence_row["position"],
            "representation": json.loads(sentence_row["representation_json"]),
            "clues": [dict(row) for row in clue_rows],
            "edges": [
                {
                    **dict(row),
                    "clue_ids": json.loads(row["clue_ids_json"]),
                }
                for row in edge_rows
            ],
        }

    def evidence_for_clue(self, run_id: str, clue_id: str) -> dict:
        row = self.conn.execute(
            "SELECT * FROM clues WHERE run_id=? AND clue_id=?",
            (run_id, clue_id),
        ).fetchone()
        if row is None:
            raise EvidenceNotFoundError(
                f"运行 {run_id} 中不存在线索 {clue_id}",
                hint="检查线索编号，或该线索因无依据未写入快照",
            )
        linked_edges = self.conn.execute(
            "SELECT * FROM edges WHERE run_id=? AND clue_ids_json LIKE ?",
            (run_id, f'%"{clue_id}"%'),
        ).fetchall()
        return {
            "run_id": run_id,
            "clue": dict(row),
            "detail": json.loads(row["detail_json"]),
            "edges": [
                {
                    **dict(edge),
                    "clue_ids": json.loads(edge["clue_ids_json"]),
                }
                for edge in linked_edges
            ],
        }

    def save_revision(
        self,
        *,
        revision_id: str,
        run_id: str,
        version_id: str,
        target_sentence: str,
        closure: list[str],
        consistency: bool,
        first_divergence: str | None,
        created_at: str,
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO revisions VALUES (?,?,?,?,?,?,?,?)",
            (
                revision_id,
                run_id,
                version_id,
                target_sentence,
                json.dumps(closure, ensure_ascii=False),
                int(consistency),
                first_divergence,
                created_at,
            ),
        )
        self.conn.commit()
