"""SQLite 审计库：批次、逐字结论、词条裁定、修订清单与跨批次回查。

所有写入按 (batch_id, entry_id[, pos]) 主键；同一批次重复写入即重新裁定。
历史查询只读取已落库记录，不重新计算，保证“该批未重新裁定前回查稳定”。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
  batch_id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  input_dir TEXT, seed INTEGER, preset TEXT,
  entries INTEGER, chars INTEGER,
  manifest_json TEXT, summary_json TEXT
);
CREATE TABLE IF NOT EXISTS entry_results (
  batch_id TEXT NOT NULL,
  entry_id TEXT NOT NULL,
  title TEXT, author TEXT,
  conclusion TEXT, consistent INTEGER, revise INTEGER, recommendation TEXT,
  basis_categories TEXT, mismatch_categories TEXT,
  mismatch_count INTEGER, undecidable_count INTEGER,
  aligned_count INTEGER, char_count INTEGER,
  created_at TEXT,
  PRIMARY KEY (batch_id, entry_id)
);
CREATE TABLE IF NOT EXISTS char_results (
  batch_id TEXT NOT NULL,
  entry_id TEXT NOT NULL, pos INTEGER NOT NULL,
  char TEXT, initial_token TEXT, expected_token TEXT, source TEXT,
  rule_ids TEXT, conflict INTEGER, conflict_rules TEXT, resolution TEXT,
  aligned INTEGER, start REAL, end REAL, confidence REAL,
  tone_pred INTEGER, segment_pinyin TEXT, segment_score REAL,
  expected_match INTEGER, decision TEXT, category TEXT, detail TEXT,
  PRIMARY KEY (batch_id, entry_id, pos)
);
CREATE TABLE IF NOT EXISTS revision_queue (
  batch_id TEXT NOT NULL,
  entry_id TEXT NOT NULL,
  categories TEXT, evidence_json TEXT,
  PRIMARY KEY (batch_id, entry_id)
);
CREATE TABLE IF NOT EXISTS published (
  entry_id TEXT PRIMARY KEY,
  batch_id TEXT, conclusion TEXT, recommendation TEXT,
  basis_categories TEXT, decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_entry_history ON entry_results(entry_id);
CREATE INDEX IF NOT EXISTS idx_char_entry ON char_results(entry_id);
"""


class AuditStore:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def record_batch(self, batch: dict[str, Any], entries: list[dict],
                     chars: list[dict], queue: list[dict], publish: bool = False,
                     decided_at: str = "") -> None:
        cur = self.conn
        cur.execute(
            "INSERT OR REPLACE INTO batches(batch_id,created_at,input_dir,seed,preset,entries,chars,manifest_json,summary_json)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (batch["batch_id"], decided_at, batch.get("input_dir"), batch.get("seed"),
             batch.get("preset"), batch.get("entries"), batch.get("chars"),
             json.dumps(batch.get("manifest", {}), ensure_ascii=False),
             json.dumps(batch.get("summary", {}), ensure_ascii=False)))
        for e in entries:
            cur.execute(
                "INSERT OR REPLACE INTO entry_results(batch_id,entry_id,title,author,conclusion,"
                "consistent,revise,recommendation,basis_categories,mismatch_categories,"
                "mismatch_count,undecidable_count,aligned_count,char_count,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (batch["batch_id"], e["entry_id"], e.get("title"), e.get("author"),
                 e["conclusion"], int(e["consistent"]), int(e["revise"]), e["recommendation"],
                 json.dumps(e.get("basis_categories", []), ensure_ascii=False),
                 json.dumps(e.get("mismatch_categories", {}), ensure_ascii=False),
                 len(e.get("mismatch_positions", [])), len(e.get("undecidable_positions", [])),
                 e.get("aligned_count"), e.get("total_chars"), decided_at))
        for c in chars:
            al = c.get("alignment", {}) or {}
            ac = c.get("acoustic") or {}
            cur.execute(
                "INSERT OR REPLACE INTO char_results(batch_id,entry_id,pos,char,initial_token,"
                "expected_token,source,rule_ids,conflict,conflict_rules,resolution,aligned,"
                "start,end,confidence,tone_pred,segment_pinyin,segment_score,expected_match,"
                "decision,category,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (batch["batch_id"], c["entry_id"], c["pos"], c["char"],
                 c.get("initial", {}).get("token") if isinstance(c.get("initial"), dict) else c.get("initial_token"),
                 c.get("expected_token"), c.get("source"),
                 json.dumps(c.get("rule_ids", []), ensure_ascii=False),
                 int(c.get("conflict", False)),
                 json.dumps(c.get("conflict_rules", []), ensure_ascii=False),
                 c.get("resolution"), int(al.get("aligned", False)),
                 al.get("start"), al.get("end"), al.get("confidence"),
                 ac.get("tone_pred"), ac.get("segment_pinyin"), ac.get("segment_score"),
                 int(ac.get("expected_match", False)) if ac else 0,
                 c.get("decision"), c.get("category"), c.get("detail")))
        for q in queue:
            cur.execute(
                "INSERT OR REPLACE INTO revision_queue(batch_id,entry_id,categories,evidence_json)"
                " VALUES(?,?,?,?)",
                (batch["batch_id"], q["entry_id"],
                 json.dumps(q.get("basis_categories", []), ensure_ascii=False),
                 json.dumps(q.get("basis_evidence", []), ensure_ascii=False)))
            if publish:
                cur.execute(
                    "INSERT OR REPLACE INTO published(entry_id,batch_id,conclusion,recommendation,"
                    "basis_categories,decided_at) VALUES(?,?,?,?,?,?)",
                    (q["entry_id"], batch["batch_id"], "ANNOTATION_REVISION",
                     "REVISE_ANNOTATION",
                     json.dumps(q.get("basis_categories", []), ensure_ascii=False), decided_at))
        if publish:
            for e in entries:
                if e["entry_id"] not in {q["entry_id"] for q in queue}:
                    cur.execute(
                        "INSERT OR REPLACE INTO published(entry_id,batch_id,conclusion,recommendation,"
                        "basis_categories,decided_at) VALUES(?,?,?,?,?,?)",
                        (e["entry_id"], batch["batch_id"], e["conclusion"], e["recommendation"],
                         json.dumps(e.get("basis_categories", []), ensure_ascii=False), decided_at))
        self.conn.commit()

    def history(self, entry_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT batch_id,created_at,conclusion,consistent,recommendation,basis_categories,"
            "mismatch_count,undecidable_count,aligned_count,char_count FROM entry_results "
            "WHERE entry_id=? ORDER BY created_at, batch_id", (entry_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["consistent"] = bool(d["consistent"])
            d["basis_categories"] = json.loads(d["basis_categories"] or "[]")
            out.append(d)
        return out

    def published(self, entry_id: str) -> Optional[dict]:
        r = self.conn.execute("SELECT * FROM published WHERE entry_id=?", (entry_id,)).fetchone()
        return dict(r) if r else None

    def entry_review(self, batch_id: str, entry_id: str) -> Optional[dict]:
        er = self.conn.execute(
            "SELECT * FROM entry_results WHERE batch_id=? AND entry_id=?",
            (batch_id, entry_id)).fetchone()
        if not er:
            return None
        chars = self.conn.execute(
            "SELECT * FROM char_results WHERE batch_id=? AND entry_id=? ORDER BY pos",
            (batch_id, entry_id)).fetchall()
        return {"entry": dict(er), "chars": [dict(c) for c in chars]}

    def batch_ids(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT batch_id FROM batches ORDER BY created_at")]
