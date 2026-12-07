"""SQLite 增量账目与诊断视图（业务要求 8）。

- 持久化逐终端逐层级估计、状态切换、冲突、缺口、任务裁决与承载余量；
- 账目按 ``config_digest`` 分版本存储，读取时校验存储采样率与当前配置摘要；
- 配置变更后旧摘要账目标记为 ``stale/expired``，不被静默覆盖；
- 提供 ``v_terminal_observability``、``v_gap_diagnosis``、``v_task_board`` 等视图。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config as C
from .inputs import Dataset, config_rate_index

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS config_versions (
    digest TEXT PRIMARY KEY,
    config_files TEXT,
    created_at TEXT,
    is_current INTEGER DEFAULT 0,
    note TEXT
);
CREATE TABLE IF NOT EXISTS load_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT, source_file TEXT, terminal_id TEXT, level TEXT,
    field_name TEXT, code TEXT, message TEXT, raw_json TEXT
);
CREATE TABLE IF NOT EXISTS normalized_events (
    event_id TEXT PRIMARY KEY,
    terminal_id TEXT, level TEXT, task_id TEXT,
    event_min INTEGER, event_ts TEXT, arrival_min INTEGER, arrival_ts TEXT,
    window_seq INTEGER
);
CREATE TABLE IF NOT EXISTS terminal_catalog (
    digest TEXT, terminal_id TEXT, terminal_name TEXT, gateway_id TEXT,
    supported_levels_json TEXT, capacity_units INTEGER, max_tasks INTEGER,
    report_duty REAL, backfill_capacity INTEGER, activity_factor REAL,
    neighbors_json TEXT,
    PRIMARY KEY (digest, terminal_id)
);
CREATE TABLE IF NOT EXISTS estimate_accounts (
    digest TEXT, task_id TEXT, terminal_id TEXT, level TEXT,
    observed_total INTEGER, estimate REAL, se REAL,
    ci_low REAL, ci_high REAL, ci_rel_halfwidth REAL,
    exact_full_sampling INTEGER, sample_size_weighted_rate REAL,
    window_seqs TEXT, rates_config_json TEXT, rates_effective_json TEXT,
    total_estimate REAL, total_ci_low REAL, total_ci_high REAL,
    gap_correction_point REAL,
    status TEXT DEFAULT 'active', row_version INTEGER DEFAULT 1,
    updated_at TEXT,
    PRIMARY KEY (digest, task_id)
);
CREATE TABLE IF NOT EXISTS link_segments (
    digest TEXT, terminal_id TEXT, segment_index INTEGER, state TEXT,
    start_min INTEGER, end_min INTEGER, start_ts TEXT, end_ts TEXT,
    duration_min INTEGER, sample_count INTEGER, arrival_count INTEGER,
    conflict_count INTEGER,
    PRIMARY KEY (digest, terminal_id, segment_index)
);
CREATE TABLE IF NOT EXISTS state_switches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT, terminal_id TEXT, t_min INTEGER, ts TEXT,
    from_state TEXT, to_state TEXT
);
CREATE TABLE IF NOT EXISTS conflict_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT, terminal_id TEXT, t_min INTEGER, sample_ts TEXT,
    link_state TEXT, arrival_count INTEGER, arrival_event_ids_json TEXT,
    resolution TEXT
);
CREATE TABLE IF NOT EXISTS gap_accounts (
    digest TEXT, gap_id TEXT, terminal_id TEXT, level TEXT, task_id TEXT,
    gap_start_min INTEGER, gap_end_min INTEGER, gap_start_ts TEXT, gap_end_ts TEXT,
    gap_duration_min INTEGER, adjacent_event_count INTEGER, adjacent_duration_min INTEGER,
    arrival_rate_per_min REAL, estimated_sampled_gap REAL, r_gap_effective REAL,
    rate_floor_effective REAL, gap_count_point REAL, gap_count_low REAL, gap_count_high REAL,
    backfill_capacity INTEGER, backfill_windows_json TEXT,
    unrecoverable_point REAL, unrecoverable_low REAL, unrecoverable_high REAL,
    unrecoverable_flag INTEGER,
    PRIMARY KEY (digest, gap_id, level)
);
CREATE TABLE IF NOT EXISTS unrecoverable_intervals (
    digest TEXT, gap_id TEXT, terminal_id TEXT,
    gap_start_ts TEXT, gap_end_ts TEXT, gap_start_min INTEGER, gap_end_min INTEGER,
    affected_levels_json TEXT, affected_tasks_json TEXT,
    unrecoverable_sampled_point REAL, reason TEXT,
    PRIMARY KEY (digest, gap_id)
);
CREATE TABLE IF NOT EXISTS task_decisions (
    digest TEXT, task_id TEXT, home_terminal TEXT, level TEXT, load_units INTEGER,
    decision TEXT, target_terminal TEXT, reason_codes_json TEXT, reason_text TEXT,
    basis_json TEXT, candidate_evaluations_json TEXT, target_capacity_json TEXT,
    status TEXT DEFAULT 'active', row_version INTEGER DEFAULT 1, updated_at TEXT,
    PRIMARY KEY (digest, task_id)
);
CREATE TABLE IF NOT EXISTS capacity_ledger (
    digest TEXT, terminal_id TEXT, terminal_name TEXT,
    capacity_units INTEGER, max_tasks INTEGER,
    baseline_units INTEGER, baseline_tasks INTEGER,
    migrated_out_units INTEGER, migrated_out_tasks INTEGER,
    migrated_in_units INTEGER, migrated_in_tasks INTEGER,
    final_used_units INTEGER, final_task_count INTEGER,
    margin_units INTEGER, margin_tasks INTEGER, within_capacity INTEGER,
    hosted_tasks TEXT,
    PRIMARY KEY (digest, terminal_id)
);
CREATE TABLE IF NOT EXISTS incremental_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT, event_ts TEXT, event_terminal TEXT, event_kind TEXT,
    scope_terminals_json TEXT, recomputed_keys_json TEXT,
    unchanged_decision_rows INTEGER, consistency TEXT, first_mismatch_json TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS account_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    digest TEXT, task_id TEXT, check_name TEXT, ok INTEGER, detail TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_switches_tid ON state_switches(digest, terminal_id);
CREATE INDEX IF NOT EXISTS idx_gaps_tid ON gap_accounts(digest, terminal_id);
CREATE INDEX IF NOT EXISTS idx_decisions_target ON task_decisions(digest, target_terminal);

CREATE VIEW IF NOT EXISTS v_terminal_observability AS
SELECT tc.digest, tc.terminal_id, tc.terminal_name, tc.gateway_id,
       tc.capacity_units, tc.max_tasks, tc.report_duty, tc.backfill_capacity,
       COALESCE(sw.switch_count, 0) AS switch_count,
       COALESCE(ls.lost_minutes, 0) AS lost_minutes,
       COALESCE(ls.intermittent_minutes, 0) AS intermittent_minutes,
       COALESCE(cf.conflict_count, 0) AS conflict_count,
       (SELECT l2.state FROM link_segments l2
         WHERE l2.digest = tc.digest AND l2.terminal_id = tc.terminal_id
         ORDER BY l2.segment_index DESC LIMIT 1) AS last_link_state
FROM terminal_catalog tc
JOIN config_versions cv ON cv.digest = tc.digest AND cv.is_current = 1
LEFT JOIN (SELECT digest, terminal_id,
                  SUM(CASE WHEN state='lost' THEN duration_min ELSE 0 END) AS lost_minutes,
                  SUM(CASE WHEN state='intermittent' THEN duration_min ELSE 0 END)
                      AS intermittent_minutes
           FROM link_segments GROUP BY digest, terminal_id) ls
       ON ls.digest = tc.digest AND ls.terminal_id = tc.terminal_id
LEFT JOIN (SELECT digest, terminal_id, COUNT(*) AS switch_count
           FROM state_switches GROUP BY digest, terminal_id) sw
       ON sw.digest = tc.digest AND sw.terminal_id = tc.terminal_id
LEFT JOIN (SELECT digest, terminal_id, COUNT(*) AS conflict_count
           FROM conflict_events GROUP BY digest, terminal_id) cf
       ON cf.digest = tc.digest AND cf.terminal_id = tc.terminal_id;

CREATE VIEW IF NOT EXISTS v_gap_diagnosis AS
SELECT g.digest, g.gap_id, g.terminal_id, g.level, g.task_id,
       g.gap_start_ts, g.gap_end_ts, g.gap_duration_min,
       g.arrival_rate_per_min, g.gap_count_point, g.gap_count_low, g.gap_count_high,
       g.rate_floor_effective, g.backfill_capacity, g.backfill_windows_json,
       g.unrecoverable_point, g.unrecoverable_low, g.unrecoverable_high,
       g.unrecoverable_flag
FROM gap_accounts g
JOIN config_versions cv ON cv.digest = g.digest AND cv.is_current = 1;

CREATE VIEW IF NOT EXISTS v_unrecoverable_intervals AS
SELECT u.digest, u.gap_id, u.terminal_id, u.gap_start_ts, u.gap_end_ts,
       u.affected_levels_json, u.affected_tasks_json, u.unrecoverable_sampled_point, u.reason
FROM unrecoverable_intervals u
JOIN config_versions cv ON cv.digest = u.digest AND cv.is_current = 1;

CREATE VIEW IF NOT EXISTS v_task_board AS
SELECT d.digest, d.task_id, d.home_terminal AS home_terminal, d.level,
       d.decision, d.target_terminal, d.reason_text,
       ch.final_used_units AS home_used_units, ch.margin_units AS home_margin_units,
       ch.final_task_count AS home_task_count, ch.margin_tasks AS home_margin_tasks,
       ct.final_used_units AS target_used_units, ct.margin_units AS target_margin_units,
       ct.final_task_count AS target_task_count, ct.margin_tasks AS target_margin_tasks
FROM task_decisions d
JOIN config_versions cv ON cv.digest = d.digest AND cv.is_current = 1
LEFT JOIN capacity_ledger ch
       ON ch.digest = d.digest AND ch.terminal_id = d.home_terminal
LEFT JOIN capacity_ledger ct
       ON ct.digest = d.digest AND ct.terminal_id = d.target_terminal;

CREATE VIEW IF NOT EXISTS v_current_ledger AS
SELECT 'estimate' AS account_type, task_id AS key_id, decision AS status, digest
FROM task_decisions
UNION ALL
SELECT 'estimate', task_id, status, digest FROM estimate_accounts;

CREATE VIEW IF NOT EXISTS v_stale_accounts AS
SELECT digest, task_id, status, row_version, updated_at FROM estimate_accounts
WHERE status = 'stale'
UNION ALL
SELECT digest, task_id, status, row_version, updated_at FROM task_decisions
WHERE status = 'stale';
"""


