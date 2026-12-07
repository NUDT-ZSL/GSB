"""SQLite verification ledger with registry-set fingerprint isolation.

Every CLI run is stored as one ``runs`` row with fingerprints of the version
registry set and the sample files.  All result rows carry ``run_id``; query
helpers default to the current run only, so a changed version-registry set
never mixes old accounts with new verification results.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    samples_dir TEXT NOT NULL,
    out_dir TEXT NOT NULL,
    registry_fingerprint TEXT NOT NULL,
    relations_fingerprint TEXT NOT NULL,
    answers_fingerprint TEXT NOT NULL,
    sample_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'current',
    citation_count INTEGER NOT NULL,
    ruled_count INTEGER NOT NULL,
    gap_count INTEGER NOT NULL,
    truth_passed INTEGER NOT NULL,
    note TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS version_timeline (
    run_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    doc_type TEXT,
    title TEXT,
    version_no TEXT NOT NULL,
    version_label TEXT,
    effective_from TEXT NOT NULL,
    effective_to TEXT,
    open_ended INTEGER NOT NULL,
    clause_count INTEGER NOT NULL,
    sort_order INTEGER NOT NULL,
    PRIMARY KEY (run_id, doc_id, version_no)
);

CREATE TABLE IF NOT EXISTS relation_checks (
    run_id TEXT NOT NULL,
    rel_id TEXT NOT NULL,
    citing_doc_id TEXT NOT NULL,
    cited_doc_id TEXT NOT NULL,
    citation_time TEXT NOT NULL,
    citing_version TEXT,
    citing_interval TEXT,
    connectable INTEGER NOT NULL,
    conflict_start TEXT,
    conflict_end TEXT,
    conflict_detail TEXT,
    PRIMARY KEY (run_id, rel_id)
);

CREATE TABLE IF NOT EXISTS citations (
    run_id TEXT NOT NULL,
    citation_id TEXT NOT NULL,
    answer_id TEXT,
    target_doc_id TEXT,
    doc_id TEXT NOT NULL,
    answer_version TEXT,
    cited_position TEXT,
    citation_time TEXT,
    claim TEXT,
    adjudication_status TEXT,
    gap_cause TEXT,
    gap_cause_label TEXT,
    first_break_record_id TEXT,
    first_break_rel_id TEXT,
    adjudicated_version TEXT,
    adjudicated_interval TEXT,
    ruling_basis TEXT,
    chain_terminal_version TEXT,
    chain_drift INTEGER,
    consistency TEXT,
    version_mismatch INTEGER,
    interval_unconnectable INTEGER,
    mismatch_reason TEXT,
    support_label TEXT,
    coverage_ratio REAL,
    covered_units INTEGER,
    total_units INTEGER,
    support_reason TEXT,
    coverage_evidence TEXT,
    suggestion_kind TEXT,
    suggestion_action TEXT,
    suggestion_target_version TEXT,
    suggestion_interval TEXT,
    suggestion_basis TEXT,
    requires_reword INTEGER,
    expected_version TEXT,
    expected_support TEXT,
    truth_passed INTEGER,
    PRIMARY KEY (run_id, citation_id)
);

CREATE TABLE IF NOT EXISTS hops (
    run_id TEXT NOT NULL,
    citation_id TEXT NOT NULL,
    hop_order INTEGER NOT NULL,
    rel_id TEXT NOT NULL,
    from_doc_id TEXT,
    to_doc_id TEXT,
    relation_time TEXT,
    citing_version_at_time TEXT,
    matched_version TEXT,
    matched_interval TEXT,
    hit_basis TEXT,
    anomaly_flag TEXT,
    anomaly_reason TEXT,
    edge_connectable INTEGER,
    edge_conflict_start TEXT,
    edge_conflict_end TEXT,
    terminal_support_label TEXT,
    terminal_support_evidence TEXT,
    PRIMARY KEY (run_id, citation_id, hop_order)
);

CREATE TABLE IF NOT EXISTS gap_diagnostics (
    run_id TEXT NOT NULL,
    citation_id TEXT NOT NULL,
    cause TEXT NOT NULL,
    cause_label TEXT,
    first_break_record_id TEXT,
    first_break_rel_id TEXT,
    detail TEXT,
    PRIMARY KEY (run_id, citation_id)
);

CREATE TABLE IF NOT EXISTS suggestions (
    run_id TEXT NOT NULL,
    citation_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    action TEXT,
    target_version TEXT,
    interval_start TEXT,
    interval_end TEXT,
    hit_basis TEXT,
    requires_reword INTEGER,
    PRIMARY KEY (run_id, citation_id)
);

CREATE INDEX IF NOT EXISTS idx_citations_article ON citations(run_id, doc_id);
CREATE INDEX IF NOT EXISTS idx_citations_consistency ON citations(run_id, consistency);
CREATE INDEX IF NOT EXISTS idx_hops_citation ON hops(run_id, citation_id);
CREATE INDEX IF NOT EXISTS idx_gap_cause ON gap_diagnostics(run_id, cause);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Ledger:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def current_run_id(self) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'current_run_id'"
        ).fetchone()
        return row["value"] if row else None

    def registry_fingerprint_guard(self, registry_fingerprint: str) -> dict[str, Any]:
        previous = self.conn.execute(
            "SELECT run_id, registry_fingerprint, created_at FROM runs "
            "WHERE registry_fingerprint IS NOT NULL ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        previous_meta = self.conn.execute(
            "SELECT value FROM meta WHERE key = 'registry_fingerprint'"
        ).fetchone()
        previous_fp = previous_meta["value"] if previous_meta else (
            previous["registry_fingerprint"] if previous else None
        )
        changed = previous_fp is not None and previous_fp != registry_fingerprint
        return {
            "previous_registry_fingerprint": previous_fp,
            "current_registry_fingerprint": registry_fingerprint,
            "registry_set_changed": bool(changed),
            "previous_run_id": previous["run_id"] if previous else None,
        }

    def write_run(
        self,
        *,
        samples_dir: Path,
        out_dir: Path,
        fingerprints: dict[str, str],
        result: dict[str, Any],
        truth_report: dict[str, Any] | None,
        expected_truth: dict[str, dict[str, Any]] | None = None,
    ) -> str:
        run_id = uuid.uuid4().hex[:12]
        now = _now_iso()
        guard = self.registry_fingerprint_guard(fingerprints["registry"])
        with self.conn:
            self.conn.execute("UPDATE runs SET status = 'archived' WHERE status = 'current'")
            self.conn.execute(
                """INSERT INTO runs (run_id, created_at, samples_dir, out_dir,
                   registry_fingerprint, relations_fingerprint, answers_fingerprint,
                   sample_fingerprint, status, citation_count, ruled_count, gap_count,
                   truth_passed, note)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?, ?, ?)""",
                (
                    run_id, now, str(samples_dir), str(out_dir),
                    fingerprints["registry"], fingerprints["relations"],
                    fingerprints["answers"], fingerprints["sample"],
                    result["summary_counts"]["citations_total"],
                    result["summary_counts"]["ruled"],
                    result["summary_counts"]["gaps"],
                    1 if (truth_report or {}).get("all_passed") else 0,
                    "版本集合变动，旧账目已归档隔离" if guard["registry_set_changed"] else "",
                ),
            )
            for sort_order, row in enumerate(result["timeline"]):
                self.conn.execute(
                    """INSERT INTO version_timeline (run_id, doc_id, doc_type, title,
                       version_no, version_label, effective_from, effective_to, open_ended,
                       clause_count, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, row["doc_id"], row["doc_type"], row["title"], row["version_no"],
                     row["version_label"], row["effective_from"], row["effective_to"],
                     1 if row["open_ended"] else 0, row["clause_count"], sort_order),
                )
            for check in result["relation_checks"]:
                self.conn.execute(
                    """INSERT INTO relation_checks (run_id, rel_id, citing_doc_id, cited_doc_id,
                       citation_time, citing_version, citing_interval, connectable,
                       conflict_start, conflict_end, conflict_detail)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, check["rel_id"], check["citing_doc_id"], check["cited_doc_id"],
                     check["citation_time"], check["citing_version"],
                     json.dumps(check["citing_interval"], ensure_ascii=False),
                     1 if check["connectable"] else 0, check["conflict_start"],
                     check["conflict_end"], check["failure_reason"]),
                )
            truth_by_cid = {}
            if truth_report:
                truth_by_cid = {item["citation_id"]: item for item in truth_report["checks"]}
            expected_truth = expected_truth or {}
            for verdict in result["citation_verdicts"]:
                support = verdict.get("support") or {}
                suggestion = verdict.get("suggestion") or {}
                truth_item = truth_by_cid.get(verdict["citation_id"])
                expected = expected_truth.get(verdict["citation_id"], {})
                self.conn.execute(
                    """INSERT INTO citations (run_id, citation_id, answer_id, target_doc_id,
                       doc_id, answer_version, cited_position, citation_time, claim,
                       adjudication_status, gap_cause, gap_cause_label, first_break_record_id,
                       first_break_rel_id, adjudicated_version, adjudicated_interval,
                       ruling_basis, chain_terminal_version, chain_drift, consistency,
                       version_mismatch, interval_unconnectable, mismatch_reason, support_label,
                       coverage_ratio, covered_units, total_units, support_reason,
                       coverage_evidence, suggestion_kind, suggestion_action,
                       suggestion_target_version, suggestion_interval, suggestion_basis,
                       requires_reword, expected_version, expected_support, truth_passed)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        run_id, verdict["citation_id"], verdict["answer_id"],
                        verdict["target_doc_id"], verdict["doc_id"], verdict["answer_version"],
                        str(verdict["cited_position"]), verdict["citation_time"], verdict["claim"],
                        verdict["adjudication_status"], verdict["gap_cause"],
                        verdict["gap_cause_label"], verdict["first_break_record_id"],
                        verdict["first_break_rel_id"], verdict["adjudicated_version"],
                        json.dumps(verdict["adjudicated_interval"], ensure_ascii=False)
                        if verdict["adjudicated_interval"] else None,
                        verdict["ruling_basis"], verdict["chain_terminal_version"],
                        1 if verdict["chain_drift"] else 0, verdict["consistency"],
                        1 if verdict["version_mismatch"] else 0,
                        1 if verdict["interval_unconnectable"] else 0,
                        verdict["mismatch_reason"], support.get("support_label"),
                        support.get("coverage_ratio"), support.get("covered_units"),
                        support.get("total_units"), support.get("support_reason"),
                        support.get("coverage_evidence"), suggestion.get("kind"),
                        suggestion.get("action"), suggestion.get("target_version"),
                        json.dumps(
                            [suggestion.get("interval_start"), suggestion.get("interval_end")],
                            ensure_ascii=False,
                        ) if suggestion else None,
                        suggestion.get("hit_basis"),
                        1 if suggestion.get("requires_reword") else 0,
                        expected.get("expected_version"), expected.get("expected_support"),
                        1 if (truth_item and truth_item["passed"]) else 0,
                    ),
                )
                terminal_label = support.get("support_label") if verdict["adjudicated_version"] else None
                terminal_evidence = support.get("coverage_evidence") if verdict["adjudicated_version"] else None
                for hop in verdict["hops"]:
                    is_terminal = hop["hop_order"] == len(verdict["hops"])
                    self.conn.execute(
                        """INSERT INTO hops (run_id, citation_id, hop_order, rel_id, from_doc_id,
                           to_doc_id, relation_time, citing_version_at_time, matched_version,
                           matched_interval, hit_basis, anomaly_flag, anomaly_reason,
                           edge_connectable, edge_conflict_start, edge_conflict_end,
                           terminal_support_label, terminal_support_evidence)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (run_id, verdict["citation_id"], hop["hop_order"], hop["rel_id"],
                         hop["from_doc_id"], hop["to_doc_id"], hop["relation_time"],
                         hop["citing_version_at_time"], hop["matched_version"],
                         json.dumps(hop["matched_interval"], ensure_ascii=False)
                         if hop["matched_interval"] else None,
                         hop["hit_basis"], hop["anomaly_flag"], hop["anomaly_reason"],
                         None if hop["edge_connectable"] is None else (1 if hop["edge_connectable"] else 0),
                         hop["edge_conflict_start"], hop["edge_conflict_end"],
                         terminal_label if is_terminal else None,
                         terminal_evidence if is_terminal else None),
                    )
            for item in result["gap_diagnostics"]["items"]:
                self.conn.execute(
                    """INSERT INTO gap_diagnostics (run_id, citation_id, cause, cause_label,
                       first_break_record_id, first_break_rel_id, detail)
                       VALUES (?,?,?,?,?,?,?)""",
                    (run_id, item["citation_id"], item["cause"], item["cause_label"],
                     item["first_break_record_id"], item["first_break_rel_id"], item["detail"]),
                )
            for suggestion in result["revision_suggestions"]:
                self.conn.execute(
                    """INSERT INTO suggestions (run_id, citation_id, kind, action, target_version,
                       interval_start, interval_end, hit_basis, requires_reword)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (run_id, suggestion["citation_id"], suggestion["kind"], suggestion["action"],
                     suggestion.get("target_version"), suggestion.get("interval_start"),
                     suggestion.get("interval_end"), suggestion.get("hit_basis"),
                     1 if suggestion.get("requires_reword") else 0),
                )
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('current_run_id', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (run_id,),
            )
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('registry_fingerprint', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (fingerprints["registry"],),
            )
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("legal-verify-ledger/v1",),
            )
        return run_id

    def list_runs(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        return [dict(row) for row in rows]

    def resolve_run_id(self, run_id: str | None) -> str:
        if run_id:
            row = self.conn.execute("SELECT run_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(f"账目 run_id 不存在：{run_id}")
            return run_id
        current = self.current_run_id()
        if current is None:
            raise KeyError("SQLite 账目中没有任何核验运行记录")
        return current

    def query_citation(self, citation_id: str, run_id: str | None = None) -> dict[str, Any]:
        resolved = self.resolve_run_id(run_id)
        row = self.conn.execute(
            "SELECT * FROM citations WHERE run_id = ? AND citation_id = ?",
            (resolved, citation_id),
        ).fetchone()
        if row is None:
            raise KeyError(f"引证 {citation_id} 在运行 {resolved} 中无账目记录")
        citation = dict(row)
        citation["adjudicated_interval"] = json.loads(citation["adjudicated_interval"]) if citation["adjudicated_interval"] else None
        hops = [dict(hop) for hop in self.conn.execute(
            "SELECT * FROM hops WHERE run_id = ? AND citation_id = ? ORDER BY hop_order",
            (resolved, citation_id),
        ).fetchall()]
        for hop in hops:
            hop["matched_interval"] = json.loads(hop["matched_interval"]) if hop["matched_interval"] else None
        suggestion = self.conn.execute(
            "SELECT * FROM suggestions WHERE run_id = ? AND citation_id = ?",
            (resolved, citation_id),
        ).fetchone()
        return {"run_id": resolved, "citation": citation, "hops": hops,
                "suggestion": dict(suggestion) if suggestion else None}

    def query_article(self, doc_id: str, run_id: str | None = None) -> dict[str, Any]:
        resolved = self.resolve_run_id(run_id)
        rows = [dict(row) for row in self.conn.execute(
            "SELECT citation_id, answer_id, target_doc_id, answer_version, cited_position, "
            "adjudication_status, gap_cause, adjudicated_version, consistency, "
            "interval_unconnectable, support_label, coverage_ratio, suggestion_kind, truth_passed "
            "FROM citations WHERE run_id = ? AND doc_id = ? ORDER BY citation_id",
            (resolved, doc_id),
        ).fetchall()]
        hop_counts = {
            row["citation_id"]: row["hop_count"]
            for row in self.conn.execute(
                "SELECT citation_id, COUNT(*) AS hop_count FROM hops WHERE run_id = ? "
                "GROUP BY citation_id", (resolved,)
            ).fetchall()
        }
        for row in rows:
            row["hop_count"] = hop_counts.get(row["citation_id"], 0)
        timeline = [dict(row) for row in self.conn.execute(
            "SELECT version_no, version_label, effective_from, effective_to, open_ended "
            "FROM version_timeline WHERE run_id = ? AND doc_id = ? ORDER BY sort_order",
            (resolved, doc_id),
        ).fetchall()]
        return {"run_id": resolved, "doc_id": doc_id, "timeline": timeline, "citations": rows}
