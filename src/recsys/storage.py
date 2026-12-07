"""SQLite 持久化：覆盖清单、缺口归因、补足建议与推荐明细。

同一服务点多次运行按批次号区分，批次号在服务点内自增，历史记录不覆盖。
另提供按主题回看历次批次覆盖变化的查询接口。
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .coverage import CoverageReport
from .recall import Candidate
from .rerank import RankedItem

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    site_id         TEXT NOT NULL,
    site_batch_no   INTEGER NOT NULL,
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    demand_text     TEXT NOT NULL,
    demand_themes   TEXT NOT NULL,
    config_json     TEXT NOT NULL,
    UNIQUE(site_id, site_batch_no)
);

CREATE TABLE IF NOT EXISTS recommendations (
    batch_id            INTEGER NOT NULL,
    site_id             TEXT NOT NULL,
    rank_no             INTEGER NOT NULL,
    resource_id         TEXT NOT NULL,
    base_score          REAL NOT NULL,
    coldstart_bonus     REAL NOT NULL,
    effective_score     REAL NOT NULL,
    marginal_gain       REAL NOT NULL,
    final_score         REAL NOT NULL,
    newly_covered_themes TEXT NOT NULL,
    routes              TEXT NOT NULL,
    is_cold_start       INTEGER NOT NULL,
    PRIMARY KEY (batch_id, rank_no),
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE TABLE IF NOT EXISTS theme_coverage (
    batch_id        INTEGER NOT NULL,
    site_id         TEXT NOT NULL,
    theme           TEXT NOT NULL,
    covered         INTEGER NOT NULL,
    resource_ids    TEXT NOT NULL,
    rank_nos        TEXT NOT NULL,
    PRIMARY KEY (batch_id, theme),
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE TABLE IF NOT EXISTS gap_attribution (
    batch_id                    INTEGER NOT NULL,
    site_id                     TEXT NOT NULL,
    theme                       TEXT NOT NULL,
    cause                       TEXT NOT NULL,
    eligible_match_count        INTEGER NOT NULL,
    out_of_constraint_count     INTEGER NOT NULL,
    max_base_score              REAL,
    top_resource_id             TEXT,
    routes_seen                 TEXT NOT NULL,
    suggestion                  TEXT NOT NULL,
    PRIMARY KEY (batch_id, theme),
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE TABLE IF NOT EXISTS recall_evidence (
    batch_id        INTEGER NOT NULL,
    site_id         TEXT NOT NULL,
    resource_id     TEXT NOT NULL,
    route           TEXT NOT NULL,
    demand_theme    TEXT NOT NULL,
    matched_theme   TEXT NOT NULL,
    PRIMARY KEY (batch_id, resource_id, route, demand_theme, matched_theme),
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE INDEX IF NOT EXISTS idx_coverage_theme
    ON theme_coverage(theme, site_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_gap_theme
    ON gap_attribution(theme, batch_id);
"""


