"""本地持久化存储（SQLite）：逐条意见依据、悬空评价、持有者归属与判定结论。"""

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS opinions (
    run_id TEXT, feedback_id TEXT, sentence_idx INTEGER,
    category TEXT, material TEXT, target_text TEXT,
    opinion TEXT, op_start INTEGER, op_end INTEGER,
    polarity0 INTEGER, intensity0 REAL,
    negated INTEGER, polarity INTEGER, intensity REAL,
    holder TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS dangling (
    run_id TEXT, feedback_id TEXT, sentence_idx INTEGER,
    opinion TEXT, reason_code TEXT, candidate TEXT, holder TEXT,
    polarity INTEGER, intensity REAL
);
CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT, category TEXT, material TEXT,
    pos_count INTEGER, neg_count INTEGER, neu_count INTEGER,
    mean_intensity REAL, neg_mean_intensity REAL,
    decision TEXT, rule TEXT, holders TEXT
);
CREATE INDEX IF NOT EXISTS idx_opinions_cat ON opinions(category);
CREATE INDEX IF NOT EXISTS idx_decisions_cat ON decisions(category);
"""


class Store:
    def __init__(self, db_path):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA)

    def save_run(self, results, summary, run_id=None):
        run_id = run_id or time.strftime("run-%Y%m%d-%H%M%S")
        cur = self.conn.cursor()
        cur.execute("INSERT INTO runs VALUES (?, ?)", (run_id, time.strftime("%Y-%m-%d %H:%M:%S")))
        for res in results:
            for t in res["targets"]:
                cur.execute(
                    "INSERT INTO opinions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, t["feedback_id"], t["sentence_idx"], t["category"], t["material"],
                     t["target_text"], t["opinion"], t["op_start"], t["op_end"],
                     t["polarity0"], t["intensity0"], int(t["negated"]),
                     t["polarity"], t["intensity"], t["holder"], t["source"]))
            for d in res["dangling"]:
                cur.execute(
                    "INSERT INTO dangling VALUES (?,?,?,?,?,?,?,?,?)",
                    (run_id, d["feedback_id"], d["sentence_idx"], d["opinion"],
                     d["reason_code"], d.get("candidate"), d["holder"],
                     d["polarity"], d["intensity"]))
        for s in summary:
            cur.execute(
                "INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, s["category"], s["material"], s["pos_count"], s["neg_count"],
                 s["neu_count"], s["mean_intensity"], s["neg_mean_intensity"],
                 s["decision"], s["rule"], json.dumps(s["holders"], ensure_ascii=False)))
        self.conn.commit()
        return run_id

    def history_by_category(self, category):
        """按构件类别回看历史批次的判定依据。"""
        cur = self.conn.cursor()
        decisions = cur.execute(
            "SELECT run_id, category, material, pos_count, neg_count, neu_count,"
            " mean_intensity, decision, rule FROM decisions WHERE category=?"
            " ORDER BY run_id", (category,)).fetchall()
        opinions = cur.execute(
            "SELECT run_id, feedback_id, opinion, polarity, intensity, holder, source"
            " FROM opinions WHERE category=? ORDER BY run_id", (category,)).fetchall()
        cols_d = ["run_id", "category", "material", "pos_count", "neg_count", "neu_count",
                  "mean_intensity", "decision", "rule"]
        cols_o = ["run_id", "feedback_id", "opinion", "polarity", "intensity", "holder", "source"]
        return ([dict(zip(cols_d, r)) for r in decisions],
                [dict(zip(cols_o, r)) for r in opinions])

    def close(self):
        self.conn.close()
