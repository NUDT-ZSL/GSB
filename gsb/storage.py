from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .engine import Simulation
from .loader import ProjectSpec, canonical_json


DEFAULT_DB_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "capacity_ledger.sqlite3"
)


class Storage:
    def __init__(self, db_path: str | os.PathLike[str] | None = None) -> None:
        configured = db_path or os.environ.get("GSB_DB_PATH")
        self.path = Path(configured) if configured else DEFAULT_DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    checksum TEXT NOT NULL,
                    project_json TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    applied_json TEXT NOT NULL,
                    finalized INTEGER NOT NULL DEFAULT 0,
                    current_time REAL NOT NULL DEFAULT 0,
                    event_count INTEGER NOT NULL DEFAULT 0,
                    ledger_json TEXT NOT NULL,
                    ledger_digest TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS snapshots (
                    project_id TEXT NOT NULL,
                    snapshot_id INTEGER NOT NULL,
                    event_count INTEGER NOT NULL,
                    finalized INTEGER NOT NULL,
                    event_key TEXT NOT NULL,
                    logical_time REAL NOT NULL,
                    ledger_json TEXT NOT NULL,
                    ledger_digest TEXT NOT NULL,
                    PRIMARY KEY (project_id, snapshot_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS event_results (
                    project_id TEXT NOT NULL,
                    event_seq INTEGER NOT NULL,
                    event_key TEXT NOT NULL,
                    logical_time REAL NOT NULL,
                    event_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    PRIMARY KEY (project_id, event_seq),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS link_ledger (
                    project_id TEXT NOT NULL,
                    link_id TEXT NOT NULL,
                    capacity REAL NOT NULL,
                    used_capacity REAL NOT NULL,
                    remaining_capacity REAL NOT NULL,
                    health REAL NOT NULL,
                    healthy INTEGER NOT NULL,
                    PRIMARY KEY (project_id, link_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS station_ledger (
                    project_id TEXT NOT NULL,
                    station_id TEXT NOT NULL,
                    relay_limit REAL NOT NULL,
                    used_capacity REAL NOT NULL,
                    remaining_capacity REAL NOT NULL,
                    PRIMARY KEY (project_id, station_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS allocation_ledger (
                    project_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    segment_index INTEGER NOT NULL,
                    hop_index INTEGER NOT NULL,
                    link_id TEXT NOT NULL,
                    from_station TEXT NOT NULL,
                    to_station TEXT NOT NULL,
                    allocation REAL NOT NULL,
                    link_capacity REAL NOT NULL,
                    link_remaining_after REAL NOT NULL,
                    PRIMARY KEY (
                        project_id, group_id, segment_index, hop_index
                    ),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS deferred_ledger (
                    project_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    segment_index INTEGER,
                    cause_code TEXT NOT NULL,
                    location_type TEXT NOT NULL,
                    location_id TEXT NOT NULL,
                    cause_json TEXT NOT NULL,
                    PRIMARY KEY (project_id, group_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS unreachable_ledger (
                    project_id TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    segment_index INTEGER,
                    cause_code TEXT NOT NULL,
                    location_type TEXT NOT NULL,
                    location_id TEXT NOT NULL,
                    cause_json TEXT NOT NULL,
                    PRIMARY KEY (project_id, group_id),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS rebuild_reports (
                    project_id TEXT NOT NULL,
                    report_key TEXT NOT NULL,
                    consistent INTEGER NOT NULL,
                    first_group_id TEXT,
                    first_segment_index INTEGER,
                    first_link_id TEXT,
                    report_json TEXT NOT NULL,
                    PRIMARY KEY (project_id, report_key),
                    FOREIGN KEY (project_id) REFERENCES projects(project_id)
                        ON DELETE CASCADE
                );
                """
            )

    # ------------------------------------------------------------------
    # Project rows
    # ------------------------------------------------------------------
    def project_exists(self, project_id: str) -> bool:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT 1 FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        return row is not None

    def delete_project(self, project_id: str) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))

    def create_project(
        self,
        project: ProjectSpec,
        *,
        checksum: str,
        simulation: Simulation,
    ) -> None:
        project_json = canonical_json(project.to_dict())
        timeline_json = canonical_json(
            [event.to_dict() for event in project.events]
        )
        ledger = simulation.ledger()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO projects (
                    project_id, checksum, project_json, timeline_json,
                    applied_json, finalized, current_time, event_count,
                    ledger_json, ledger_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project.project_id,
                    checksum,
                    project_json,
                    timeline_json,
                    "[]",
                    int(simulation.finalized),
                    float(simulation.current_time),
                    len(simulation.applied_events),
                    canonical_json(ledger),
                    _ledger_digest_from_ledger(ledger),
                ),
            )
        self.save_progress(project.project_id, simulation)

    def get_project_row(self, project_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE project_id = ?", (project_id,)
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["project"] = json.loads(result.pop("project_json"))
        result["timeline"] = json.loads(result.pop("timeline_json"))
        result["applied_events"] = json.loads(result.pop("applied_json"))
        result["ledger"] = json.loads(result.pop("ledger_json"))
        result["finalized"] = bool(result["finalized"])
        return result

    def list_projects(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT project_id, checksum, finalized, current_time,
                       event_count, ledger_digest
                FROM projects ORDER BY project_id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def save_progress(self, project_id: str, simulation: Simulation) -> None:
        ledger = simulation.ledger()
        event_count = len(simulation.applied_events)
        snapshot_id = event_count * 2 + (1 if simulation.finalized else 0)
        event_key = (
            simulation.applied_events[-1]["id"]
            if simulation.applied_events
            else "initial"
        )
        if simulation.finalized and not simulation.applied_events:
            event_key = "finalized"
        with self._connection() as connection:
            connection.execute(
                """
                UPDATE projects
                SET applied_json = ?, finalized = ?, current_time = ?,
                    event_count = ?, ledger_json = ?, ledger_digest = ?
                WHERE project_id = ?
                """,
                (
                    canonical_json(simulation.applied_events),
                    int(simulation.finalized),
                    float(simulation.current_time),
                    event_count,
                    canonical_json(ledger),
                    _ledger_digest_from_ledger(ledger),
                    project_id,
                ),
            )
            connection.execute(
                """
                INSERT OR REPLACE INTO snapshots (
                    project_id, snapshot_id, event_count, finalized,
                    event_key, logical_time, ledger_json, ledger_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    snapshot_id,
                    event_count,
                    int(simulation.finalized),
                    event_key,
                    float(simulation.current_time),
                    canonical_json(ledger),
                    _ledger_digest_from_ledger(ledger),
                ),
            )
            self._replace_ledger_tables(connection, project_id, ledger)

    def _replace_ledger_tables(
        self,
        connection: sqlite3.Connection,
        project_id: str,
        ledger: dict[str, Any],
    ) -> None:
        for table in (
            "link_ledger",
            "station_ledger",
            "allocation_ledger",
            "deferred_ledger",
            "unreachable_ledger",
        ):
            connection.execute(
                f"DELETE FROM {table} WHERE project_id = ?", (project_id,)
            )
        for link in ledger.get("links", []):
            connection.execute(
                """
                INSERT INTO link_ledger (
                    project_id, link_id, capacity, used_capacity,
                    remaining_capacity, health, healthy
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    link["link_id"],
                    float(link["capacity"]),
                    float(link["used_capacity"]),
                    float(link["remaining_capacity"]),
                    float(link["health"]),
                    int(bool(link["healthy"])),
                ),
            )
        for station in ledger.get("stations", []):
            connection.execute(
                """
                INSERT INTO station_ledger (
                    project_id, station_id, relay_limit,
                    used_capacity, remaining_capacity
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    station["station_id"],
                    float(station["relay_limit"]),
                    float(station["used_capacity"]),
                    float(station["remaining_capacity"]),
                ),
            )
        for group in ledger.get("groups", []):
            for segment in group.get("segments", []):
                for hop in segment.get("hops", []):
                    connection.execute(
                        """
                        INSERT INTO allocation_ledger (
                            project_id, group_id, segment_index, hop_index,
                            link_id, from_station, to_station, allocation,
                            link_capacity, link_remaining_after
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            project_id,
                            group["group_id"],
                            int(segment["segment_index"]),
                            int(hop["hop_index"]),
                            hop["link_id"],
                            hop["from_station"],
                            hop["to_station"],
                            float(hop["allocation"]),
                            float(hop["link_capacity"]),
                            float(hop["link_remaining_after"]),
                        ),
                    )
        for group in ledger.get("deferred", []):
            cause = group.get("primary_cause") or {}
            connection.execute(
                """
                INSERT INTO deferred_ledger (
                    project_id, group_id, priority, segment_index,
                    cause_code, location_type, location_id, cause_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    group["group_id"],
                    int(group["priority"]),
                    cause.get("segment_index"),
                    str(cause.get("code", "")),
                    str(cause.get("location_type", "")),
                    str(cause.get("location_id", "")),
                    canonical_json(cause),
                ),
            )
        for group in ledger.get("unreachable", []):
            cause = group.get("primary_cause") or {}
            connection.execute(
                """
                INSERT INTO unreachable_ledger (
                    project_id, group_id, segment_index,
                    cause_code, location_type, location_id, cause_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    group["group_id"],
                    cause.get("segment_index"),
                    str(cause.get("code", "")),
                    str(cause.get("location_type", "")),
                    str(cause.get("location_id", "")),
                    canonical_json(cause),
                ),
            )

    # ------------------------------------------------------------------
    # Event steps and rebuild conclusions
    # ------------------------------------------------------------------
    def save_event_steps(
        self, project_id: str, steps: list[dict[str, Any]]
    ) -> None:
        if not steps:
            return
        with self._connection() as connection:
            for step in steps:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO event_results (
                        project_id, event_seq, event_key, logical_time,
                        event_json, result_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        int(step["event_seq"]),
                        str(step["event"]["id"]),
                        float(step["logical_time"]),
                        canonical_json(step["event"]),
                        canonical_json(step),
                    ),
                )

    def save_step_snapshots(
        self, project_id: str, steps: list[dict[str, Any]]
    ) -> None:
        if not steps:
            return
        with self._connection() as connection:
            for step in steps:
                ledger = step.get("ledger")
                if ledger is None:
                    continue
                event_seq = int(step["event_seq"])
                snapshot_id = event_seq * 2
                connection.execute(
                    """
                    INSERT OR REPLACE INTO snapshots (
                        project_id, snapshot_id, event_count, finalized,
                        event_key, logical_time, ledger_json, ledger_digest
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        project_id,
                        snapshot_id,
                        event_seq,
                        0,
                        str(step["event"]["id"]),
                        float(step["logical_time"]),
                        canonical_json(ledger),
                        step["ledger_digest"],
                    ),
                )

    def get_event_results(
        self, project_id: str, *, event_key: str | None = None
    ) -> list[dict[str, Any]]:
        query = "SELECT result_json FROM event_results WHERE project_id = ?"
        params: list[Any] = [project_id]
        if event_key is not None:
            query += " AND event_key = ?"
            params.append(event_key)
        query += " ORDER BY event_seq"
        with self._connection() as connection:
            rows = connection.execute(query, params).fetchall()
        return [json.loads(row["result_json"]) for row in rows]

    def save_rebuild_report(
        self,
        project_id: str,
        report_key: str,
        report: dict[str, Any],
    ) -> None:
        first = report.get("first_divergence") or {}
        with self._connection() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO rebuild_reports (
                    project_id, report_key, consistent, first_group_id,
                    first_segment_index, first_link_id, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    project_id,
                    report_key,
                    int(bool(report["consistent"])),
                    first.get("group_id"),
                    first.get("segment_index"),
                    first.get("link_id"),
                    canonical_json(report),
                ),
            )

    def get_rebuild_reports(self, project_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT report_json FROM rebuild_reports
                WHERE project_id = ? ORDER BY report_key
                """,
                (project_id,),
            ).fetchall()
        return [json.loads(row["report_json"]) for row in rows]

    def get_snapshot(
        self, project_id: str, *, event_count: int | None = None
    ) -> dict[str, Any] | None:
        with self._connection() as connection:
            if event_count is None:
                row = connection.execute(
                    """
                    SELECT * FROM snapshots WHERE project_id = ?
                    ORDER BY snapshot_id DESC LIMIT 1
                    """,
                    (project_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    """
                    SELECT * FROM snapshots
                    WHERE project_id = ? AND event_count = ?
                    ORDER BY snapshot_id DESC LIMIT 1
                    """,
                    (project_id, event_count),
                ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["ledger"] = json.loads(result.pop("ledger_json"))
        result["finalized"] = bool(result["finalized"])
        return result


def _ledger_digest_from_ledger(ledger: dict[str, Any]) -> str:
    from .engine import ledger_digest

    return ledger_digest(ledger)