class RecommendationStore:
    """覆盖记录持久化仓库。"""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def next_batch_no(self, conn: sqlite3.Connection, site_id: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(site_batch_no), 0) + 1 AS next_no "
            "FROM batches WHERE site_id = ?",
            (site_id,),
        ).fetchone()
        return int(row["next_no"])

    def persist(
        self,
        demand_text: str,
        config: dict,
        ranked: list[RankedItem],
        report: CoverageReport,
        candidates: list[Candidate],
    ) -> int:
        """写入一个新批次，返回服务点内批次号。"""
        with self._connect() as conn:
            site_batch_no = self.next_batch_no(conn, report.site_id)
            cursor = conn.execute(
                "INSERT INTO batches (site_id, site_batch_no, demand_text, "
                "demand_themes, config_json) VALUES (?, ?, ?, ?, ?)",
                (
                    report.site_id,
                    site_batch_no,
                    demand_text,
                    json.dumps(list(report.demand_themes), ensure_ascii=False),
                    json.dumps(config, ensure_ascii=False),
                ),
            )
            batch_id = int(cursor.lastrowid)

            conn.executemany(
                "INSERT INTO recommendations (batch_id, site_id, rank_no, resource_id, "
                "base_score, coldstart_bonus, effective_score, marginal_gain, final_score, "
                "newly_covered_themes, routes, is_cold_start) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        batch_id,
                        report.site_id,
                        item.rank,
                        item.resource_id,
                        item.base_score,
                        item.coldstart_bonus,
                        item.effective_score,
                        item.marginal_gain,
                        item.final_score,
                        "|".join(item.newly_covered_themes),
                        "|".join(item.routes),
                        int(item.is_cold_start),
                    )
                    for item in ranked
                ],
            )

            conn.executemany(
                "INSERT INTO theme_coverage (batch_id, site_id, theme, covered, "
                "resource_ids, rank_nos) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (
                        batch_id,
                        report.site_id,
                        item.theme,
                        int(item.covered),
                        "|".join(item.resource_ids),
                        "|".join(str(rank) for rank in item.ranks),
                    )
                    for item in report.coverage
                ],
            )

            conn.executemany(
                "INSERT INTO gap_attribution (batch_id, site_id, theme, cause, "
                "eligible_match_count, out_of_constraint_count, max_base_score, "
                "top_resource_id, routes_seen, suggestion) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        batch_id,
                        report.site_id,
                        gap.theme,
                        gap.cause,
                        gap.eligible_match_count,
                        gap.out_of_constraint_count,
                        gap.max_base_score,
                        gap.top_resource_id,
                        "|".join(gap.routes_seen),
                        gap.suggestion,
                    )
                    for gap in report.gaps
                ],
            )

            evidence_rows = []
            for candidate in candidates:
                for evidence in candidate.routes:
                    evidence_rows.append(
                        (
                            batch_id,
                            report.site_id,
                            candidate.resource_id,
                            evidence.route,
                            evidence.demand_theme,
                            evidence.matched_theme,
                        )
                    )
            conn.executemany(
                "INSERT OR IGNORE INTO recall_evidence (batch_id, site_id, resource_id, "
                "route, demand_theme, matched_theme) VALUES (?, ?, ?, ?, ?, ?)",
                evidence_rows,
            )
            return site_batch_no

    def theme_history(self, theme: str, site_id: str | None = None) -> list[dict]:
        """按主题回看历次批次的覆盖变化（可限定服务点）。"""
        sql = (
            "SELECT b.site_id, b.site_batch_no, b.created_at, c.theme, c.covered, "
            "c.resource_ids, c.rank_nos, g.cause, g.eligible_match_count, "
            "g.max_base_score, g.suggestion "
            "FROM theme_coverage c "
            "JOIN batches b ON b.batch_id = c.batch_id "
            "LEFT JOIN gap_attribution g ON g.batch_id = c.batch_id AND g.theme = c.theme "
            "WHERE c.theme = ? "
        )
        params: list = [theme]
        if site_id:
            sql += "AND b.site_id = ? "
            params.append(site_id)
        sql += "ORDER BY b.site_id, b.site_batch_no"
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def list_batches(self, site_id: str | None = None) -> list[dict]:
        sql = (
            "SELECT batch_id, site_id, site_batch_no, created_at, demand_themes "
            "FROM batches"
        )
        params: list = []
        if site_id:
            sql += " WHERE site_id = ?"
            params.append(site_id)
        sql += " ORDER BY site_id, site_batch_no"
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def get_recommendations(self, site_id: str, site_batch_no: int) -> list[dict]:
        sql = (
            "SELECT r.* FROM recommendations r "
            "JOIN batches b ON b.batch_id = r.batch_id "
            "WHERE b.site_id = ? AND b.site_batch_no = ? ORDER BY r.rank_no"
        )
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, (site_id, site_batch_no)).fetchall()]
