"""SQLite 持久化、回读与增量更新（业务要求 6、7）。

每张表都同时保存结构化列与 canonical_json：
- 结构化列支撑按实验标识、按数据版本两条查询路径；
- canonical_json 使用 sort_keys、紧凑分隔符生成，回读时与内存 canonical 逐字节比对。
"""

import json
import sqlite3

from .models import canonical

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    experiment_id TEXT PRIMARY KEY,
    data_version TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alignment_maps (
    experiment_id TEXT PRIMARY KEY,
    data_version TEXT NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS downsampling (
    experiment_id TEXT PRIMARY KEY,
    data_version TEXT NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS anomalies (
    experiment_id TEXT NOT NULL,
    anomaly_index INTEGER NOT NULL,
    data_version TEXT NOT NULL,
    anomaly_type TEXT NOT NULL,
    channel TEXT NOT NULL,
    segment INTEGER NOT NULL,
    canonical_json TEXT NOT NULL,
    PRIMARY KEY (experiment_id, anomaly_index)
);
CREATE TABLE IF NOT EXISTS differences (
    diff_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    data_version TEXT NOT NULL,
    experiment_a TEXT NOT NULL,
    experiment_b TEXT NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS version_switch_differences (
    diff_id TEXT PRIMARY KEY,
    data_version TEXT NOT NULL,
    experiment_a TEXT NOT NULL,
    experiment_b TEXT NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ranking (
    experiment_id TEXT PRIMARY KEY,
    data_version TEXT NOT NULL,
    rank INTEGER,
    comparable INTEGER NOT NULL,
    canonical_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(db_path):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def _as_text(obj):
    return canonical(obj).decode("utf-8")


def replace_experiment_artifacts(
    connection,
    experiment_dict,
    alignment,
    downsampling,
    anomaly_list,
):
    experiment_id = experiment_dict["experiment_id"]
    data_version = experiment_dict["data_version"]
    connection.execute(
        "INSERT OR REPLACE INTO experiments VALUES (?, ?, ?, ?)",
        (
            experiment_id,
            data_version,
            experiment_dict["content_hash"],
            _as_text(experiment_dict),
        ),
    )
    connection.execute(
        "INSERT OR REPLACE INTO alignment_maps VALUES (?, ?, ?)",
        (experiment_id, data_version, _as_text(alignment)),
    )
    connection.execute(
        "INSERT OR REPLACE INTO downsampling VALUES (?, ?, ?)",
        (experiment_id, data_version, _as_text(downsampling)),
    )
    connection.execute(
        "DELETE FROM anomalies WHERE experiment_id = ?", (experiment_id,)
    )
    for index, anomaly in enumerate(anomaly_list):
        connection.execute(
            "INSERT INTO anomalies VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                experiment_id,
                index,
                anomaly["data_version"],
                anomaly["type"],
                anomaly["channel"],
                int(anomaly["segment"]),
                _as_text(anomaly),
            ),
        )


def replace_difference_rows(connection, scope, rows):
    connection.execute(
        "DELETE FROM differences WHERE scope = ?", (scope,)
    )
    for index, row in enumerate(rows):
        diff_id = (
            f"{scope}|{row['data_version']}|{row['experiment_a']}|"
            f"{row['experiment_b']}|{row['channel']}|{index}"
        )
        connection.execute(
            "INSERT INTO differences VALUES (?, ?, ?, ?, ?, ?)",
            (
                diff_id,
                scope,
                row["data_version"],
                row["experiment_a"],
                row["experiment_b"],
                _as_text(row),
            ),
        )


def replace_version_switch_rows(connection, rows):
    connection.execute("DELETE FROM version_switch_differences")
    for index, row in enumerate(rows):
        diff_id = (
            f"switch|{row['data_version']}|{row['experiment_a']}|"
            f"{row['experiment_b']}|{row['channel']}|{index}"
        )
        connection.execute(
            "INSERT INTO version_switch_differences VALUES (?, ?, ?, ?, ?)",
            (
                diff_id,
                row["data_version"],
                row["experiment_a"],
                row["experiment_b"],
                _as_text(row),
            ),
        )


def replace_ranking(connection, ranking):
    connection.execute("DELETE FROM ranking")
    for entry in ranking["overall_ranking"]:
        connection.execute(
            "INSERT INTO ranking VALUES (?, ?, ?, ?, ?)",
            (
                entry["experiment_id"],
                entry["data_version"],
                int(entry["rank"]),
                1,
                _as_text(entry),
            ),
        )
    for entry in ranking["excluded"]:
        connection.execute(
            "INSERT INTO ranking VALUES (?, ?, ?, ?, ?)",
            (
                entry["experiment_id"],
                entry["data_version"],
                None,
                0,
                _as_text(entry),
            ),
        )
    connection.execute(
        "INSERT OR REPLACE INTO run_meta VALUES (?, ?)",
        ("ranking_weights", _as_text(ranking["weights"])),
    )
    connection.execute(
        "INSERT OR REPLACE INTO run_meta VALUES (?, ?)",
        ("ranking_by_version", _as_text(ranking["ranking_by_version"])),
    )


def delete_experiment(connection, experiment_id):
    for table in (
        "experiments",
        "alignment_maps",
        "downsampling",
        "anomalies",
        "ranking",
    ):
        connection.execute(
            f"DELETE FROM {table} WHERE experiment_id = ?", (experiment_id,)
        )


def stored_hashes(connection):
    return dict(
        connection.execute(
            "SELECT experiment_id, content_hash FROM experiments"
        ).fetchall()
    )


def stored_experiment_ids(connection):
    return {
        row[0]
        for row in connection.execute(
            "SELECT experiment_id FROM experiments"
        ).fetchall()
    }


def query_by_experiment(connection, experiment_id):
    """查询路径一：按实验标识回读全部产物。"""
    experiment_row = connection.execute(
        "SELECT canonical_json FROM experiments WHERE experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    if experiment_row is None:
        return None
    alignment = connection.execute(
        "SELECT canonical_json FROM alignment_maps WHERE experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    downsampling = connection.execute(
        "SELECT canonical_json FROM downsampling WHERE experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    anomalies = connection.execute(
        "SELECT canonical_json FROM anomalies WHERE experiment_id = ? "
        "ORDER BY anomaly_index",
        (experiment_id,),
    ).fetchall()
    ranking = connection.execute(
        "SELECT canonical_json FROM ranking WHERE experiment_id = ?",
        (experiment_id,),
    ).fetchone()
    return {
        "experiment": json.loads(experiment_row[0]),
        "alignment_map": json.loads(alignment[0]) if alignment else None,
        "downsampling": json.loads(downsampling[0]) if downsampling else None,
        "anomalies": [json.loads(row[0]) for row in anomalies],
        "ranking": json.loads(ranking[0]) if ranking else None,
    }


def query_by_data_version(connection, data_version):
    """查询路径二：按数据版本回读实验、差异和排序。"""
    experiments = [
        json.loads(row[0])
        for row in connection.execute(
            "SELECT canonical_json FROM experiments WHERE data_version = ? "
            "ORDER BY experiment_id",
            (data_version,),
        ).fetchall()
    ]
    differences = [
        json.loads(row[0])
        for row in connection.execute(
            "SELECT canonical_json FROM differences WHERE data_version = ? "
            "ORDER BY diff_id",
            (data_version,),
        ).fetchall()
    ]
    rankings = [
        json.loads(row[0])
        for row in connection.execute(
            "SELECT canonical_json FROM ranking WHERE data_version = ? "
            "ORDER BY comparable DESC, rank ASC, experiment_id ASC",
            (data_version,),
        ).fetchall()
    ]
    return {
        "data_version": data_version,
        "experiments": experiments,
        "differences": differences,
        "ranking": rankings,
    }


def verify_roundtrip(connection, expected_bundle):
    """回读结果与内存 canonical 逐字节比对，返回不一致项列表。"""
    mismatches = []
    for experiment in expected_bundle["experiments"]:
        experiment_id = experiment["experiment_id"]
        stored = query_by_experiment(connection, experiment_id)
        if stored is None:
            mismatches.append(f"{experiment_id}:missing")
            continue
        checks = (
            ("experiment", experiment),
            (
                "alignment_map",
                expected_bundle["alignment_maps"][experiment_id],
            ),
            (
                "downsampling",
                expected_bundle["downsampling"][experiment_id],
            ),
        )
        for name, expected in checks:
            if stored[name] is None or canonical(stored[name]) != canonical(expected):
                mismatches.append(f"{experiment_id}:{name}")
        expected_anomalies = expected_bundle["anomalies"][experiment_id]
        if len(stored["anomalies"]) != len(expected_anomalies):
            mismatches.append(f"{experiment_id}:anomalies_length")
        else:
            for index, anomaly in enumerate(expected_anomalies):
                if canonical(stored["anomalies"][index]) != canonical(anomaly):
                    mismatches.append(f"{experiment_id}:anomaly[{index}]")
    return mismatches

