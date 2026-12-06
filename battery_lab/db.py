"""SQLite persistence and deterministic sample import."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping

from .features import FEATURE_NAMES, build_normalizers
from .sample_generator import DEFAULT_SEED, generate_samples


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "battery_lab" / "config.json"
SCHEMA_VERSION = "1"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    return config


def config_paths(config: Mapping[str, Any], root: Path = PROJECT_ROOT) -> dict[str, Path]:
    sample_dir = root / str(config.get("sample_dir", "data/samples"))
    return {
        "database": root / str(config.get("database_path", "data/battery_lab.sqlite3")),
        "sample_dir": sample_dir,
        "batches": root / str(config.get("batches_path", sample_dir / "batches.json")),
        "history": root / str(config.get("history_path", sample_dir / "history.json")),
        "test_items": root / str(config.get("test_items_path", sample_dir / "test_items.json")),
        "failure_modes": root / str(config.get("failure_modes_path", sample_dir / "failure_modes.json")),
        "association_rules": root
        / str(config.get("association_rules_path", sample_dir / "association_rules.json")),
        "known_failure_labels": root
        / str(config.get("known_failure_labels_path", sample_dir / "known_failure_labels.json")),
    }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _read_payload(path: Path, primary_key: str) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if isinstance(payload, list):
        return payload
    value = payload.get(primary_key, [])
    if not isinstance(value, list):
        return []
    return value


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    chemistry TEXT NOT NULL,
    cycle_count INTEGER NOT NULL,
    capacity_retention_pct REAL,
    internal_resistance_mohm REAL,
    c_rate REAL,
    ambient_temp_c REAL,
    duty_regime TEXT,
    curve_summary_json TEXT NOT NULL,
    curve_complete INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS failure_modes (
    failure_mode_id TEXT PRIMARY KEY,
    failure_mode_label TEXT NOT NULL,
    associated_features_json TEXT NOT NULL,
    description TEXT
);

CREATE TABLE IF NOT EXISTS test_items (
    test_item_id TEXT PRIMARY KEY,
    test_item_name TEXT NOT NULL,
    station_type TEXT NOT NULL,
    estimated_hours REAL NOT NULL,
    resource_cost REAL NOT NULL,
    supported_failure_modes_json TEXT NOT NULL,
    anomaly_features_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS history_cases (
    case_id TEXT PRIMARY KEY,
    chemistry TEXT NOT NULL,
    test_item_id TEXT NOT NULL,
    failure_mode_id TEXT NOT NULL,
    cycle_start INTEGER NOT NULL,
    cycle_end INTEGER NOT NULL,
    conditions_json TEXT NOT NULL,
    features_json TEXT NOT NULL,
    observed_anomalies_json TEXT NOT NULL,
    summary TEXT,
    FOREIGN KEY (test_item_id) REFERENCES test_items(test_item_id),
    FOREIGN KEY (failure_mode_id) REFERENCES failure_modes(failure_mode_id)
);

CREATE TABLE IF NOT EXISTS association_rules (
    rule_id TEXT PRIMARY KEY,
    test_item_id TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    allowed_chemistries_json TEXT NOT NULL,
    applicable_cycle_start INTEGER NOT NULL,
    applicable_cycle_end INTEGER NOT NULL,
    failure_mode_ids_json TEXT NOT NULL,
    feature_names_json TEXT NOT NULL,
    description TEXT,
    FOREIGN KEY (test_item_id) REFERENCES test_items(test_item_id)
);

CREATE TABLE IF NOT EXISTS feature_normalizers (
    chemistry TEXT NOT NULL,
    feature_name TEXT NOT NULL,
    median REAL,
    iqr REAL,
    scale REAL,
    fallback TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    PRIMARY KEY (chemistry, feature_name)
);

CREATE TABLE IF NOT EXISTS known_failure_labels (
    batch_id TEXT PRIMARY KEY,
    known_failure_mode TEXT NOT NULL,
    expected_test_items_json TEXT NOT NULL,
    source TEXT,
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE TABLE IF NOT EXISTS recommendation_snapshots (
    batch_id TEXT PRIMARY KEY,
    config_fingerprint TEXT NOT NULL,
    response_json TEXT NOT NULL,
    FOREIGN KEY (batch_id) REFERENCES batches(batch_id)
);

CREATE INDEX IF NOT EXISTS idx_history_chemistry_item
    ON history_cases(chemistry, test_item_id);
CREATE INDEX IF NOT EXISTS idx_history_item
    ON history_cases(test_item_id);
CREATE INDEX IF NOT EXISTS idx_rules_item
    ON association_rules(test_item_id);
"""


