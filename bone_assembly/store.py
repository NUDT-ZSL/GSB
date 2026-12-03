"""Local persistent storage with run versions and retrieval.

SQLite holds fragment registry, versioned representations, per-run candidate
scores, geometric verdicts, groups and review lists.  Each pipeline run gets
a unique ``run_id`` and every result table is partitioned by run, so update
history is retained for handover.  JSON artifact snapshots are additionally
written under ``<output-dir>/runs/<run_id>/`` by the pipeline.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import jsonable


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class LocalStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "assembly.db"
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    mode TEXT NOT NULL,
                    batch_dir TEXT,
                    parent_run_id TEXT,
                    config_fingerprint TEXT,
                    n_batch_entries INTEGER DEFAULT 0,
                    n_new INTEGER DEFAULT 0,
                    n_changed INTEGER DEFAULT 0,
                    n_reused_reps INTEGER DEFAULT 0,
                    n_recomputed_pairs INTEGER DEFAULT 0,
                    n_carried_pairs INTEGER DEFAULT 0,
                    n_valid_fragments INTEGER DEFAULT 0,
                    n_error_fragments INTEGER DEFAULT 0,
                    n_groups INTEGER DEFAULT 0,
                    n_review INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'running',
                    summary_json TEXT
                );
                CREATE TABLE IF NOT EXISTS fragments (
                    fragment_id TEXT PRIMARY KEY,
                    layer TEXT,
                    find_spot_json TEXT,
                    cleaning_state TEXT,
                    image_path TEXT,
                    annotation_path TEXT,
                    image_sha256 TEXT,
                    annotation_sha256 TEXT,
                    content_hash TEXT,
                    status TEXT NOT NULL DEFAULT 'ok',
                    error_code TEXT,
                    error_message TEXT,
                    error_details_json TEXT,
                    rep_version INTEGER NOT NULL DEFAULT 0,
                    first_seen_run TEXT,
                    updated_run TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS representations (
                    fragment_id TEXT NOT NULL,
                    rep_version INTEGER NOT NULL,
                    run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (fragment_id, rep_version)
                );
                CREATE TABLE IF NOT EXISTS pair_scores (
                    run_id TEXT NOT NULL,
                    pair_key TEXT NOT NULL,
                    fragment_a TEXT NOT NULL,
                    fragment_b TEXT NOT NULL,
                    fused_similarity REAL,
                    selected_for_validation INTEGER,
                    carried INTEGER DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, pair_key)
                );
                CREATE TABLE IF NOT EXISTS verifications (
                    run_id TEXT NOT NULL,
                    pair_key TEXT NOT NULL,
                    fragment_a TEXT NOT NULL,
                    fragment_b TEXT NOT NULL,
                    pair_passed INTEGER NOT NULL,
                    edge_a_id TEXT,
                    edge_b_id TEXT,
                    violation_codes_json TEXT,
                    carried INTEGER DEFAULT 0,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, pair_key)
                );
                CREATE TABLE IF NOT EXISTS groups (
                    run_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    part_template_id TEXT,
                    part_name TEXT,
                    part_name_zh TEXT,
                    members_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, group_id)
                );
                CREATE TABLE IF NOT EXISTS reviews (
                    run_id TEXT NOT NULL,
                    fragment_id TEXT NOT NULL,
                    reasons_json TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, fragment_id)
                );
                CREATE INDEX IF NOT EXISTS idx_fragments_layer ON fragments(layer);
                CREATE INDEX IF NOT EXISTS idx_pair_scores_frag
                    ON pair_scores(run_id, fragment_a, fragment_b);
                CREATE INDEX IF NOT EXISTS idx_groups_part ON groups(run_id, part_template_id);
                """
            )

    # -- runs --------------------------------------------------------------
    def create_run(self, run_id: str, mode: str, batch_dir: str | None,
                   config_fingerprint: str, parent_run_id: str | None) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO runs(run_id, started_at, mode, batch_dir, parent_run_id,
                                   config_fingerprint, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'running')""",
                (run_id, utc_now_iso(), mode, str(batch_dir) if batch_dir else None,
                 parent_run_id, config_fingerprint),
            )

    def finish_run(self, run_id: str, stats: dict, summary: dict) -> None:
        with self._connect() as conn:
            conn.execute(
                """UPDATE runs SET finished_at=?, status='completed',
                   n_batch_entries=?, n_new=?, n_changed=?, n_reused_reps=?,
                   n_recomputed_pairs=?, n_carried_pairs=?, n_valid_fragments=?,
                   n_error_fragments=?, n_groups=?, n_review=?, summary_json=?
                   WHERE run_id=?""",
                (utc_now_iso(), stats.get("batch_entries", 0), stats.get("new", 0),
                 stats.get("changed", 0), stats.get("reused_reps", 0),
                 stats.get("recomputed_pairs", 0), stats.get("carried_pairs", 0),
                 stats.get("valid_fragments", 0), stats.get("error_fragments", 0),
                 stats.get("groups", 0), stats.get("review", 0),
                 json.dumps(jsonable(summary), ensure_ascii=False), run_id),
            )

    def list_runs(self, limit: int = 50) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY started_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_run_id(self) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT run_id FROM runs WHERE status='completed' "
                "ORDER BY started_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return row["run_id"] if row else None

    # -- fragments / representations ---------------------------------------
    def upsert_fragment(self, *, fragment_id: str, layer: str | None, find_spot: Any,
                        cleaning_state: str | None, image_path: str, annotation_path: str,
                        image_sha256: str | None, annotation_sha256: str | None,
                        content_hash: str, status: str, error: dict | None,
                        run_id: str) -> int:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT rep_version, first_seen_run FROM fragments WHERE fragment_id=?",
                (fragment_id,),
            ).fetchone()
            if existing is None:
                rep_version = 1 if status == "ok" else 0
                first_seen = run_id
            else:
                if status == "ok":
                    rep_version = int(existing["rep_version"]) + 1
                else:
                    rep_version = int(existing["rep_version"])
                first_seen = existing["first_seen_run"]
            conn.execute(
                """INSERT INTO fragments(fragment_id, layer, find_spot_json, cleaning_state,
                       image_path, annotation_path, image_sha256, annotation_sha256,
                       content_hash, status, error_code, error_message, error_details_json,
                       rep_version, first_seen_run, updated_run, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(fragment_id) DO UPDATE SET
                       layer=excluded.layer, find_spot_json=excluded.find_spot_json,
                       cleaning_state=excluded.cleaning_state, image_path=excluded.image_path,
                       annotation_path=excluded.annotation_path,
                       image_sha256=excluded.image_sha256,
                       annotation_sha256=excluded.annotation_sha256,
                       content_hash=excluded.content_hash, status=excluded.status,
                       error_code=excluded.error_code, error_message=excluded.error_message,
                       error_details_json=excluded.error_details_json,
                       rep_version=excluded.rep_version, updated_run=excluded.updated_run,
                       updated_at=excluded.updated_at""",
                (fragment_id, layer, json.dumps(jsonable(find_spot), ensure_ascii=False),
                 cleaning_state, image_path, annotation_path, image_sha256,
                 annotation_sha256, content_hash, status,
                 error.get("code") if error else None,
                 error.get("message") if error else None,
                 json.dumps(jsonable(error.get("details", {})), ensure_ascii=False) if error else None,
                 rep_version, first_seen, run_id, utc_now_iso()),
            )
        return rep_version

    def save_representation(self, fragment_id: str, rep_version: int, run_id: str, rep: dict) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT OR REPLACE INTO representations(fragment_id, rep_version, run_id,
                       created_at, payload_json) VALUES (?,?,?,?,?)""",
                (fragment_id, rep_version, run_id, utc_now_iso(),
                 json.dumps(jsonable(rep), ensure_ascii=False)),
            )

    def get_fragment(self, fragment_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM fragments WHERE fragment_id=?", (fragment_id,)
            ).fetchone()
        return dict(row) if row else None

    def all_fragments(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM fragments"
        args: tuple = ()
        if status:
            sql += " WHERE status=?"
            args = (status,)
        sql += " ORDER BY fragment_id"
        with self._connect() as conn:
            rows = conn.execute(sql, args).fetchall()
        return [dict(r) for r in rows]

    def layers(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT layer FROM fragments WHERE layer IS NOT NULL ORDER BY layer"
            ).fetchall()
        return [r["layer"] for r in rows]

    def latest_representation(self, fragment_id: str) -> dict | None:
        frag = self.get_fragment(fragment_id)
        if frag is None or not frag["rep_version"]:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json FROM representations WHERE fragment_id=? AND rep_version=?",
                (fragment_id, frag["rep_version"]),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def representation_history(self, fragment_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT rep_version, run_id, created_at FROM representations "
                "WHERE fragment_id=? ORDER BY rep_version", (fragment_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- per-run result tables --------------------------------------------
    def save_pair_rows(self, run_id: str, rows: list[dict], carried_keys: set[str] | None = None) -> None:
        carried_keys = carried_keys or set()
        with self._connect() as conn:
            for row in rows:
                conn.execute(
                    """INSERT OR REPLACE INTO pair_scores(run_id, pair_key, fragment_a,
                           fragment_b, fused_similarity, selected_for_validation, carried,
                           payload_json) VALUES (?,?,?,?,?,?,?,?)""",
                    (run_id, row["pair_key"], row["fragment_a"], row["fragment_b"],
                     row["fused_similarity"], 1 if row.get("selected_for_validation") else 0,
                     1 if row["pair_key"] in carried_keys else 0,
                     json.dumps(jsonable(row), ensure_ascii=False)),
                )

    def load_pair_rows(self, run_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM pair_scores WHERE run_id=? ORDER BY pair_key",
                (run_id,),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def save_verifications(self, run_id: str, records: dict[str, dict],
                           carried_keys: set[str] | None = None) -> None:
        carried_keys = carried_keys or set()
        with self._connect() as conn:
            for key, rec in records.items():
                a, b = key.split("|", 1)
                best = rec.get("best") or {}
                codes = [v.get("code") for v in rec.get("violations", [])]
                conn.execute(
                    """INSERT OR REPLACE INTO verifications(run_id, pair_key, fragment_a,
                           fragment_b, pair_passed, edge_a_id, edge_b_id,
                           violation_codes_json, carried, payload_json)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, key, a, b, 1 if rec.get("pair_passed") else 0,
                     best.get("edge_a_id"), best.get("edge_b_id"),
                     json.dumps(codes, ensure_ascii=False),
                     1 if key in carried_keys else 0,
                     json.dumps(jsonable(rec), ensure_ascii=False)),
                )

    def load_verifications(self, run_id: str) -> dict[str, dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM verifications WHERE run_id=?", (run_id,)
            ).fetchall()
        out = {}
        for r in rows:
            rec = json.loads(r["payload_json"])
            out[rec.get("pair_key") or _key_from_rec(rec)] = rec
        return out

    def save_groups(self, run_id: str, groups: list[dict]) -> None:
        with self._connect() as conn:
            for g in groups:
                conn.execute(
                    """INSERT OR REPLACE INTO groups(run_id, group_id, status,
                           part_template_id, part_name, part_name_zh, members_json,
                           payload_json) VALUES (?,?,?,?,?,?,?,?)""",
                    (run_id, g["group_id"], g["status"], g.get("part_template_id"),
                     g.get("part_name"), g.get("part_name_zh"),
                     json.dumps(g["members"], ensure_ascii=False),
                     json.dumps(jsonable(g), ensure_ascii=False)),
                )

    def load_groups(self, run_id: str | None = None) -> list[dict]:
        run_id = run_id or self.latest_run_id()
        if run_id is None:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM groups WHERE run_id=? ORDER BY group_id", (run_id,)
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def save_reviews(self, run_id: str, reviews: list[dict]) -> None:
        with self._connect() as conn:
            for r in reviews:
                conn.execute(
                    """INSERT OR REPLACE INTO reviews(run_id, fragment_id, reasons_json,
                           payload_json) VALUES (?,?,?,?)""",
                    (run_id, r["fragment_id"],
                     json.dumps(r.get("reasons", []), ensure_ascii=False),
                     json.dumps(jsonable(r), ensure_ascii=False)),
                )

    def load_reviews(self, run_id: str | None = None) -> list[dict]:
        run_id = run_id or self.latest_run_id()
        if run_id is None:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM reviews WHERE run_id=? ORDER BY fragment_id",
                (run_id,),
            ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    # -- retrieval views ---------------------------------------------------
    def fragment_detail(self, fragment_id: str) -> dict | None:
        frag = self.get_fragment(fragment_id)
        if frag is None:
            return None
        frag["find_spot"] = json.loads(frag.pop("find_spot_json") or "{}")
        frag["error_details"] = json.loads(frag.pop("error_details_json") or "null")
        rep = self.latest_representation(fragment_id)
        run_id = self.latest_run_id()
        candidates = []
        verification = None
        group = None
        review = None
        if run_id:
            for row in self.load_pair_rows(run_id):
                if row["fragment_a"] == fragment_id or row["fragment_b"] == fragment_id:
                    other = row["fragment_b"] if row["fragment_a"] == fragment_id else row["fragment_a"]
                    my_rank = row.get("rank_a") if row["fragment_a"] == fragment_id else row.get("rank_b")
                    other_rank = row.get("rank_b") if row["fragment_a"] == fragment_id else row.get("rank_a")
                    candidates.append({
                        "my_rank": my_rank, "other_rank": other_rank,
                        "rank_a": row.get("rank_a"), "rank_b": row.get("rank_b"),
                        "fragment_id": other,
                        "fused_similarity": row["fused_similarity"],
                        "selected_for_validation": row.get("selected_for_validation"),
                    })
            verifs = self.load_verifications(run_id)
            for key, rec in verifs.items():
                a, b = key.split("|", 1)
                if fragment_id in (a, b):
                    if verification is None or rec.get("pair_passed"):
                        verification = rec
            for g in self.load_groups(run_id):
                if fragment_id in g["members"]:
                    group = {"group_id": g["group_id"], "status": g["status"],
                             "part_name_zh": g.get("part_name_zh"),
                             "part_template_id": g.get("part_template_id")}
            for r in self.load_reviews(run_id):
                if r["fragment_id"] == fragment_id:
                    review = r
        candidates.sort(key=lambda c: (c.get("my_rank") or 999, -(c["fused_similarity"] or 0)))
        return {
            "fragment": frag,
            "representation": rep,
            "representation_history": self.representation_history(fragment_id),
            "top_candidates": candidates[:15],
            "verification": verification,
            "group": group,
            "review": review,
            "latest_run_id": run_id,
        }

    def fragments_by_layer(self, layer: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT fragment_id, layer, cleaning_state, status, error_code, "
                "rep_version, updated_run FROM fragments WHERE layer=? ORDER BY fragment_id",
                (layer,),
            ).fetchall()
        return [dict(r) for r in rows]

    def groups_for_layer(self, layer: str) -> list[dict]:
        run_id = self.latest_run_id()
        if not run_id:
            return []
        layer_frags = {r["fragment_id"] for r in self.fragments_by_layer(layer)}
        out = []
        for g in self.load_groups(run_id):
            if layer_frags & set(g["members"]):
                out.append(g)
        return out


def _key_from_rec(rec: dict) -> str:
    return f"{rec.get('fragment_a')}|{rec.get('fragment_b')}"
