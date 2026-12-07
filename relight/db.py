"""SQLite persistence for runs, ledgers, attribution and evidence."""

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    artifact    TEXT NOT NULL,
    plan        TEXT NOT NULL,
    seed        INTEGER NOT NULL,
    created     TEXT NOT NULL,
    input_json  TEXT NOT NULL,
    input_hash  TEXT NOT NULL,
    summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS light_params (
    run_id INT, view TEXT, lamp TEXT,
    dir_x REAL, dir_y REAL, dir_z REAL,
    lux REAL, cct REAL, cw_r REAL, cw_g REAL, cw_b REAL,
    valid INT, reason TEXT
);
CREATE TABLE IF NOT EXISTS ledger (
    run_id INT, view TEXT, lamp TEXT,
    dir_x REAL, dir_y REAL, dir_z REAL,
    lux REAL, cct REAL, cw_r REAL, cw_g REAL, cw_b REAL,
    n_pixels INT, status TEXT
);
CREATE TABLE IF NOT EXISTS attribution (
    run_id INT, pair TEXT,
    shadow_angle_model_deg REAL, shadow_angle_acquired_deg REAL,
    shadow_angle_discrepancy_deg REAL,
    highlight_offset_model_m REAL, highlight_offset_acquired_m REAL,
    highlight_offset_discrepancy_m REAL,
    coverage REAL, n_common_points INT,
    mean_point_brightness_diff REAL,
    highlight_point_indices TEXT
);
CREATE TABLE IF NOT EXISTS ref_compare (
    run_id INT, view TEXT,
    ref_shadow_diff_deg REAL, ref_highlight_diff_px REAL
);
CREATE TABLE IF NOT EXISTS truth_check (
    run_id INT, view TEXT,
    lamp_dir_err_deg REAL, shadow_err_deg REAL, highlight_err_px REAL
);
CREATE TABLE IF NOT EXISTS suspicious (
    run_id INT, view TEXT, criterion TEXT,
    value REAL, threshold REAL,
    point_indices_json TEXT, lamps_json TEXT
);
CREATE TABLE IF NOT EXISTS normal_groups (
    run_id INT, group_id INT, n_pixels INT,
    measured REAL, analytic REAL, deviation REAL,
    dev_view TEXT, top_view TEXT, flagged INT
);
CREATE TABLE IF NOT EXISTS coverage (
    run_id INT, n_surface_points INT, n_fully_paired INT,
    n_insufficient INT, insufficient_json TEXT
);
CREATE TABLE IF NOT EXISTS images (
    run_id INT, view TEXT, kind TEXT, png BLOB
);
"""


def connect(path):
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def _j(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def insert_run(conn, artifact, plan, seed, input_summary, input_hash,
               summary):
    cur = conn.execute(
        "INSERT INTO runs(artifact, plan, seed, created, input_json,"
        " input_hash, summary_json) VALUES (?,?,?,?,?,?,?)",
        (artifact, plan, seed, time.strftime("%Y-%m-%dT%H:%M:%S"),
         _j(input_summary), input_hash, _j(summary)))
    return cur.lastrowid


def insert_light_params(conn, run_id, tables):
    for view, table in tables.items():
        for e in table:
            w = e["cct_weight"]
            conn.execute(
                "INSERT INTO light_params VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, view, e["lamp"], *e["direction"], e["lux"],
                 e["cct"] if e["cct"] is not None else -1.0,
                 w[0], w[1], w[2], int(e["valid"]), e["reason"]))


def insert_ledger(conn, run_id, ledger_rows):
    for e in ledger_rows:
        w = e["cct_weight"]
        conn.execute(
            "INSERT INTO ledger VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, e["view"], e["lamp"], *e["direction"], e["lux"],
             e["cct"] if e["cct"] is not None else -1.0,
             w[0], w[1], w[2], e["n_pixels"], e["status"]))


def insert_attribution(conn, run_id, pair_rows):
    for r in pair_rows:
        conn.execute(
            "INSERT INTO attribution VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, r["pair"], r["shadow_angle_model_deg"],
             r["shadow_angle_acquired_deg"],
             r["shadow_angle_discrepancy_deg"],
             r["highlight_offset_model_m"],
             r["highlight_offset_acquired_m"],
             r["highlight_offset_discrepancy_m"],
             r["coverage"], r["n_common_points"],
             r["mean_point_brightness_diff"],
             _j(r["highlight_point_indices"])))


def insert_ref_compare(conn, run_id, rows):
    for r in rows:
        conn.execute(
            "INSERT INTO ref_compare VALUES (?,?,?,?)",
            (run_id, r["view"], r["ref_shadow_diff_deg"],
             r["ref_highlight_diff_px"]))


def insert_truth_check(conn, run_id, rows):
    for r in rows:
        conn.execute(
            "INSERT INTO truth_check VALUES (?,?,?,?,?)",
            (run_id, r["view"], r["lamp_dir_err_deg"],
             r["shadow_err_deg"], r["highlight_err_px"]))


def insert_suspicious(conn, run_id, evidence):
    for ev in evidence:
        conn.execute(
            "INSERT INTO suspicious VALUES (?,?,?,?,?,?,?)",
            (run_id, ev["view"], ev["criterion"], ev["value"],
             ev["threshold"], _j(ev["point_indices"]), _j(ev["lamps"])))


def insert_normal_groups(conn, run_id, rows):
    for r in rows:
        conn.execute(
            "INSERT INTO normal_groups VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, r["group_id"], r["n_pixels"], r["measured"],
             r["analytic"], r["deviation"], r["dev_view"], r["top_view"],
             int(r["flagged"])))


def insert_coverage(conn, run_id, cov):
    conn.execute(
        "INSERT INTO coverage VALUES (?,?,?,?,?)",
        (run_id, cov["n_surface_points"], cov["n_fully_paired"],
         cov["n_insufficient"], _j(cov["insufficient_indices"])))


def insert_image(conn, run_id, view, kind, png):
    conn.execute("INSERT INTO images VALUES (?,?,?,?)",
                 (run_id, view, kind, sqlite3.Binary(png)))


def latest_run(conn, artifact, plan):
    row = conn.execute(
        "SELECT run_id, seed, input_json, input_hash, summary_json"
        " FROM runs WHERE artifact=? AND plan=?"
        " ORDER BY run_id DESC LIMIT 1", (artifact, plan)).fetchone()
    if row is None:
        raise SystemExit(f"no run stored for artifact={artifact} plan={plan}")
    return {"run_id": row[0], "seed": row[1],
            "input": json.loads(row[2]), "input_hash": row[3],
            "summary": json.loads(row[4])}


def fetch_all(conn, table, run_id):
    cur = conn.execute(f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid",
                       (run_id,))
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]