class LabRepository:
    """Small repository owning schema creation, sample import and lookups."""

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        root: Path = PROJECT_ROOT,
        config_path: str | Path | None = None,
    ) -> None:
        self.root = root
        self.config = dict(config) if config is not None else load_config(config_path)
        self.paths = config_paths(self.config, root)
        self.database_path = self.paths["database"]

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def ensure_samples(self) -> None:
        required = ("batches", "history", "test_items", "failure_modes", "association_rules")
        if all(self.paths[name].exists() for name in required):
            return
        seed = _safe_int(self.config.get("sample_seed"), DEFAULT_SEED)
        generate_samples(self.paths["sample_dir"], seed=seed)

        # If paths are customised outside sample_dir, make the same generator
        # output available there as well.
        for name in required:
            source = self.paths["sample_dir"] / f"{name}.json"
            target = self.paths[name]
            if not target.exists() and source.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes())

    def sample_digest(self) -> str:
        digest = hashlib.sha256()
        for name in sorted(self.paths):
            if name == "database" or name == "sample_dir":
                continue
            path = self.paths[name]
            if path.exists():
                digest.update(name.encode("utf-8"))
                digest.update(path.read_bytes())
        return digest.hexdigest()

    def initialize(self, *, reset: bool = False) -> None:
        self.ensure_samples()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            if reset:
                table_names = [
                    "recommendation_snapshots",
                    "known_failure_labels",
                    "feature_normalizers",
                    "association_rules",
                    "history_cases",
                    "test_items",
                    "failure_modes",
                    "batches",
                    "metadata",
                ]
                for table_name in table_names:
                    connection.execute(f"DROP TABLE IF EXISTS {table_name}")
            connection.executescript(SCHEMA)
            connection.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            current_digest = _get_metadata(connection, "sample_digest")
            new_digest = self.sample_digest()
            batch_count = int(connection.execute("SELECT COUNT(*) FROM batches").fetchone()[0])
            if reset or batch_count == 0 or current_digest != new_digest:
                self._import_samples(connection, new_digest)

    def _import_samples(self, connection: sqlite3.Connection, digest: str) -> None:
        for table in (
            "recommendation_snapshots",
            "known_failure_labels",
            "feature_normalizers",
            "association_rules",
            "history_cases",
            "test_items",
            "failure_modes",
            "batches",
        ):
            connection.execute(f"DELETE FROM {table}")

        batches = _read_payload(self.paths["batches"], "batches")
        batch_rows = []
        for batch in batches:
            summary = batch.get("curve_summary") or {}
            batch_rows.append(
                (
                    str(batch.get("batch_id", "")),
                    str(batch.get("chemistry", "")),
                    _safe_int(batch.get("cycle_count")),
                    _safe_float(batch.get("capacity_retention_pct"), 0.0),
                    _safe_float(batch.get("internal_resistance_mohm"), 0.0),
                    _safe_float(batch.get("c_rate"), 0.0),
                    _safe_float(batch.get("ambient_temp_c"), 0.0),
                    str(batch.get("duty_regime", "")),
                    _canonical_json(summary),
                    0 if summary.get("curve_complete") is False else 1,
                )
            )
        connection.executemany(
            """
            INSERT INTO batches(
                batch_id, chemistry, cycle_count, capacity_retention_pct,
                internal_resistance_mohm, c_rate, ambient_temp_c, duty_regime,
                curve_summary_json, curve_complete
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            batch_rows,
        )

        failure_modes = _read_payload(self.paths["failure_modes"], "failure_modes")
        connection.executemany(
            """
            INSERT INTO failure_modes(
                failure_mode_id, failure_mode_label, associated_features_json, description
            ) VALUES (?, ?, ?, ?)
            """,
            [
                (
                    str(mode.get("failure_mode_id", "")),
                    str(mode.get("failure_mode_label", "")),
                    _canonical_json(mode.get("associated_features", [])),
                    str(mode.get("description", "")),
                )
                for mode in failure_modes
            ],
        )

        test_items = _read_payload(self.paths["test_items"], "test_items")
        connection.executemany(
            """
            INSERT INTO test_items(
                test_item_id, test_item_name, station_type, estimated_hours,
                resource_cost, supported_failure_modes_json, anomaly_features_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    str(item.get("test_item_id", "")),
                    str(item.get("test_item_name", "")),
                    str(item.get("station_type", "cycle")),
                    _safe_float(item.get("estimated_hours"), 0.0),
                    _safe_float(item.get("resource_cost"), 0.5),
                    _canonical_json(item.get("supported_failure_modes", [])),
                    _canonical_json(item.get("anomaly_features", [])),
                )
                for item in test_items
            ],
        )

        history = _read_payload(self.paths["history"], "history")
        history_rows = []
        for case in history:
            cycle_range = case.get("cycle_range") or [0, 0]
            if len(cycle_range) < 2:
                cycle_range = [0, 0]
            history_rows.append(
                (
                    str(case.get("case_id", "")),
                    str(case.get("chemistry", "")),
                    str(case.get("test_item_id", "")),
                    str(case.get("failure_mode_id", "")),
                    _safe_int(cycle_range[0]),
                    _safe_int(cycle_range[1]),
                    _canonical_json(case.get("conditions", {})),
                    _canonical_json(case.get("features", {})),
                    _canonical_json(case.get("observed_anomalies", [])),
                    str(case.get("summary", "")),
                )
            )
        connection.executemany(
            """
            INSERT INTO history_cases(
                case_id, chemistry, test_item_id, failure_mode_id,
                cycle_start, cycle_end, conditions_json, features_json,
                observed_anomalies_json, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            history_rows,
        )

        rules = _read_payload(self.paths["association_rules"], "association_rules")
        rule_rows = []
        for rule in rules:
            cycle_range = rule.get("applicable_cycle_range") or [0, 99999]
            rule_rows.append(
                (
                    str(rule.get("rule_id", "")),
                    str(rule.get("test_item_id", "")),
                    str(rule.get("rule_type", "association")),
                    _canonical_json(rule.get("allowed_chemistries", ["*"])),
                    _safe_int(cycle_range[0]),
                    _safe_int(cycle_range[1]),
                    _canonical_json(rule.get("failure_mode_ids", [])),
                    _canonical_json(rule.get("feature_names", [])),
                    str(rule.get("description", "")),
                )
            )
        connection.executemany(
            """
            INSERT INTO association_rules(
                rule_id, test_item_id, rule_type, allowed_chemistries_json,
                applicable_cycle_start, applicable_cycle_end,
                failure_mode_ids_json, feature_names_json, description
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rule_rows,
        )

        normalizers = build_normalizers(history)
        normal_rows = []
        for chemistry, features in normalizers.items():
            for feature_name in FEATURE_NAMES:
                params = features.get(feature_name, {})
                normal_rows.append(
                    (
                        chemistry,
                        feature_name,
                        params.get("median"),
                        params.get("iqr"),
                        params.get("scale"),
                        str(params.get("fallback", "no_samples")),
                        _safe_int(params.get("sample_count")),
                    )
                )
        connection.executemany(
            """
            INSERT INTO feature_normalizers(
                chemistry, feature_name, median, iqr, scale, fallback, sample_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            normal_rows,
        )

        labels_path = self.paths["known_failure_labels"]
        if labels_path.exists():
            labels = _read_payload(labels_path, "labels")
            connection.executemany(
                """
                INSERT INTO known_failure_labels(
                    batch_id, known_failure_mode, expected_test_items_json, source
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        str(label.get("batch_id", "")),
                        str(label.get("known_failure_mode", "")),
                        _canonical_json(label.get("expected_test_items", [])),
                        str(label.get("source", "")),
                    )
                    for label in labels
                ],
            )

        connection.execute(
            "INSERT OR REPLACE INTO metadata(key, value) VALUES('sample_digest', ?)",
            (digest,),
        )

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT b.*, l.known_failure_mode, l.expected_test_items_json, l.source AS label_source
                FROM batches b
                LEFT JOIN known_failure_labels l ON l.batch_id = b.batch_id
                WHERE b.batch_id = ?
                """,
                (batch_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["curve_summary"] = json.loads(result.pop("curve_summary_json"))
        result["curve_complete"] = bool(result["curve_complete"])
        result["expected_test_items"] = json.loads(result.pop("expected_test_items_json") or "[]")
        result["known_failure_mode"] = result.get("known_failure_mode")
        return result

    def list_batches(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT batch_id, chemistry, cycle_count, capacity_retention_pct,
                       curve_complete
                FROM batches
                ORDER BY batch_id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_history_cases(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT case_id, chemistry, test_item_id, failure_mode_id,
                       cycle_start, cycle_end, conditions_json, features_json,
                       observed_anomalies_json, summary
                FROM history_cases
                ORDER BY case_id
                """
            ).fetchall()
        return [self._decode_history_row(row) for row in rows]

    def _decode_history_row(self, row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["cycle_range"] = [result.pop("cycle_start"), result.pop("cycle_end")]
        result["conditions"] = json.loads(result.pop("conditions_json"))
        result["features"] = json.loads(result.pop("features_json"))
        result["observed_anomalies"] = json.loads(result.pop("observed_anomalies_json"))
        return result

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT h.case_id, h.chemistry, h.test_item_id, h.failure_mode_id,
                       h.cycle_start, h.cycle_end, h.conditions_json, h.features_json,
                       h.observed_anomalies_json, h.summary,
                       f.failure_mode_label, f.associated_features_json, f.description,
                       t.test_item_name, t.station_type
                FROM history_cases h
                LEFT JOIN failure_modes f ON f.failure_mode_id = h.failure_mode_id
                LEFT JOIN test_items t ON t.test_item_id = h.test_item_id
                WHERE h.case_id = ?
                """,
                (case_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["cycle_range"] = [result.pop("cycle_start"), result.pop("cycle_end")]
        result["conditions"] = json.loads(result.pop("conditions_json"))
        result["features"] = json.loads(result.pop("features_json"))
        result["observed_anomalies"] = json.loads(result.pop("observed_anomalies_json"))
        result["failure_mode"] = {
            "failure_mode_id": result["failure_mode_id"],
            "failure_mode_label": result.pop("failure_mode_label"),
            "associated_features": json.loads(result.pop("associated_features_json") or "[]"),
            "description": result.pop("description"),
        }
        result.pop("failure_mode_id", None)
        result["test_item_name"] = result.pop("test_item_name")
        result["station_type"] = result.pop("station_type")
        return result

    def get_failure_mode(self, failure_mode_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT failure_mode_id, failure_mode_label, associated_features_json,
                       description
                FROM failure_modes
                WHERE failure_mode_id = ?
                """,
                (failure_mode_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["associated_features"] = json.loads(result.pop("associated_features_json"))
        return result

    def get_failure_modes(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT failure_mode_id, failure_mode_label, associated_features_json,
                       description
                FROM failure_modes
                ORDER BY failure_mode_id
                """
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["associated_features"] = json.loads(item.pop("associated_features_json"))
            result.append(item)
        return result

    def get_test_items(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT test_item_id, test_item_name, station_type, estimated_hours,
                       resource_cost, supported_failure_modes_json, anomaly_features_json
                FROM test_items
                ORDER BY test_item_id
                """
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["supported_failure_modes"] = json.loads(item.pop("supported_failure_modes_json"))
            item["anomaly_features"] = json.loads(item.pop("anomaly_features_json"))
            result.append(item)
        return result

    def get_rules(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT rule_id, test_item_id, rule_type, allowed_chemistries_json,
                       applicable_cycle_start, applicable_cycle_end,
                       failure_mode_ids_json, feature_names_json, description
                FROM association_rules
                ORDER BY rule_id
                """
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["applicable_cycle_range"] = [
                item.pop("applicable_cycle_start"),
                item.pop("applicable_cycle_end"),
            ]
            item["allowed_chemistries"] = json.loads(item.pop("allowed_chemistries_json"))
            item["failure_mode_ids"] = json.loads(item.pop("failure_mode_ids_json"))
            item["feature_names"] = json.loads(item.pop("feature_names_json"))
            result.append(item)
        return result

    def get_normalizers(self) -> dict[str, Any]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT chemistry, feature_name, median, iqr, scale, fallback, sample_count
                FROM feature_normalizers
                ORDER BY chemistry, feature_name
                """
            ).fetchall()
        result: dict[str, Any] = {}
        for row in rows:
            item = dict(row)
            chemistry = item.pop("chemistry")
            feature_name = item.pop("feature_name")
            result.setdefault(chemistry, {})[feature_name] = item
        return result

    def get_known_label(self, batch_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT batch_id, known_failure_mode, expected_test_items_json, source
                FROM known_failure_labels
                WHERE batch_id = ?
                """,
                (batch_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["expected_test_items"] = json.loads(result.pop("expected_test_items_json"))
        return result

    def get_snapshot(self, batch_id: str, config_fingerprint: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT response_json, config_fingerprint
                FROM recommendation_snapshots
                WHERE batch_id = ?
                """,
                (batch_id,),
            ).fetchone()
        if row is None or row["config_fingerprint"] != config_fingerprint:
            return None
        return str(row["response_json"])

    def save_snapshot(self, batch_id: str, config_fingerprint: str, response_json: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO recommendation_snapshots(
                    batch_id, config_fingerprint, response_json
                ) VALUES (?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    config_fingerprint = excluded.config_fingerprint,
                    response_json = excluded.response_json
                """,
                (batch_id, config_fingerprint, response_json),
            )


def _get_metadata(connection: sqlite3.Connection, key: str) -> str | None:
    row = connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)).fetchone()
    return None if row is None else str(row["value"])


def remove_database(path: str | Path) -> None:
    database = Path(path)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(database) + suffix)
        if candidate.exists():
            candidate.unlink()
