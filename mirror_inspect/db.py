"""SQLite 检测结果持久化与历史回看。"""
from __future__ import annotations

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS mirrors (
    mirror_id TEXT PRIMARY KEY,
    seed INTEGER,
    created_at REAL,
    config_json TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    mirror_id TEXT,
    kind TEXT,
    started_at REAL,
    config_json TEXT,
    status TEXT,
    n_rays INTEGER,
    n_valid INTEGER
);
CREATE TABLE IF NOT EXISTS ray_results (
    run_id INTEGER,
    ray_id INTEGER,
    field INTEGER,
    opd REAL,
    phase REAL,
    status TEXT,
    error_code TEXT,
    error_msg TEXT
);
CREATE TABLE IF NOT EXISTS zernike_coeffs (
    run_id INTEGER,
    term_index INTEGER,
    name TEXT,
    coeff REAL,
    theory REAL,
    abs_err REAL
);
CREATE TABLE IF NOT EXISTS metrics (
    run_id INTEGER,
    key TEXT,
    value REAL
);
CREATE TABLE IF NOT EXISTS renders (
    run_id INTEGER,
    path TEXT,
    sha256 TEXT,
    params_json TEXT
);
CREATE TABLE IF NOT EXISTS errors (
    run_id INTEGER,
    code TEXT,
    context_json TEXT
);
CREATE TABLE IF NOT EXISTS mirror_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mirror_id TEXT,
    version INTEGER,
    region_json TEXT,
    note TEXT,
    created_at REAL
);
"""


class ResultDB:
    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def register_mirror(self, cfg):
        self.conn.execute(
            "INSERT OR REPLACE INTO mirrors VALUES (?,?,?,?)",
            (cfg.mirror_id, cfg.seed, time.time(), cfg.to_json()))
        self.conn.commit()

    def start_run(self, cfg, kind, status, n_rays, n_valid):
        cur = self.conn.execute(
            "INSERT INTO runs (mirror_id, kind, started_at, config_json, status,"
            " n_rays, n_valid) VALUES (?,?,?,?,?,?,?)",
            (cfg.mirror_id, kind, time.time(), cfg.to_json(), status,
             n_rays, n_valid))
        self.conn.commit()
        return cur.lastrowid

    def save_rays(self, run_id, results):
        self.conn.executemany(
            "INSERT INTO ray_results VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, r["ray_id"], r["field"], r["opd"], r["phase"],
              r["status"],
              r["error"]["code"] if r["error"] else None,
              r["error"]["reason"] if r["error"] else None)
             for r in results])
        self.conn.commit()

    def save_zernike(self, run_id, coeffs, theory, names):
        self.conn.executemany(
            "INSERT INTO zernike_coeffs VALUES (?,?,?,?,?,?)",
            [(run_id, j + 1, names[j], float(coeffs[j]),
              float(theory[j]) if theory is not None else None,
              abs(float(coeffs[j]) - float(theory[j]))
              if theory is not None else None)
             for j in range(len(coeffs))])
        self.conn.commit()

    def save_metrics(self, run_id, metrics: dict):
        self.conn.executemany(
            "INSERT INTO metrics VALUES (?,?,?)",
            [(run_id, k, float(v)) for k, v in metrics.items()
             if v is not None])
        self.conn.commit()

    def save_render(self, run_id, path, sha256, params: dict):
        self.conn.execute(
            "INSERT INTO renders VALUES (?,?,?,?)",
            (run_id, path, sha256, json.dumps(params, sort_keys=True)))
        self.conn.commit()

    def save_error(self, run_id, code, context: dict):
        self.conn.execute(
            "INSERT INTO errors VALUES (?,?,?)",
            (run_id, code, json.dumps(context, sort_keys=True, default=str)))
        self.conn.commit()

    def add_mirror_version(self, mirror_id, region: dict, note):
        cur = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) FROM mirror_versions"
            " WHERE mirror_id=?", (mirror_id,))
        version = cur.fetchone()[0] + 1
        self.conn.execute(
            "INSERT INTO mirror_versions (mirror_id, version, region_json,"
            " note, created_at) VALUES (?,?,?,?,?)",
            (mirror_id, version, json.dumps(region, sort_keys=True), note,
             time.time()))
        self.conn.commit()
        return version

    def history(self, mirror_id):
        """按镜面编号回看历史检测记录。"""
        runs = self.conn.execute(
            "SELECT run_id, kind, started_at, status, n_rays, n_valid"
            " FROM runs WHERE mirror_id=? ORDER BY run_id",
            (mirror_id,)).fetchall()
        out = []
        for run_id, kind, started, status, n_rays, n_valid in runs:
            metrics = dict(self.conn.execute(
                "SELECT key, value FROM metrics WHERE run_id=?",
                (run_id,)).fetchall())
            renders = self.conn.execute(
                "SELECT path, sha256 FROM renders WHERE run_id=?",
                (run_id,)).fetchall()
            zern = self.conn.execute(
                "SELECT term_index, name, coeff, theory, abs_err"
                " FROM zernike_coeffs WHERE run_id=? ORDER BY term_index",
                (run_id,)).fetchall()
            errs = self.conn.execute(
                "SELECT code, context_json FROM errors WHERE run_id=?",
                (run_id,)).fetchall()
            out.append({
                "run_id": run_id, "kind": kind, "started_at": started,
                "status": status, "n_rays": n_rays, "n_valid": n_valid,
                "metrics": metrics,
                "renders": [{"path": p, "sha256": s} for p, s in renders],
                "zernike": [
                    {"term": t, "name": n, "coeff": c, "theory": th,
                     "abs_err": e} for t, n, c, th, e in zern],
                "errors": [{"code": c, "context": json.loads(cx)}
                           for c, cx in errs],
            })
        versions = self.conn.execute(
            "SELECT version, region_json, note, created_at"
            " FROM mirror_versions WHERE mirror_id=? ORDER BY version",
            (mirror_id,)).fetchall()
        return {"mirror_id": mirror_id, "runs": out, "versions": [
            {"version": v, "region": json.loads(r), "note": n,
             "created_at": t} for v, r, n, t in versions]}
