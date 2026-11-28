from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .util import ensure_dir, stable_hash


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL UNIQUE,
    label TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status = 'published'),
    published_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    artifact_root TEXT NOT NULL,
    content_sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS patch_records (
    snapshot_id TEXT NOT NULL,
    patch_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    hole_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    transform_json TEXT NOT NULL,
    params_json TEXT NOT NULL,
    operation_sequence_json TEXT NOT NULL,
    coverage_area REAL NOT NULL,
    boundary_vertex_count INTEGER NOT NULL,
    interior_vertex_count INTEGER NOT NULL,
    metadata_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, patch_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS displacement_regions (
    snapshot_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    operation_sequence_json TEXT NOT NULL,
    sources_json TEXT NOT NULL,
    stats_json TEXT NOT NULL,
    values_file TEXT NOT NULL,
    raw_values_file TEXT NOT NULL,
    final_values_file TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, region_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS displacement_sources (
    snapshot_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    operation_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    map_resolution INTEGER NOT NULL,
    params_json TEXT NOT NULL,
    layer_file TEXT NOT NULL,
    layer_sha256 TEXT NOT NULL,
    layer_stats_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, region_id, sequence),
    FOREIGN KEY (snapshot_id, region_id)
        REFERENCES displacement_regions(snapshot_id, region_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stitch_edges (
    snapshot_id TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    patch_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    vertex_a INTEGER NOT NULL,
    vertex_b INTEGER NOT NULL,
    midpoint_json TEXT NOT NULL,
    normal_angle_deg REAL NOT NULL,
    raw_normal_angle_deg REAL NOT NULL,
    threshold_deg REAL NOT NULL,
    over_threshold INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, edge_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS diagnostics (
    snapshot_id TEXT NOT NULL,
    diagnostic_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    patch_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    kind TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    position_json TEXT NOT NULL,
    normal_angle_deg REAL NOT NULL,
    displacement_delta REAL NOT NULL,
    over_threshold INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, diagnostic_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS report_conflicts (
    snapshot_id TEXT NOT NULL,
    conflict_id TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, conflict_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS renders (
    snapshot_id TEXT NOT NULL,
    view_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    image_file TEXT NOT NULL,
    image_sha256 TEXT NOT NULL,
    depth_file TEXT NOT NULL,
    normal_file TEXT NOT NULL,
    band_mask_file TEXT NOT NULL,
    visible_regions_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    reused_from_snapshot TEXT,
    PRIMARY KEY (snapshot_id, view_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recompute_history (
    snapshot_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    kind TEXT NOT NULL,
    changed_json TEXT NOT NULL,
    affected_regions_json TEXT NOT NULL,
    reused_regions_json TEXT NOT NULL,
    affected_views_json TEXT NOT NULL,
    reused_views_json TEXT NOT NULL,
    max_displacement_delta REAL,
    max_normal_delta REAL,
    tolerance REAL,
    verification_passed INTEGER,
    created_at TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, event_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS snapshot_files (
    snapshot_id TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    role TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, relative_path),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS working_state (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    config_json TEXT NOT NULL,
    base_snapshot_id TEXT,
    staged_edits_json TEXT NOT NULL,
    dirty INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operation_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_patch_region ON patch_records(snapshot_id, region_id);
CREATE INDEX IF NOT EXISTS idx_diag_edge ON diagnostics(snapshot_id, edge_id);
CREATE INDEX IF NOT EXISTS idx_render_view ON renders(snapshot_id, view_id);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Repository:
    def __init__(self, db_path: str | Path, artifacts_root: str | Path):
        self.db_path = Path(db_path)
        self.artifacts_root = Path(artifacts_root)
        ensure_dir(self.db_path.parent)
        ensure_dir(self.artifacts_root)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def session(self):
        connection = self.connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.session() as connection:
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES (?, ?)",
                ("schema_version", "1.0"),
            )

    def next_sequence(self) -> int:
        with self.session() as connection:
            row = connection.execute("SELECT COALESCE(MAX(sequence), 0) + 1 AS n FROM snapshots").fetchone()
            return int(row["n"])

    def make_snapshot_id(self, config: dict) -> tuple[int, str]:
        sequence = self.next_sequence()
        digest = stable_hash(config)[:10]
        return sequence, f"snap_{sequence:04d}_{digest}"

    def _insert_json(self, connection: sqlite3.Connection, sql: str, params: tuple) -> None:
        connection.execute(sql, params)

    def publish(
        self,
        *,
        snapshot_id: str,
        sequence: int,
        label: str,
        config: dict,
        summary: dict,
        run_dir: str | Path,
        patch_records: list[dict],
        displacement_records: list[dict],
        stitch_edges: list[dict],
        diagnostics: list[dict],
        conflicts: list[dict],
        render_records: list[dict],
        recompute_history: list[dict],
        file_manifest: dict[str, dict],
    ) -> str:
        run_dir = Path(run_dir)
        summary_json = json.dumps(summary, ensure_ascii=False, sort_keys=True)
        content_sha256 = stable_hash(
            {
                "config": config,
                "summary": summary,
                "files": file_manifest,
            }
        )
        published_at = utc_now()
        with self.session() as connection:
            connection.execute(
                """
                INSERT INTO snapshots(
                    snapshot_id, sequence, label, status, published_at, seed,
                    config_json, summary_json, artifact_root, content_sha256
                ) VALUES (?, ?, ?, 'published', ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    sequence,
                    label,
                    published_at,
                    int(config["seed"]),
                    json.dumps(config, ensure_ascii=False, sort_keys=True),
                    summary_json,
                    str(run_dir.resolve()),
                    content_sha256,
                ),
            )
            for record in patch_records:
                connection.execute(
                    """
                    INSERT INTO patch_records(
                        snapshot_id, patch_id, candidate_id, region_id, hole_id,
                        source_kind, source_ref_json, transform_json, params_json,
                        operation_sequence_json, coverage_area, boundary_vertex_count,
                        interior_vertex_count, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        record["patch_id"],
                        record["candidate_id"],
                        record["region_id"],
                        record["hole_id"],
                        record["source_kind"],
                        json.dumps(record["source_region"], sort_keys=True),
                        json.dumps(record["mapping_transform"], sort_keys=True),
                        json.dumps(record["params"], sort_keys=True),
                        json.dumps(["symmetry_mapping"]),
                        float(record["expected_coverage_area"]),
                        int(record["boundary_vertex_count"]),
                        int(record["interior_vertex_count"]),
                        json.dumps(record["metadata"], ensure_ascii=False, sort_keys=True),
                    ),
                )
            for region in displacement_records:
                connection.execute(
                    """
                    INSERT INTO displacement_regions(
                        snapshot_id, region_id, operation_sequence_json, sources_json,
                        stats_json, values_file, raw_values_file, final_values_file
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        region["region_id"],
                        json.dumps(region["operation_sequence"]),
                        json.dumps(region["sources"], ensure_ascii=False, sort_keys=True),
                        json.dumps(region["stats"], sort_keys=True),
                        region.get("values_file", ""),
                        region.get("raw_values_file", ""),
                        region.get("final_values_file", ""),
                    ),
                )
                for source in region["sources"]:
                    connection.execute(
                        """
                        INSERT INTO displacement_sources(
                            snapshot_id, region_id, sequence, operation_id,
                            source_kind, map_resolution, params_json, layer_file,
                            layer_sha256, layer_stats_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            snapshot_id,
                            region["region_id"],
                            int(source["sequence"]),
                            source["operation_id"],
                            source["source_kind"],
                            int(source["map_resolution"]),
                            json.dumps(source.get("parameters", {}), ensure_ascii=False, sort_keys=True),
                            source.get("layer_file", ""),
                            source.get("layer_values_sha256", ""),
                            json.dumps(
                                {
                                    "layer": source.get("layer_stats", {}),
                                    "composed_after": source.get("composed_stats_after", {}),
                                },
                                sort_keys=True,
                            ),
                        ),
                    )
            for edge in stitch_edges:
                connection.execute(
                    """
                    INSERT INTO stitch_edges(
                        snapshot_id, edge_id, region_id, patch_id, source_kind,
                        vertex_a, vertex_b, midpoint_json, normal_angle_deg,
                        raw_normal_angle_deg, threshold_deg, over_threshold, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        edge["edge_id"],
                        edge["region_id"],
                        edge["patch_id"],
                        edge["source_kind"],
                        int(edge["vertex_a"]),
                        int(edge["vertex_b"]),
                        json.dumps(edge["midpoint"]),
                        float(edge["normal_angle_deg"]),
                        float(edge["raw_normal_angle_deg"]),
                        float(edge["threshold_deg"]),
                        int(edge["over_threshold"]),
                        json.dumps(edge, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for item in diagnostics:
                connection.execute(
                    """
                    INSERT INTO diagnostics(
                        snapshot_id, diagnostic_id, region_id, patch_id, source_kind,
                        kind, edge_id, position_json, normal_angle_deg,
                        displacement_delta, over_threshold, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        item["diagnostic_id"],
                        item["region_id"],
                        item["patch_id"],
                        item["source_kind"],
                        item["kind"],
                        item["edge_id"],
                        json.dumps(item["position"]),
                        float(item["normal_angle_deg"]),
                        float(item["displacement_delta"]),
                        int(item["over_threshold"]),
                        json.dumps(item, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for conflict in conflicts:
                connection.execute(
                    """
                    INSERT INTO report_conflicts(
                        snapshot_id, conflict_id, edge_id, region_id, kind, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        conflict["conflict_id"],
                        conflict["edge_id"],
                        conflict["region_id"],
                        conflict["kind"],
                        json.dumps(conflict, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for sequence, render in enumerate(render_records):
                connection.execute(
                    """
                    INSERT INTO renders(
                        snapshot_id, view_id, sequence, width, height, image_file,
                        image_sha256, depth_file, normal_file, band_mask_file,
                        visible_regions_json, metadata_json, reused_from_snapshot
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        render["view_id"],
                        sequence,
                        int(render["width"]),
                        int(render["height"]),
                        render["image_file"],
                        render["image_sha256"],
                        render["depth_file"],
                        render["normal_file"],
                        render["band_mask_file"],
                        json.dumps(render.get("visible_regions", [])),
                        json.dumps(render, ensure_ascii=False, sort_keys=True),
                        render.get("reused_from_snapshot"),
                    ),
                )
            for sequence, event in enumerate(recompute_history):
                connection.execute(
                    """
                    INSERT INTO recompute_history(
                        snapshot_id, event_id, sequence, kind, changed_json,
                        affected_regions_json, reused_regions_json, affected_views_json,
                        reused_views_json, max_displacement_delta, max_normal_delta,
                        tolerance, verification_passed, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        event.get("event_id", f"recompute-{sequence + 1}"),
                        sequence,
                        event.get("kind", "incremental"),
                        json.dumps(event.get("changed", []), ensure_ascii=False, sort_keys=True),
                        json.dumps(event.get("affected_regions", [])),
                        json.dumps(event.get("reused_regions", [])),
                        json.dumps(event.get("affected_views", [])),
                        json.dumps(event.get("reused_views", [])),
                        event.get("max_displacement_delta"),
                        event.get("max_normal_delta"),
                        event.get("tolerance"),
                        int(bool(event.get("verification_passed", False))),
                        event.get("created_at", published_at),
                    ),
                )
            for relative_path, descriptor in sorted(file_manifest.items()):
                connection.execute(
                    """
                    INSERT INTO snapshot_files(
                        snapshot_id, relative_path, role, size, sha256
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        relative_path,
                        descriptor.get("role", "artifact"),
                        int(descriptor.get("size", 0)),
                        descriptor.get("sha256", ""),
                    ),
                )
            connection.execute(
                """
                INSERT INTO working_state(
                    singleton_id, config_json, base_snapshot_id, staged_edits_json,
                    dirty, updated_at
                ) VALUES (1, ?, ?, '[]', 0, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    config_json = excluded.config_json,
                    base_snapshot_id = excluded.base_snapshot_id,
                    staged_edits_json = '[]',
                    dirty = 0,
                    updated_at = excluded.updated_at
                """,
                (json.dumps(config, ensure_ascii=False, sort_keys=True), snapshot_id, published_at),
            )
            connection.execute(
                """
                INSERT INTO operation_events(snapshot_id, event_type, payload_json, created_at)
                VALUES (?, 'publish', ?, ?)
                """,
                (
                    snapshot_id,
                    json.dumps({"label": label, "sequence": sequence}, sort_keys=True),
                    published_at,
                ),
            )
        return snapshot_id

    def latest_snapshot(self) -> dict | None:
        with self.session() as connection:
            row = connection.execute(
                "SELECT * FROM snapshots ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            return self._snapshot_row_to_dict(row)

    def get_snapshot(self, snapshot_id: str) -> dict | None:
        with self.session() as connection:
            row = connection.execute(
                "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if row is None:
                return None
            return self._snapshot_row_to_dict(row)

    def _snapshot_row_to_dict(self, row: sqlite3.Row) -> dict:
        return {
            "snapshot_id": row["snapshot_id"],
            "sequence": int(row["sequence"]),
            "label": row["label"],
            "status": row["status"],
            "published_at": row["published_at"],
            "seed": int(row["seed"]),
            "config": json.loads(row["config_json"]),
            "summary": json.loads(row["summary_json"]),
            "artifact_root": row["artifact_root"],
            "content_sha256": row["content_sha256"],
        }

    def published_payload(self, snapshot_id: str | None = None) -> dict | None:
        snapshot = self.get_snapshot(snapshot_id) if snapshot_id else self.latest_snapshot()
        if snapshot is None:
            return None
        sid = snapshot["snapshot_id"]
        with self.session() as connection:
            patches = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM patch_records WHERE snapshot_id = ? ORDER BY region_id, patch_id",
                    (sid,),
                )
            ]
            regions = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM displacement_regions WHERE snapshot_id = ? ORDER BY region_id",
                    (sid,),
                )
            ]
            sources = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM displacement_sources
                    WHERE snapshot_id = ? ORDER BY region_id, sequence
                    """,
                    (sid,),
                )
            ]
            stitch_edges = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM stitch_edges WHERE snapshot_id = ? ORDER BY edge_id",
                    (sid,),
                )
            ]
            diagnostics = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM diagnostics WHERE snapshot_id = ? ORDER BY diagnostic_id",
                    (sid,),
                )
            ]
            conflicts = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM report_conflicts WHERE snapshot_id = ? ORDER BY conflict_id",
                    (sid,),
                )
            ]
            renders = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM renders WHERE snapshot_id = ? ORDER BY sequence",
                    (sid,),
                )
            ]
            recompute = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM recompute_history WHERE snapshot_id = ? ORDER BY sequence",
                    (sid,),
                )
            ]
            files = [
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM snapshot_files WHERE snapshot_id = ? ORDER BY relative_path",
                    (sid,),
                )
            ]
        return {
            "snapshot": snapshot,
            "patches": patches,
            "displacement_regions": regions,
            "displacement_sources": sources,
            "stitch_edges": stitch_edges,
            "diagnostics": diagnostics,
            "conflicts": conflicts,
            "renders": renders,
            "recompute_history": recompute,
            "files": files,
        }

    def recover(self) -> dict | None:
        latest = self.latest_snapshot()
        if latest is None:
            return None
        payload = self.published_payload(latest["snapshot_id"])
        if payload is None:
            return None
        snapshot_id = latest["snapshot_id"]
        now = utc_now()
        with self.session() as connection:
            connection.execute(
                """
                UPDATE working_state
                SET config_json = ?, base_snapshot_id = ?, staged_edits_json = '[]',
                    dirty = 0, updated_at = ?
                WHERE singleton_id = 1
                """,
                (
                    json.dumps(latest["config"], ensure_ascii=False, sort_keys=True),
                    snapshot_id,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO operation_events(snapshot_id, event_type, payload_json, created_at)
                VALUES (?, 'recover', ?, ?)
                """,
                (
                    snapshot_id,
                    json.dumps({"restored_from": snapshot_id}, sort_keys=True),
                    now,
                ),
            )
        working = self.working_state()
        return {
            **payload,
            "recovered_working_state": working,
            "recovery_status": "published_snapshot_restored",
        }

    def save_working_state(
        self,
        config: dict,
        *,
        base_snapshot_id: str | None,
        staged_edits: list[dict],
        dirty: bool,
    ) -> None:
        with self.session() as connection:
            connection.execute(
                """
                INSERT INTO working_state(
                    singleton_id, config_json, base_snapshot_id, staged_edits_json,
                    dirty, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    config_json = excluded.config_json,
                    base_snapshot_id = excluded.base_snapshot_id,
                    staged_edits_json = excluded.staged_edits_json,
                    dirty = excluded.dirty,
                    updated_at = excluded.updated_at
                """,
                (
                    json.dumps(config, ensure_ascii=False, sort_keys=True),
                    base_snapshot_id,
                    json.dumps(staged_edits, ensure_ascii=False, sort_keys=True),
                    int(dirty),
                    utc_now(),
                ),
            )

    def working_state(self) -> dict | None:
        with self.session() as connection:
            row = connection.execute(
                "SELECT * FROM working_state WHERE singleton_id = 1"
            ).fetchone()
            if row is None:
                return None
            return {
                "config": json.loads(row["config_json"]),
                "base_snapshot_id": row["base_snapshot_id"],
                "staged_edits": json.loads(row["staged_edits_json"]),
                "dirty": bool(row["dirty"]),
                "updated_at": row["updated_at"],
            }

    def log_event(self, snapshot_id: str | None, event_type: str, payload: dict) -> None:
        with self.session() as connection:
            connection.execute(
                """
                INSERT INTO operation_events(snapshot_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    event_type,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    utc_now(),
                ),
            )

    def record_count(self, table: str, snapshot_id: str) -> int:
        allowed = {
            "patch_records",
            "displacement_regions",
            "displacement_sources",
            "stitch_edges",
            "diagnostics",
            "report_conflicts",
            "renders",
            "recompute_history",
            "snapshot_files",
        }
        if table not in allowed:
            raise ValueError(table)
        with self.session() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            return int(row["n"])

    def schema_sql(self) -> str:
        return SCHEMA
