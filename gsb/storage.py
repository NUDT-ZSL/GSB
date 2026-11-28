from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .estimator import EstimateRecord
from .models import Event, PreparedMeasurement, ProjectDataset, RawMeasurement, StructuralError


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terminals (
    terminal_id TEXT PRIMARY KEY,
    vehicle_type TEXT NOT NULL,
    plate TEXT NOT NULL,
    home_access_point_id TEXT NOT NULL,
    serving_access_points_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS links (
    link_id TEXT PRIMARY KEY,
    node_a TEXT NOT NULL,
    node_b TEXT NOT NULL,
    kind TEXT NOT NULL,
    base_delay_us REAL NOT NULL,
    capacity_mbps REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    time_us INTEGER NOT NULL,
    from_access_point_id TEXT NOT NULL,
    to_access_point_id TEXT NOT NULL,
    affected_link_ids_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    source TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_terminal_time ON events(terminal_id, time_us);

CREATE TABLE IF NOT EXISTS measurements (
    message_id TEXT PRIMARY KEY,
    terminal_id TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    input_line INTEGER NOT NULL,
    access_point_id TEXT NOT NULL,
    t1_terminal_tx_us INTEGER NOT NULL,
    t2_platform_rx_us INTEGER NOT NULL,
    t3_platform_tx_us INTEGER NOT NULL,
    t4_terminal_rx_us INTEGER NOT NULL,
    platform_time_us INTEGER NOT NULL,
    rtt_us REAL NOT NULL,
    bias_observation_us REAL NOT NULL,
    one_way_observation_us REAL NOT NULL,
    rtt_cap_us REAL NOT NULL,
    path_base_us REAL NOT NULL,
    route_link_ids_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    processed INTEGER NOT NULL DEFAULT 0,
    raw_json TEXT NOT NULL,
    UNIQUE(terminal_id, sequence_no)
);
CREATE INDEX IF NOT EXISTS idx_measurements_pending ON measurements(processed, terminal_id, sequence_no);
CREATE INDEX IF NOT EXISTS idx_measurements_time ON measurements(terminal_id, platform_time_us);

CREATE TABLE IF NOT EXISTS structural_errors (
    error_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    input_line INTEGER NOT NULL,
    error_code TEXT NOT NULL,
    detail TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    UNIQUE(input_line, error_code, message_id)
);

CREATE TABLE IF NOT EXISTS estimates (
    terminal_id TEXT NOT NULL,
    sequence_no INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    platform_time_us INTEGER NOT NULL,
    terminal_tx_us INTEGER NOT NULL,
    status TEXT NOT NULL,
    reject_reason TEXT NOT NULL,
    rtt_us REAL NOT NULL,
    bias_observation_us REAL NOT NULL,
    one_way_observation_us REAL NOT NULL,
    bias_est_us REAL NOT NULL,
    bias_var_us2 REAL NOT NULL,
    one_way_est_us REAL NOT NULL,
    one_way_var_us2 REAL NOT NULL,
    one_way_ci95_low_us REAL NOT NULL,
    one_way_ci95_high_us REAL NOT NULL,
    innovation_bias_us REAL NOT NULL,
    innovation_delay_us REAL NOT NULL,
    window_statistic REAL NOT NULL,
    jump_threshold REAL NOT NULL,
    jump_detected INTEGER NOT NULL,
    jump_event_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    segment_id INTEGER NOT NULL,
    jump_epoch INTEGER NOT NULL,
    unconverged INTEGER NOT NULL,
    unconverged_segment_id INTEGER NOT NULL,
    gap_inflation_factor REAL NOT NULL,
    q_bias_us2 REAL NOT NULL,
    q_delay_us2 REAL NOT NULL,
    path_base_us REAL NOT NULL,
    route_link_ids_json TEXT NOT NULL,
    state_json TEXT NOT NULL,
    PRIMARY KEY(terminal_id, sequence_no)
);
CREATE INDEX IF NOT EXISTS idx_estimates_time ON estimates(terminal_id, platform_time_us);
CREATE INDEX IF NOT EXISTS idx_estimates_message ON estimates(message_id);

CREATE TABLE IF NOT EXISTS terminal_runtime (
    terminal_id TEXT PRIMARY KEY,
    last_processed_sequence_no INTEGER NOT NULL,
    last_accepted_sequence_no INTEGER NOT NULL,
    last_platform_time_us INTEGER,
    last_message_id TEXT NOT NULL,
    state_json TEXT,
    updated_by_batch INTEGER
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_type TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anomalies (
    anomaly_row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    generation INTEGER NOT NULL,
    link_id TEXT NOT NULL,
    start_us INTEGER NOT NULL,
    end_us INTEGER NOT NULL,
    mean_extra_us REAL NOT NULL,
    peak_extra_us REAL NOT NULL,
    cause TEXT NOT NULL,
    confidence REAL NOT NULL,
    dominant_link_id TEXT NOT NULL,
    attribution_order_json TEXT NOT NULL,
    affected_terminals_json TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    evidence_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_anomalies_link_time ON anomalies(link_id, start_us, end_us);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


class Storage:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def set_meta(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.connection.commit()

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def is_initialized(self) -> bool:
        return self.get_meta("dataset_fingerprint") is not None

    def seed(self, dataset: ProjectDataset) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM terminals")
            self.connection.execute("DELETE FROM links")
            self.connection.execute("DELETE FROM events")
            self.connection.execute("DELETE FROM measurements")
            self.connection.execute("DELETE FROM structural_errors")
            self.connection.execute("DELETE FROM estimates")
            self.connection.execute("DELETE FROM terminal_runtime")
            self.connection.execute("DELETE FROM batches")
            self.connection.execute("DELETE FROM anomalies")
            self.connection.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("dataset_fingerprint", dataset.fingerprint),
            )
            self.connection.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("manifest_json", _json(dataset.manifest)),
            )
            for terminal in dataset.terminals:
                self.connection.execute(
                    "INSERT INTO terminals VALUES(?, ?, ?, ?, ?)",
                    (
                        terminal.terminal_id,
                        terminal.vehicle_type,
                        terminal.plate,
                        terminal.home_access_point_id,
                        _json(list(terminal.serving_access_point_ids)),
                    ),
                )
            for link in dataset.topology.links.values():
                self.connection.execute(
                    "INSERT INTO links VALUES(?, ?, ?, ?, ?, ?)",
                    (
                        link.link_id,
                        link.node_a,
                        link.node_b,
                        link.kind,
                        link.base_delay_us,
                        link.capacity_mbps,
                    ),
                )
            for event in dataset.events:
                self._insert_event(event)
            for error in dataset.structural_errors:
                self._insert_structural_error(error)
            for prepared in dataset.all_prepared:
                self._insert_measurement(prepared, "pending")

    def _insert_event(self, event: Event) -> None:
        self.connection.execute(
            "INSERT OR REPLACE INTO events VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.event_id,
                event.event_type,
                event.terminal_id,
                event.time_us,
                event.from_access_point_id,
                event.to_access_point_id,
                _json(list(event.affected_link_ids)),
                event.reason,
                event.source,
            ),
        )

    def add_event(self, event: Event) -> None:
        with self.connection:
            self._insert_event(event)

    def _insert_structural_error(self, error: StructuralError) -> None:
        self.connection.execute(
            "INSERT OR IGNORE INTO structural_errors"
            "(message_id, terminal_id, input_line, error_code, detail, raw_json) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (
                error.message_id,
                error.terminal_id,
                error.input_line,
                error.error_code,
                error.detail,
                _json(error.raw),
            ),
        )

    def add_structural_error(self, error: StructuralError) -> None:
        with self.connection:
            self._insert_structural_error(error)

    def _insert_measurement(self, prepared: PreparedMeasurement, status: str) -> None:
        raw = prepared.raw
        self.connection.execute(
            "INSERT INTO measurements("
            "message_id, terminal_id, sequence_no, input_line, access_point_id, "
            "t1_terminal_tx_us, t2_platform_rx_us, t3_platform_tx_us, t4_terminal_rx_us, "
            "platform_time_us, rtt_us, bias_observation_us, one_way_observation_us, "
            "rtt_cap_us, path_base_us, route_link_ids_json, status, processed, raw_json"
            ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (
                raw.message_id,
                raw.terminal_id,
                prepared.sequence_no,
                raw.input_line,
                raw.access_point_id,
                raw.t1_terminal_tx_us,
                raw.t2_platform_rx_us,
                raw.t3_platform_tx_us,
                raw.t4_terminal_rx_us,
                prepared.platform_time_us,
                prepared.rtt_us,
                prepared.bias_observation_us,
                prepared.one_way_observation_us,
                prepared.rtt_cap_us,
                prepared.route.baseline_us,
                _json(list(prepared.route.link_ids)),
                status,
                _json(raw.raw),
            ),
        )

    def add_measurement(self, prepared: PreparedMeasurement) -> None:
        with self.connection:
            self._insert_measurement(prepared, "pending")

    def next_sequence_no(self, terminal_id: str) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(sequence_no), 0) + 1 AS next_no "
            "FROM measurements WHERE terminal_id=?",
            (terminal_id,),
        ).fetchone()
        return int(row["next_no"])

    def max_input_line(self) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(input_line), 0) AS max_line FROM measurements"
        ).fetchone()
        return int(row["max_line"])

    def has_terminal_rx_clock(self, terminal_id: str, t4_terminal_rx_us: int) -> bool:
        row = self.connection.execute(
            "SELECT 1 AS present FROM measurements "
            "WHERE terminal_id=? AND t4_terminal_rx_us=? LIMIT 1",
            (terminal_id, t4_terminal_rx_us),
        ).fetchone()
        return row is not None

    def last_terminal_tx_clock(self, terminal_id: str) -> int | None:
        row = self.connection.execute(
            "SELECT t1_terminal_tx_us FROM measurements WHERE terminal_id=? "
            "ORDER BY input_line DESC LIMIT 1",
            (terminal_id,),
        ).fetchone()
        return None if row is None else int(row["t1_terminal_tx_us"])

    def get_events(self, terminal_id: str | None = None) -> list[Event]:
        if terminal_id is None:
            rows = self.connection.execute(
                "SELECT * FROM events ORDER BY time_us, event_id"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT * FROM events WHERE terminal_id=? ORDER BY time_us, event_id",
                (terminal_id,),
            ).fetchall()
        return [self._row_to_event(row) for row in rows]

    def _row_to_event(self, row: sqlite3.Row) -> Event:
        return Event(
            event_id=str(row["event_id"]),
            event_type=str(row["event_type"]),
            terminal_id=str(row["terminal_id"]),
            time_us=int(row["time_us"]),
            from_access_point_id=str(row["from_access_point_id"]),
            to_access_point_id=str(row["to_access_point_id"]),
            affected_link_ids=tuple(json.loads(row["affected_link_ids_json"])),
            reason=str(row["reason"]),
            source=str(row["source"]),
        )

    def get_terminal_ids(self) -> list[str]:
        return [
            str(row["terminal_id"])
            for row in self.connection.execute(
                "SELECT terminal_id FROM terminals ORDER BY terminal_id"
            ).fetchall()
        ]

    def get_measurements(
        self,
        terminal_id: str | None = None,
        processed: int | None = None,
    ) -> list[PreparedMeasurement]:
        query = "SELECT * FROM measurements"
        clauses: list[str] = []
        values: list[Any] = []
        if terminal_id is not None:
            clauses.append("terminal_id=?")
            values.append(terminal_id)
        if processed is not None:
            clauses.append("processed=?")
            values.append(processed)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY terminal_id, sequence_no"
        rows = self.connection.execute(query, tuple(values)).fetchall()
        return [self._row_to_prepared(row) for row in rows]

    def _row_to_prepared(self, row: sqlite3.Row) -> PreparedMeasurement:
        from .models import Route

        raw = RawMeasurement(
            message_id=str(row["message_id"]),
            terminal_id=str(row["terminal_id"]),
            access_point_id=str(row["access_point_id"]),
            t1_terminal_tx_us=int(row["t1_terminal_tx_us"]),
            t2_platform_rx_us=int(row["t2_platform_rx_us"]),
            t3_platform_tx_us=int(row["t3_platform_tx_us"]),
            t4_terminal_rx_us=int(row["t4_terminal_rx_us"]),
            input_line=int(row["input_line"]),
            raw=json.loads(row["raw_json"]),
        )
        link_ids = tuple(json.loads(row["route_link_ids_json"]))
        route = Route(
            path_nodes=(),
            link_ids=link_ids,
            baseline_us=float(row["path_base_us"]),
            access_point_id=raw.access_point_id,
        )
        return PreparedMeasurement(
            raw=raw,
            platform_time_us=int(row["platform_time_us"]),
            rtt_us=float(row["rtt_us"]),
            bias_observation_us=float(row["bias_observation_us"]),
            one_way_observation_us=float(row["one_way_observation_us"]),
            rtt_cap_us=float(row["rtt_cap_us"]),
            route=route,
            sequence_no=int(row["sequence_no"]),
        )

    def save_estimate(self, record: EstimateRecord) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO estimates("
                "terminal_id, sequence_no, message_id, platform_time_us, terminal_tx_us, "
                "status, reject_reason, rtt_us, bias_observation_us, one_way_observation_us, "
                "bias_est_us, bias_var_us2, one_way_est_us, one_way_var_us2, "
                "one_way_ci95_low_us, one_way_ci95_high_us, innovation_bias_us, "
                "innovation_delay_us, window_statistic, jump_threshold, jump_detected, "
                "jump_event_id, event_id, segment_id, jump_epoch, unconverged, "
                "unconverged_segment_id, gap_inflation_factor, q_bias_us2, q_delay_us2, "
                "path_base_us, route_link_ids_json, state_json"
                ") VALUES("
                "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.terminal_id,
                    record.sequence_no,
                    record.message_id,
                    record.platform_time_us,
                    record.terminal_tx_us,
                    record.status,
                    record.reject_reason,
                    record.rtt_us,
                    record.bias_observation_us,
                    record.one_way_observation_us,
                    record.bias_est_us,
                    record.bias_var_us2,
                    record.one_way_est_us,
                    record.one_way_var_us2,
                    record.one_way_ci95_low_us,
                    record.one_way_ci95_high_us,
                    record.innovation_bias_us,
                    record.innovation_delay_us,
                    record.window_statistic,
                    record.jump_threshold,
                    int(record.jump_detected),
                    record.jump_event_id,
                    record.event_id,
                    record.segment_id,
                    record.jump_epoch,
                    int(record.unconverged),
                    record.unconverged_segment_id,
                    record.gap_inflation_factor,
                    record.q_bias_us2,
                    record.q_delay_us2,
                    record.path_base_us,
                    _json(list(record.route_link_ids)),
                    record.state_document,
                ),
            )
            self.connection.execute(
                "UPDATE measurements SET processed=1, status=? WHERE message_id=?",
                (record.status, record.message_id),
            )
            runtime = self.connection.execute(
                "SELECT * FROM terminal_runtime WHERE terminal_id=?",
                (record.terminal_id,),
            ).fetchone()
            if record.status == "accepted":
                self.connection.execute(
                    "INSERT INTO terminal_runtime("
                    "terminal_id, last_processed_sequence_no, last_accepted_sequence_no, "
                    "last_platform_time_us, last_message_id, state_json, updated_by_batch"
                    ") VALUES(?, ?, ?, ?, ?, ?, NULL) "
                    "ON CONFLICT(terminal_id) DO UPDATE SET "
                    "last_processed_sequence_no=excluded.last_processed_sequence_no, "
                    "last_accepted_sequence_no=excluded.last_accepted_sequence_no, "
                    "last_platform_time_us=excluded.last_platform_time_us, "
                    "last_message_id=excluded.last_message_id, "
                    "state_json=excluded.state_json",
                    (
                        record.terminal_id,
                        record.sequence_no,
                        record.sequence_no,
                        record.platform_time_us,
                        record.message_id,
                        record.state_document,
                    ),
                )
            elif runtime is None:
                self.connection.execute(
                    "INSERT INTO terminal_runtime("
                    "terminal_id, last_processed_sequence_no, last_accepted_sequence_no, "
                    "last_platform_time_us, last_message_id, state_json, updated_by_batch"
                    ") VALUES(?, ?, 0, NULL, '', NULL, NULL)",
                    (record.terminal_id, record.sequence_no),
                )
            else:
                self.connection.execute(
                    "UPDATE terminal_runtime SET last_processed_sequence_no=? "
                    "WHERE terminal_id=?",
                    (record.sequence_no, record.terminal_id),
                )

    def get_runtime(self, terminal_id: str) -> sqlite3.Row | None:
        return self.connection.execute(
            "SELECT * FROM terminal_runtime WHERE terminal_id=?",
            (terminal_id,),
        ).fetchone()

    def get_state_checkpoint(self, terminal_id: str) -> dict[str, Any] | None:
        row = self.get_runtime(terminal_id)
        if row is None or row["state_json"] in (None, ""):
            return None
        return json.loads(row["state_json"])

    def get_last_processed_sequence_no(self, terminal_id: str) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(sequence_no), 0) AS seq FROM estimates WHERE terminal_id=?",
            (terminal_id,),
        ).fetchone()
        return int(row["seq"])

    def get_estimate_before(
        self,
        terminal_id: str,
        sequence_no: int,
        accepted_only: bool = True,
    ) -> sqlite3.Row | None:
        clause = " AND status='accepted'" if accepted_only else ""
        return self.connection.execute(
            "SELECT * FROM estimates WHERE terminal_id=? AND sequence_no<?"
            + clause
            + " ORDER BY sequence_no DESC LIMIT 1",
            (terminal_id, sequence_no),
        ).fetchone()

    def delete_estimates_from(self, terminal_id: str, sequence_no: int) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM estimates WHERE terminal_id=? AND sequence_no>=?",
                (terminal_id, sequence_no),
            )
            self.connection.execute(
                "UPDATE measurements SET processed=0, status='pending' "
                "WHERE terminal_id=? AND sequence_no>=?",
                (terminal_id, sequence_no),
            )
            row = self.connection.execute(
                "SELECT * FROM estimates WHERE terminal_id=? AND status='accepted' "
                "ORDER BY sequence_no DESC LIMIT 1",
                (terminal_id,),
            ).fetchone()
            if row is None:
                self.connection.execute(
                    "DELETE FROM terminal_runtime WHERE terminal_id=?",
                    (terminal_id,),
                )
            else:
                processed_row = self.connection.execute(
                    "SELECT * FROM estimates WHERE terminal_id=? "
                    "ORDER BY sequence_no DESC LIMIT 1",
                    (terminal_id,),
                ).fetchone()
                self.connection.execute(
                    "UPDATE terminal_runtime SET "
                    "last_processed_sequence_no=?, "
                    "last_accepted_sequence_no=?, "
                    "last_platform_time_us=?, "
                    "last_message_id=?, "
                    "state_json=? "
                    "WHERE terminal_id=?",
                    (
                        int(processed_row["sequence_no"]),
                        int(row["sequence_no"]),
                        int(row["platform_time_us"]),
                        str(row["message_id"]),
                        str(row["state_json"]),
                        terminal_id,
                    ),
                )

    def reset_runtime(self, terminal_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM terminal_runtime WHERE terminal_id=?", (terminal_id,)
            )

    def get_estimates(
        self,
        terminal_id: str | None = None,
        start_us: int | None = None,
        end_us: int | None = None,
        include_rejected: bool = True,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM estimates"
        clauses: list[str] = []
        values: list[Any] = []
        if terminal_id is not None:
            clauses.append("terminal_id=?")
            values.append(terminal_id)
        if start_us is not None:
            clauses.append("platform_time_us>=?")
            values.append(start_us)
        if end_us is not None:
            clauses.append("platform_time_us<=?")
            values.append(end_us)
        if not include_rejected:
            clauses.append("status='accepted'")
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY terminal_id, sequence_no"
        rows = self.connection.execute(query, tuple(values)).fetchall()
        return [self._estimate_row_to_dict(row) for row in rows]

    def _estimate_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["jump_detected"] = bool(result["jump_detected"])
        result["unconverged"] = bool(result["unconverged"])
        result["route_link_ids"] = json.loads(result.pop("route_link_ids_json"))
        result["state"] = json.loads(result.pop("state_json"))
        return result

    def estimate_count(self) -> int:
        row = self.connection.execute("SELECT COUNT(*) AS count FROM estimates").fetchone()
        return int(row["count"])

    def measurement_counts(self) -> dict[str, int]:
        rows = self.connection.execute(
            "SELECT status, COUNT(*) AS count FROM measurements GROUP BY status"
        ).fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def structural_error_count(self) -> int:
        row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM structural_errors"
        ).fetchone()
        return int(row["count"])

    def get_structural_errors(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM structural_errors ORDER BY input_line, error_code"
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["raw"] = json.loads(item.pop("raw_json"))
            output.append(item)
        return output

    def add_batch(self, batch_type: str, summary: dict[str, Any]) -> int:
        with self.connection:
            cursor = self.connection.execute(
                "INSERT INTO batches(batch_type, summary_json) VALUES(?, ?)",
                (batch_type, _json(summary)),
            )
            return int(cursor.lastrowid)

    def get_batches(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM batches ORDER BY batch_id DESC LIMIT ?", (limit,)
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["summary"] = json.loads(item.pop("summary_json"))
            output.append(item)
        return output

    def replace_anomalies(self, generation: int, anomalies: Iterable[dict[str, Any]]) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM anomalies")
            for item in anomalies:
                self.connection.execute(
                    "INSERT INTO anomalies("
                    "generation, link_id, start_us, end_us, mean_extra_us, peak_extra_us, "
                    "cause, confidence, dominant_link_id, attribution_order_json, "
                    "affected_terminals_json, sample_count, evidence_json"
                    ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        generation,
                        item["link_id"],
                        int(item["start_us"]),
                        int(item["end_us"]),
                        float(item["mean_extra_us"]),
                        float(item["peak_extra_us"]),
                        item["cause"],
                        float(item["confidence"]),
                        item["dominant_link_id"],
                        _json(item["attribution_order"]),
                        _json(item["affected_terminals"]),
                        int(item["sample_count"]),
                        _json(item.get("evidence", {})),
                    ),
                )

    def get_anomalies(
        self,
        link_id: str | None = None,
        start_us: int | None = None,
        end_us: int | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM anomalies"
        clauses: list[str] = []
        values: list[Any] = []
        if link_id is not None:
            clauses.append("link_id=?")
            values.append(link_id)
        if start_us is not None:
            clauses.append("end_us>=?")
            values.append(start_us)
        if end_us is not None:
            clauses.append("start_us<=?")
            values.append(end_us)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY peak_extra_us DESC, mean_extra_us DESC, start_us, link_id"
        rows = self.connection.execute(query, tuple(values)).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            item["attribution_order"] = json.loads(item.pop("attribution_order_json"))
            item["affected_terminals"] = json.loads(item.pop("affected_terminals_json"))
            item["evidence"] = json.loads(item.pop("evidence_json"))
            if "severity_rank" not in item:
                item["severity_rank"] = len(output) + 1
            output.append(item)
        return output

    def get_links(self) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.connection.execute(
                "SELECT * FROM links ORDER BY link_id"
            ).fetchall()
        ]

    def get_terminals(self) -> list[dict[str, Any]]:
        output = []
        for row in self.connection.execute(
            "SELECT * FROM terminals ORDER BY terminal_id"
        ).fetchall():
            item = dict(row)
            item["serving_access_point_ids"] = json.loads(
                item.pop("serving_access_points_json")
            )
            output.append(item)
        return output
