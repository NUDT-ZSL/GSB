"""SQLite 持久化：扣减账目、部分聚合快照（带版本）、首见键索引与核对报告。

- deductions         扣减账目，current=1 为当前有效版本，历史版本保留可回看；
- partial_snapshots  部分聚合快照，按 (批次号, 版本号) 组织，重写时版本号递增；
- key_index          去重键首见索引（首见批次号与数量），供增量同步复用；
- reports            同步核对报告（JSON）。
"""
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS deductions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    batch_id INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    site TEXT NOT NULL,
    material TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    reason TEXT NOT NULL,
    conflict INTEGER NOT NULL DEFAULT 0,
    first_batch_id INTEGER,
    current INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_deductions_batch ON deductions(batch_id, current);

CREATE TABLE IF NOT EXISTS partial_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    site TEXT NOT NULL,
    material TEXT NOT NULL,
    qty_sum INTEGER NOT NULL,
    event_count INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    UNIQUE (batch_id, version, site, material)
);
CREATE INDEX IF NOT EXISTS idx_snapshots_group
    ON partial_snapshots(site, material, batch_id);

CREATE TABLE IF NOT EXISTS key_index (
    terminal_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    batch_id INTEGER NOT NULL,
    quantity INTEGER NOT NULL,
    PRIMARY KEY (terminal_id, event_seq)
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    report_json TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    def next_run_id(self, kind):
        row = self.conn.execute(
            "SELECT COUNT(*) FROM reports WHERE kind = ?", (kind,)).fetchone()
        return f"{kind}-{row[0] + 1}"

    def replace_deductions(self, run_id, batch_ids, rows):
        """重建指定批次的扣减账目：旧版本置为历史，写入当前版本。"""
        ids = list(batch_ids)
        if ids:
            marks = ",".join("?" for _ in ids)
            self.conn.execute(
                f"UPDATE deductions SET current = 0 "
                f"WHERE current = 1 AND batch_id IN ({marks})", ids)
        self.conn.executemany(
            "INSERT INTO deductions (run_id, batch_id, terminal_id, event_seq,"
            " site, material, quantity, reason, conflict, first_batch_id,"
            " current) VALUES (?,?,?,?,?,?,?,?,?,?,1)",
            [(run_id, r["batch_id"], r["terminal_id"], r["event_seq"],
              r["site"], r["material"], r["quantity"], r["reason"],
              1 if r["conflict"] else 0, r["first_batch_id"])
             for r in rows])
        self.conn.commit()

    def deductions_for_batch(self, batch_id, current_only=True):
        sql = ("SELECT run_id, batch_id, terminal_id, event_seq, site, material,"
               " quantity, reason, conflict, first_batch_id, current"
               " FROM deductions WHERE batch_id = ?")
        if current_only:
            sql += " AND current = 1"
        sql += " ORDER BY event_seq, id"
        cols = ["run_id", "batch_id", "terminal_id", "event_seq", "site",
                "material", "quantity", "reason", "conflict", "first_batch_id",
                "current"]
        return [dict(zip(cols, row)) for row in
                self.conn.execute(sql, (batch_id,)).fetchall()]

    def deduction_summary(self):
        sql = ("SELECT batch_id, reason, COUNT(*), SUM(quantity)"
               " FROM deductions WHERE current = 1"
               " GROUP BY batch_id, reason ORDER BY batch_id, reason")
        return [{"batch_id": b, "reason": r, "count": c, "quantity": q}
                for b, r, c, q in self.conn.execute(sql).fetchall()]

    def save_snapshot(self, run_id, batch_id, cells):
        """写入某批次部分聚合的新版本，返回版本号。"""
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM partial_snapshots"
            " WHERE batch_id = ?", (batch_id,)).fetchone()
        version = row[0] + 1
        self.conn.executemany(
            "INSERT INTO partial_snapshots"
            " (batch_id, version, site, material, qty_sum, event_count, run_id)"
            " VALUES (?,?,?,?,?,?,?)",
            [(batch_id, version, site, material, qty, cnt, run_id)
             for (site, material), (qty, cnt) in sorted(cells.items())])
        self.conn.commit()
        return version

    def snapshot_versions(self, batch_id):
        rows = self.conn.execute(
            "SELECT DISTINCT version FROM partial_snapshots"
            " WHERE batch_id = ? ORDER BY version", (batch_id,)).fetchall()
        return [r[0] for r in rows]

    def snapshot_at(self, batch_id, version=None):
        """读取某批次指定版本（缺省最新版本）的部分聚合快照。"""
        if version is None:
            row = self.conn.execute(
                "SELECT MAX(version) FROM partial_snapshots WHERE batch_id = ?",
                (batch_id,)).fetchone()
            version = row[0]
            if version is None:
                return None, {}
        rows = self.conn.execute(
            "SELECT site, material, qty_sum, event_count FROM partial_snapshots"
            " WHERE batch_id = ? AND version = ? ORDER BY site, material",
            (batch_id, version)).fetchall()
        return version, {(s, m): [q, c] for s, m, q, c in rows}

    def latest_snapshots(self):
        """所有批次最新版本快照：{批次号: {(站点, 物资编码): [数量和, 计数]}}。"""
        rows = self.conn.execute(
            "SELECT p.batch_id, p.site, p.material, p.qty_sum, p.event_count"
            " FROM partial_snapshots p"
            " JOIN (SELECT batch_id, MAX(version) AS v FROM partial_snapshots"
            "       GROUP BY batch_id) latest"
            "   ON p.batch_id = latest.batch_id AND p.version = latest.v"
        ).fetchall()
        out = {}
        for bid, site, material, qty, cnt in rows:
            out.setdefault(bid, {})[(site, material)] = [qty, cnt]
        return out

    def replace_key_index(self, batch_ids, batch_keys):
        """重建指定批次的首见键索引；batch_ids 为 None 时全量重建。"""
        if batch_ids is None:
            self.conn.execute("DELETE FROM key_index")
        else:
            ids = list(batch_ids)
            if ids:
                marks = ",".join("?" for _ in ids)
                self.conn.execute(
                    f"DELETE FROM key_index WHERE batch_id IN ({marks})", ids)
        self.conn.executemany(
            "INSERT OR REPLACE INTO key_index"
            " (terminal_id, event_seq, batch_id, quantity) VALUES (?,?,?,?)",
            [(key[0], key[1], bid, qty)
             for bid, keys in batch_keys.items() for key, qty in keys.items()])
        self.conn.commit()

    def key_index(self):
        rows = self.conn.execute(
            "SELECT terminal_id, event_seq, batch_id, quantity"
            " FROM key_index").fetchall()
        return {(t, s): (b, q) for t, s, b, q in rows}

    def save_report(self, run_id, kind, report):
        self.conn.execute(
            "INSERT INTO reports (run_id, kind, created_at, report_json)"
            " VALUES (?,?,?,?)",
            (run_id, kind, datetime.now(timezone.utc).isoformat(),
             json.dumps(report, ensure_ascii=False)))
        self.conn.commit()

    def latest_report(self, kind=None):
        sql = "SELECT run_id, kind, created_at, report_json FROM reports"
        args = ()
        if kind:
            sql += " WHERE kind = ?"
            args = (kind,)
        sql += " ORDER BY id DESC LIMIT 1"
        row = self.conn.execute(sql, args).fetchone()
        if not row:
            return None
        return {"run_id": row[0], "kind": row[1], "created_at": row[2],
                "report": json.loads(row[3])}
