"""SQLite 持久化与按采样点编号回查。

所有结果表在每次运行时重建（事务内 DROP/CREATE/INSERT），同一配置重复运行
得到一致内容；数据库文件落盘后，新进程通过 query 子命令即可回查
“某点被划入某簇的依据 + 预测明细 + 异常证据”，重启后依然可查。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .config import PROPERTIES, config_sha256


def connect(db_path: str | Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _write_table(conn: sqlite3.Connection, name: str, columns: list[tuple[str, str]],
                 rows: list[dict[str, Any]], primary_key: str | None = None,
                 drop: bool = True) -> None:
    if drop:
        conn.execute(f"DROP TABLE IF EXISTS {name}")
    col_defs = [f"{col} {dtype}" for col, dtype in columns]
    if primary_key:
        col_defs.append(f"PRIMARY KEY ({primary_key})")
    conn.execute(f"CREATE TABLE {name} (\n  " + ",\n  ".join(col_defs) + "\n)")
    if not rows:
        return
    keys = [col for col, _ in columns]
    placeholders = ",".join("?" for _ in keys)
    conn.executemany(
        f"INSERT INTO {name} ({','.join(keys)}) VALUES ({placeholders})",
        [[_to_db_value(row.get(key)) for key in keys] for row in rows],
    )


def _to_db_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, bool):
        return int(value)
    return value


def persist_all(db_path: str | Path, cfg: dict[str, Any], bundle: dict[str, Any]) -> Path:
    """把管线全部结果写入 SQLite。bundle 由 pipeline.build_bundle 组装。"""
    db_path = Path(db_path)
    conn = connect(db_path)
    try:
        with conn:
            conn.execute("DROP TABLE IF EXISTS run_meta")
            conn.execute("CREATE TABLE run_meta (key TEXT PRIMARY KEY, value TEXT)")
            meta = {
                "pipeline_version": cfg.get("pipeline_version", "1.0.0"),
                "seed": str(cfg["seed"]),
                "config_sha256": config_sha256(cfg),
                "db_note": "土壤空间聚类/特征选择/GP预测/异常清单持久化；query 子命令按采样点回查",
                "tables": ",".join([
                    "load_issues", "valid_samples", "graph_edges", "graph_components",
                    "embeddings", "k_selection", "clusters", "cluster_centers",
                    "feature_importance", "feature_selection_meta", "gp_kernel_params",
                    "gp_predictions", "variance_spikes", "anomalies", "priority_regions",
                ]),
            }
            conn.executemany("INSERT INTO run_meta(key,value) VALUES(?,?)",
                             list(meta.items()))

            _write_table(conn, "load_issues", [
                ("severity", "TEXT"), ("table_name", "TEXT"), ("source_file", "TEXT"),
                ("record_key", "TEXT"), ("field_path", "TEXT"), ("code", "TEXT"),
                ("message", "TEXT"), ("raw_value", "TEXT"),
            ], [
                {"severity": i["severity"], "table_name": i["table"],
                 "source_file": i["source_file"], "record_key": i["record_key"],
                 "field_path": i["field_path"], "code": i["code"],
                 "message": i["message"], "raw_value": i.get("raw_value", "")}
                for i in bundle["issues"]
            ], primary_key=None)

            sample_cols = [("sample_id", "TEXT")] + [(prop, "REAL") for prop in PROPERTIES] + [
                ("x_m", "REAL"), ("y_m", "REAL"), ("horizon_description", "TEXT")]
            _write_table(conn, "valid_samples", sample_cols, bundle["valid_sample_rows"],
                         primary_key="sample_id")

            _write_table(conn, "graph_edges", [
                ("edge_id", "TEXT"), ("source", "TEXT"), ("sample_id_a", "TEXT"),
                ("sample_id_b", "TEXT"), ("distance_m", "REAL"), ("weight", "REAL"),
            ], bundle["graph_edge_rows"])

            _write_table(conn, "graph_components", [
                ("component_id", "INTEGER"), ("size", "INTEGER"),
                ("member_ids", "TEXT"), ("is_isolated", "INTEGER"),
            ], bundle["component_rows"], primary_key="component_id")

            dim = int(cfg["graph"]["embedding_dim"])
            emb_cols = [("sample_id", "TEXT"), ("component_id", "INTEGER"),
                        ("component_size", "INTEGER"), ("degree", "REAL"),
                        ("cross_component_incomparable", "INTEGER")]
            for prefix in ("spec_e", "nontriv_e", "local_e"):
                emb_cols += [(f"{prefix}{j}", "REAL") for j in range(dim)]
            _write_table(conn, "embeddings", emb_cols, bundle["embedding_rows"],
                         primary_key="sample_id")

            _write_table(conn, "k_selection", [
                ("k", "INTEGER"), ("silhouette", "REAL"), ("inertia", "REAL"),
                ("silhouette_norm", "REAL"), ("inertia_norm", "REAL"),
                ("joint_score", "REAL"), ("selected", "INTEGER"),
            ], bundle["k_selection_rows"], primary_key="k")

            _write_table(conn, "clusters", [
                ("sample_id", "TEXT"), ("cluster_label", "INTEGER"),
                ("cluster_name", "TEXT"), ("k_chosen", "INTEGER"),
                ("traditional_label", "INTEGER"),
                ("distances_to_centroids_json", "TEXT"),
                ("assignment_basis_json", "TEXT"),
            ], bundle["cluster_rows"], primary_key="sample_id")

            _write_table(conn, "cluster_centers", [
                ("cluster_label", "INTEGER"), ("property", "TEXT"),
                ("property_cn", "TEXT"), ("n_points", "INTEGER"),
                ("center_mean", "REAL"), ("center_std", "REAL"),
                ("center_median", "REAL"),
            ], bundle["cluster_center_rows"], primary_key="cluster_label,property")

            _write_table(conn, "feature_importance", [
                ("rank", "INTEGER"), ("property", "TEXT"), ("property_cn", "TEXT"),
                ("perm_importance_mean", "REAL"), ("perm_importance_std", "REAL"),
                ("anova_f", "REAL"), ("anova_p", "TEXT"),
                ("max_abs_corr_with", "TEXT"), ("max_abs_corr", "REAL"),
                ("selected", "INTEGER"), ("rejection_reason", "TEXT"),
            ], bundle["feature_rows"], primary_key="property")

            conn.execute("DROP TABLE IF EXISTS feature_selection_meta")
            conn.execute("CREATE TABLE feature_selection_meta (key TEXT PRIMARY KEY, value TEXT)")
            selection = bundle["feature_selection"]
            conn.executemany(
                "INSERT INTO feature_selection_meta(key,value) VALUES(?,?)",
                [("selected_features", json.dumps(selection["selected_features"],
                                                  ensure_ascii=False)),
                 ("rejected_features", json.dumps(selection["rejected_features"],
                                                   ensure_ascii=False)),
                 ("rules", json.dumps(selection["rules"], ensure_ascii=False)),
                 ("baseline_accuracy", str(selection["classifier_baseline_accuracy"]))],
            )

            _write_table(conn, "gp_kernel_params", [
                ("property", "TEXT"), ("params_json", "TEXT"),
                ("scalers_json", "TEXT"), ("nll", "REAL"),
            ], bundle["gp_param_rows"], primary_key="property")

            _write_table(conn, "gp_predictions", [
                ("sample_id", "TEXT"), ("property", "TEXT"), ("observed", "REAL"),
                ("pred_mean", "REAL"), ("pred_var", "REAL"), ("pred_std", "REAL"),
                ("ci_low_95", "REAL"), ("ci_high_95", "REAL"), ("ci_width_95", "REAL"),
                ("prediction_mode", "TEXT"),
            ], bundle["gp_prediction_rows"], primary_key="sample_id,property")

            _write_table(conn, "variance_spikes", [
                ("sample_id", "TEXT"), ("property", "TEXT"), ("pred_var", "REAL"),
                ("pred_std", "REAL"), ("ci_width", "REAL"), ("var_median", "REAL"),
                ("var_ratio_to_median", "REAL"), ("robust_mad_z", "REAL"),
                ("kernel_params_json", "TEXT"), ("neighborhood_size", "INTEGER"),
                ("loo_train_n", "INTEGER"), ("diagnosis", "TEXT"),
            ], bundle["spike_rows"], primary_key="sample_id,property")

            _write_table(conn, "anomalies", [
                ("sample_id", "TEXT"), ("anomaly_type", "TEXT"), ("severity", "TEXT"),
                ("severity_weight", "REAL"), ("flagged_properties", "TEXT"),
                ("max_score", "REAL"), ("x_m", "REAL"), ("y_m", "REAL"),
                ("graph_degree", "INTEGER"), ("component_id", "INTEGER"),
                ("component_size", "INTEGER"), ("suggested_radius_m", "INTEGER"),
                ("evidence_json", "TEXT"),
            ], bundle["anomaly_rows"], primary_key="sample_id,anomaly_type")

            _write_table(conn, "priority_regions", [
                ("region_id", "TEXT"), ("priority_rank", "INTEGER"),
                ("center_x_m", "REAL"), ("center_y_m", "REAL"), ("radius_m", "INTEGER"),
                ("n_anomaly_points", "INTEGER"), ("anomaly_ids", "TEXT"),
                ("member_ids_expanded", "TEXT"), ("anomaly_types", "TEXT"),
                ("properties", "TEXT"), ("priority_score", "REAL"), ("reason", "TEXT"),
            ], bundle["region_rows"], primary_key="region_id")
    finally:
        conn.close()
    return db_path


def query_sample(db_path: str | Path, sample_id: str) -> dict[str, Any]:
    """按采样点编号回查簇归属依据、预测明细与异常证据。"""
    conn = connect(db_path)
    try:
        result: dict[str, Any] = {"sample_id": sample_id, "found": False}
        row = conn.execute("SELECT * FROM valid_samples WHERE sample_id=?",
                           (sample_id,)).fetchone()
        if row is None:
            issue = conn.execute(
                "SELECT * FROM load_issues WHERE record_key=? ORDER BY rowid",
                (sample_id,)).fetchall()
            result["load_issues"] = [dict(item) for item in issue]
            return result
        result["found"] = True
        result["valid_sample"] = dict(row)

        emb = conn.execute("SELECT * FROM embeddings WHERE sample_id=?",
                           (sample_id,)).fetchone()
        result["embedding"] = dict(emb) if emb else None

        cluster = conn.execute("SELECT * FROM clusters WHERE sample_id=?",
                               (sample_id,)).fetchone()
        if cluster:
            cluster_dict = dict(cluster)
            cluster_dict["distances_to_centroids"] = json.loads(
                cluster_dict.pop("distances_to_centroids_json") or "{}")
            cluster_dict["assignment_basis"] = json.loads(
                cluster_dict.pop("assignment_basis_json") or "{}")
            result["cluster"] = cluster_dict
            centers = conn.execute(
                "SELECT * FROM cluster_centers WHERE cluster_label=?",
                (cluster_dict["cluster_label"],)).fetchall()
            result["cluster_centers"] = [dict(item) for item in centers]

        result["gp_predictions"] = [
            dict(item) for item in conn.execute(
                "SELECT * FROM gp_predictions WHERE sample_id=? ORDER BY property",
                (sample_id,)).fetchall()
        ]
        result["variance_spikes"] = [
            dict(item) for item in conn.execute(
                "SELECT sample_id,property,pred_var,ci_width,var_ratio_to_median,"
                "neighborhood_size,kernel_params_json FROM variance_spikes "
                "WHERE sample_id=? ORDER BY property", (sample_id,)).fetchall()
        ]
        result["anomalies"] = [
            dict(item) for item in conn.execute(
                "SELECT sample_id,anomaly_type,severity,flagged_properties,max_score,"
                "suggested_radius_m,evidence_json FROM anomalies WHERE sample_id=? "
                "ORDER BY anomaly_type", (sample_id,)).fetchall()
        ]
        result["load_issues"] = [
            dict(item) for item in conn.execute(
                "SELECT severity,table_name,field_path,code,message FROM load_issues "
                "WHERE record_key=? ORDER BY rowid", (sample_id,)).fetchall()
        ]
        result["graph_edges"] = [
            dict(item) for item in conn.execute(
                "SELECT edge_id,source,sample_id_a,sample_id_b,distance_m,weight "
                "FROM graph_edges WHERE sample_id_a=? OR sample_id_b=? ORDER BY weight DESC",
                (sample_id, sample_id)).fetchall()
        ]
        meta = conn.execute("SELECT key,value FROM run_meta").fetchall()
        result["run_meta"] = {item["key"]: item["value"] for item in meta}
        return result
    finally:
        conn.close()