def now_ts() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


class Ledger:
    def __init__(self, db_path: str | Path | None = None, fresh: bool = True):
        self.db_path = Path(db_path) if db_path else C.DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if fresh and self.db_path.exists():
            self.db_path.unlink()
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute("INSERT INTO meta(key,value) VALUES(?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, str(value)))
        self.conn.commit()

    def register_config(self, ds: Dataset, note: str = "", current: bool = True) -> None:
        if current:
            self.conn.execute("UPDATE config_versions SET is_current=0")
        self.conn.execute(
            "INSERT INTO config_versions(digest, config_files, created_at, is_current, note) "
            "VALUES(?,?,?,?,?) ON CONFLICT(digest) DO UPDATE SET "
            "config_files=excluded.config_files, is_current=excluded.is_current, "
            "note=excluded.note",
            (ds.config_digest, json.dumps(ds.config_files, ensure_ascii=False),
             now_ts(), 1 if current else 0, note))
        self.conn.commit()

    def current_digest(self) -> str | None:
        row = self.conn.execute("SELECT digest FROM config_versions WHERE is_current=1 "
                                 "ORDER BY created_at DESC LIMIT 1").fetchone()
        return row["digest"] if row else None

    def insert_load_errors(self, ds: Dataset) -> None:
        self.conn.executemany(
            "INSERT INTO load_errors(digest,source_file,terminal_id,level,field_name,"
            "code,message,raw_json) VALUES(?,?,?,?,?,?,?,?)",
            [(ds.config_digest, e.source_file, e.terminal_id, e.level, e.field_name,
              e.code, e.message, json.dumps(e.raw, ensure_ascii=False))
             for e in ds.load_errors])
        self.conn.commit()

    def insert_normalized(self, norm_events: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO normalized_events(event_id,terminal_id,level,task_id,"
            "event_min,event_ts,arrival_min,arrival_ts,window_seq) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            [(e["event_id"], e["terminal_id"], e["level"], e["task_id"], e["event_min"],
              e["event_ts"], e["arrival_min"], e["arrival_ts"], e["window_seq"])
             for e in norm_events])
        self.conn.commit()

    def insert_terminal_catalog(self, ds: Dataset) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO terminal_catalog(digest,terminal_id,terminal_name,"
            "gateway_id,supported_levels_json,capacity_units,max_tasks,report_duty,"
            "backfill_capacity,activity_factor,neighbors_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [(ds.config_digest, tid, t["terminal_name"], t["gateway_id"],
              json.dumps(t["supported_levels"], ensure_ascii=False), t["capacity_units"],
              t["max_tasks"], t["report_duty"], t["backfill_capacity"],
              t["activity_factor"], json.dumps(ds.neighbors.get(tid, [])))
             for tid, t in sorted(ds.terminals.items())])
        self.conn.commit()

    def upsert_full_result(self, ds: Dataset, result: dict[str, Any],
                           status: str = "active", row_version: int = 1) -> None:
        d = ds.config_digest
        ts = now_ts()
        totals = result.get("totals", {})
        self.conn.executemany(
            "INSERT OR REPLACE INTO estimate_accounts(digest,task_id,terminal_id,level,"
            "observed_total,estimate,se,ci_low,ci_high,ci_rel_halfwidth,"
            "exact_full_sampling,sample_size_weighted_rate,window_seqs,"
            "rates_config_json,rates_effective_json,total_estimate,total_ci_low,"
            "total_ci_high,gap_correction_point,status,row_version,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(d, tid, r["terminal_id"], r["level"], r["observed_total"], r["estimate"],
              r["se"], r["ci_low"], r["ci_high"], r["ci_rel_halfwidth"],
              1 if r["exact_full_sampling"] else 0, r["sample_size_weighted_rate"],
              json.dumps(r["window_seqs"]),
              json.dumps({w["window_seq"]: w["rate_config"] for w in r["window_synthesis"]}),
              json.dumps({w["window_seq"]: round(w["rate_effective"], 6)
                          for w in r["window_synthesis"]}),
              totals.get(tid, {}).get("total_estimate", r["estimate"]),
              totals.get(tid, {}).get("total_ci_low", r["ci_low"]),
              totals.get(tid, {}).get("total_ci_high", r["ci_high"]),
              totals.get(tid, {}).get("gap_correction_point", 0.0),
              status, row_version, ts)
             for tid, r in sorted(result["recon"].items())])

        self.conn.executemany(
            "INSERT OR REPLACE INTO link_segments(digest,terminal_id,segment_index,state,"
            "start_min,end_min,start_ts,end_ts,duration_min,sample_count,"
            "arrival_count,conflict_count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            [(d, seg["terminal_id"], seg["segment_index"], seg["state"],
              seg["start_min"], seg["end_min"], seg["start_ts"], seg["end_ts"],
              seg["duration_min"], seg["sample_count"], seg["arrival_count"],
              seg["conflict_count"])
             for ass in result["link"]["assessments"].values()
             for seg in ass["segments"]])
        self.conn.execute("DELETE FROM state_switches WHERE digest=?", (d,))
        self.conn.executemany(
            "INSERT INTO state_switches(digest,terminal_id,t_min,ts,from_state,to_state) "
            "VALUES(?,?,?,?,?,?)",
            [(d, s["terminal_id"], s["t_min"], s["ts"], s["from_state"], s["to_state"])
             for s in result["link"]["switches"]])
        self.conn.execute("DELETE FROM conflict_events WHERE digest=?", (d,))
        self.conn.executemany(
            "INSERT INTO conflict_events(digest,terminal_id,t_min,sample_ts,link_state,"
            "arrival_count,arrival_event_ids_json,resolution) VALUES(?,?,?,?,?,?,?,?)",
            [(d, c["terminal_id"], c["t_min"], c["sample_ts"], c["link_state"],
              c["arrival_count"], json.dumps(c["arrival_event_ids"], ensure_ascii=False),
              c["resolution"]) for c in result["link"]["conflicts"]])

        self.conn.executemany(
            "INSERT OR REPLACE INTO gap_accounts(digest,gap_id,terminal_id,level,task_id,"
            "gap_start_min,gap_end_min,gap_start_ts,gap_end_ts,gap_duration_min,"
            "adjacent_event_count,adjacent_duration_min,arrival_rate_per_min,"
            "estimated_sampled_gap,r_gap_effective,rate_floor_effective,"
            "gap_count_point,gap_count_low,gap_count_high,backfill_capacity,"
            "backfill_windows_json,unrecoverable_point,unrecoverable_low,"
            "unrecoverable_high,unrecoverable_flag) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(d, g["gap_id"], g["terminal_id"], g["level"], g["task_id"],
              g["gap_start_min"], g["gap_end_min"], g["gap_start_ts"], g["gap_end_ts"],
              g["gap_duration_min"], g["adjacent_event_count"], g["adjacent_duration_min"],
              g["arrival_rate_per_min"], g["estimated_sampled_gap"], g["r_gap_effective"],
              g["rate_floor_effective"], g["gap_count_point"], g["gap_count_low"],
              g["gap_count_high"], g["backfill_capacity"],
              json.dumps(g["backfill_windows"], ensure_ascii=False),
              g["unrecoverable_point"], g["unrecoverable_low"], g["unrecoverable_high"],
              1 if g["unrecoverable_flag"] else 0)
             for g in result["gaps"]["gap_records"]])
        self.conn.executemany(
            "INSERT OR REPLACE INTO unrecoverable_intervals(digest,gap_id,terminal_id,"
            "gap_start_ts,gap_end_ts,gap_start_min,gap_end_min,affected_levels_json,"
            "affected_tasks_json,unrecoverable_sampled_point,reason) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [(d, g["gap_id"], g["terminal_id"], g["gap_start_ts"], g["gap_end_ts"],
              g["gap_start_min"], g["gap_end_min"],
              json.dumps(g["affected_levels"], ensure_ascii=False),
              json.dumps(g["affected_tasks"], ensure_ascii=False),
              g["unrecoverable_sampled_point"], g["reason"])
             for g in result["gaps"]["unrecoverable_intervals"]])

        self.conn.executemany(
            "INSERT OR REPLACE INTO task_decisions(digest,task_id,home_terminal,level,"
            "load_units,decision,target_terminal,reason_codes_json,reason_text,"
            "basis_json,candidate_evaluations_json,target_capacity_json,status,"
            "row_version,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(d, tid, dec["terminal_id"], dec["level"], dec["load_units"],
              dec["decision"], dec["target_terminal"],
              json.dumps(dec["reason_codes"], ensure_ascii=False), dec["reason_text"],
              json.dumps(dec["basis"], ensure_ascii=False, default=str),
              json.dumps(dec["candidate_evaluations"], ensure_ascii=False, default=str),
              json.dumps(dec["target_capacity"], ensure_ascii=False, default=str),
              status, row_version, ts)
             for tid, dec in sorted(result["decisions"].items())])
        self.conn.executemany(
            "INSERT OR REPLACE INTO capacity_ledger(digest,terminal_id,terminal_name,"
            "capacity_units,max_tasks,baseline_units,baseline_tasks,"
            "migrated_out_units,migrated_out_tasks,migrated_in_units,migrated_in_tasks,"
            "final_used_units,final_task_count,margin_units,margin_tasks,"
            "within_capacity,hosted_tasks) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(d, r["terminal_id"], r["terminal_name"], r["capacity_units"],
              r["max_tasks"], r["baseline_units"], r["baseline_tasks"],
              r["migrated_out_units"], r["migrated_out_tasks"], r["migrated_in_units"],
              r["migrated_in_tasks"], r["final_used_units"], r["final_task_count"],
              r["margin_units"], r["margin_tasks"], 1 if r["within_capacity"] else 0,
              r["hosted_tasks"]) for r in result["capacity_ledger"]])
        self.conn.commit()

    def apply_scope_update(self, ds: Dataset, scope: list[str],
                          scope_recon: dict[str, dict[str, Any]],
                          scope_gaps: list[dict[str, Any]],
                          scope_decisions: dict[str, dict[str, Any]],
                          event: dict[str, Any], consistency: dict[str, Any],
                          unchanged_decision_rows: int) -> int:
        """链路恢复事件触发的作用域增量 UPSERT（其余行不动，版本号递增）。"""
        d = ds.config_digest
        ts = now_ts()
        scope_tids = set(scope)
        for task_id, r in scope_recon.items():
            self.conn.execute(
                "INSERT INTO estimate_accounts(digest,task_id,terminal_id,level,"
                "observed_total,estimate,se,ci_low,ci_high,ci_rel_halfwidth,"
                "exact_full_sampling,sample_size_weighted_rate,window_seqs,"
                "rates_config_json,rates_effective_json,total_estimate,total_ci_low,"
                "total_ci_high,gap_correction_point,status,row_version,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'active',1,?) "
                "ON CONFLICT(digest,task_id) DO UPDATE SET "
                "observed_total=excluded.observed_total, estimate=excluded.estimate, "
                "se=excluded.se, ci_low=excluded.ci_low, ci_high=excluded.ci_high, "
                "ci_rel_halfwidth=excluded.ci_rel_halfwidth, "
                "exact_full_sampling=excluded.exact_full_sampling, "
                "sample_size_weighted_rate=excluded.sample_size_weighted_rate, "
                "window_seqs=excluded.window_seqs, rates_config_json=excluded.rates_config_json, "
                "rates_effective_json=excluded.rates_effective_json, "
                "total_estimate=excluded.total_estimate, "
                "total_ci_low=excluded.total_ci_low, total_ci_high=excluded.total_ci_high, "
                "gap_correction_point=excluded.gap_correction_point, status='active', "
                "row_version=estimate_accounts.row_version+1, updated_at=excluded.updated_at",
                (d, task_id, r["terminal_id"], r["level"], r["observed_total"], r["estimate"],
                 r["se"], r["ci_low"], r["ci_high"], r["ci_rel_halfwidth"],
                 1 if r["exact_full_sampling"] else 0, r["sample_size_weighted_rate"],
                 json.dumps(r["window_seqs"]),
                 json.dumps({w["window_seq"]: w["rate_config"] for w in r["window_synthesis"]}),
                 json.dumps({w["window_seq"]: round(w["rate_effective"], 6)
                             for w in r["window_synthesis"]}),
                 r["estimate"], r["ci_low"], r["ci_high"], 0.0, ts))
        for task_id, dec in scope_decisions.items():
            self.conn.execute(
                "INSERT INTO task_decisions(digest,task_id,home_terminal,level,load_units,"
                "decision,target_terminal,reason_codes_json,reason_text,basis_json,"
                "candidate_evaluations_json,target_capacity_json,status,row_version,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'active',1,?) "
                "ON CONFLICT(digest,task_id) DO UPDATE SET "
                "home_terminal=excluded.home_terminal, level=excluded.level, "
                "load_units=excluded.load_units, decision=excluded.decision, "
                "target_terminal=excluded.target_terminal, "
                "reason_codes_json=excluded.reason_codes_json, reason_text=excluded.reason_text, "
                "basis_json=excluded.basis_json, "
                "candidate_evaluations_json=excluded.candidate_evaluations_json, "
                "target_capacity_json=excluded.target_capacity_json, status='active', "
                "row_version=task_decisions.row_version+1, updated_at=excluded.updated_at",
                (d, task_id, dec["terminal_id"], dec["level"], dec["load_units"],
                 dec["decision"], dec["target_terminal"],
                 json.dumps(dec["reason_codes"], ensure_ascii=False), dec["reason_text"],
                 json.dumps(dec["basis"], ensure_ascii=False, default=str),
                 json.dumps(dec["candidate_evaluations"], ensure_ascii=False, default=str),
                 json.dumps(dec["target_capacity"], ensure_ascii=False, default=str), ts))
        for g in scope_gaps:
            self.conn.execute(
                "INSERT OR REPLACE INTO gap_accounts(digest,gap_id,terminal_id,level,"
                "task_id,gap_start_min,gap_end_min,gap_start_ts,gap_end_ts,"
                "gap_duration_min,adjacent_event_count,adjacent_duration_min,"
                "arrival_rate_per_min,estimated_sampled_gap,r_gap_effective,"
                "rate_floor_effective,gap_count_point,gap_count_low,gap_count_high,"
                "backfill_capacity,backfill_windows_json,unrecoverable_point,"
                "unrecoverable_low,unrecoverable_high,unrecoverable_flag) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d, g["gap_id"], g["terminal_id"], g["level"], g["task_id"],
                 g["gap_start_min"], g["gap_end_min"], g["gap_start_ts"], g["gap_end_ts"],
                 g["gap_duration_min"], g["adjacent_event_count"], g["adjacent_duration_min"],
                 g["arrival_rate_per_min"], g["estimated_sampled_gap"], g["r_gap_effective"],
                 g["rate_floor_effective"], g["gap_count_point"], g["gap_count_low"],
                 g["gap_count_high"], g["backfill_capacity"],
                 json.dumps(g["backfill_windows"], ensure_ascii=False),
                 g["unrecoverable_point"], g["unrecoverable_low"], g["unrecoverable_high"],
                 1 if g["unrecoverable_flag"] else 0))
        self.conn.execute(
            "INSERT INTO incremental_runs(digest,event_ts,event_terminal,event_kind,"
            "scope_terminals_json,recomputed_keys_json,unchanged_decision_rows,"
            "consistency,first_mismatch_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (d, event.get("ts", ""), event["terminal_id"], event["kind"],
             json.dumps(scope, ensure_ascii=False),
             json.dumps(sorted(scope_recon.keys()), ensure_ascii=False),
             unchanged_decision_rows, 1 if consistency.get("consistent") else 0,
             json.dumps(consistency.get("first_mismatch"), ensure_ascii=False, default=str),
             now_ts()))
        self.conn.commit()
        return self.conn.execute("SELECT COUNT(*) c FROM incremental_runs").fetchone()["c"]

    def mark_digest_stale(self, digest: str, reason: str) -> int:
        n1 = self.conn.execute(
            "UPDATE estimate_accounts SET status='stale', updated_at=? "
            "WHERE digest=? AND status='active'", (now_ts(), digest)).rowcount
        n2 = self.conn.execute(
            "UPDATE task_decisions SET status='stale', updated_at=? "
            "WHERE digest=? AND status='active'", (now_ts(), digest)).rowcount
        self.conn.execute("UPDATE config_versions SET is_current=0, note=note||? "
                          "WHERE digest=?", (f" | expired: {reason}", digest))
        self.conn.commit()
        return int(n1 + n2)

    def integrity_check(self, ds: Dataset) -> list[dict[str, Any]]:
        """读取时校验：当前摘要账目存储的采样率必须与配置文件一致。"""
        digest = self.current_digest() or ds.config_digest
        rate_index = config_rate_index(ds)
        mismatches = []
        rows = self.conn.execute(
            "SELECT task_id, rates_config_json FROM estimate_accounts WHERE digest=?",
            (digest,)).fetchall()
        for row in rows:
            stored = {int(k): float(v) for k, v in json.loads(row["rates_config_json"]).items()}
            expected = rate_index.get(row["task_id"], {})
            for seq, rate in expected.items():
                if seq not in stored or abs(stored[seq] - float(rate)) > 1e-9:
                    mismatches.append({"digest": digest, "task_id": row["task_id"],
                                       "window_seq": seq, "stored_rate": stored.get(seq),
                                       "config_rate": rate})
            self.conn.execute(
                "INSERT INTO account_audit(digest,task_id,check_name,ok,detail,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (digest, row["task_id"], "stored_sample_rate_vs_config",
                 0 if any(m["task_id"] == row["task_id"] for m in mismatches) else 1,
                 json.dumps({"stored": stored, "expected": expected}, ensure_ascii=False),
                 now_ts()))
        self.conn.commit()
        return mismatches

    def table_counts(self) -> dict[str, int]:
        tables = ["meta", "config_versions", "load_errors", "normalized_events",
                  "terminal_catalog", "estimate_accounts", "link_segments",
                  "state_switches", "conflict_events", "gap_accounts",
                  "unrecoverable_intervals", "task_decisions", "capacity_ledger",
                  "incremental_runs", "account_audit"]
        return {t: self.conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
                for t in tables}

    def fetch_view(self, view: str, limit: int | None = None) -> list[dict[str, Any]]:
        sql = f"SELECT * FROM {view}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [dict(r) for r in self.conn.execute(sql).fetchall()]
