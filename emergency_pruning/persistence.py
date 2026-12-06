from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from .config import PruneConfig
from .data import Dataset
from .errors import E_CONFIG, E_INDEX, E_DB, BusinessError
from .model import TinyLM
from .pruning import PruningPlan
from .stats import LayerImportance

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    verdict TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    summary TEXT NOT NULL,
    report_json TEXT NOT NULL,
    db_path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS labels (
    run_id TEXT NOT NULL,
    label_id TEXT NOT NULL,
    name TEXT NOT NULL,
    group_id TEXT NOT NULL,
    group_name TEXT NOT NULL,
    keywords_json TEXT NOT NULL,
    PRIMARY KEY (run_id, label_id)
);
CREATE TABLE IF NOT EXISTS samples (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    split TEXT NOT NULL,
    label_id TEXT NOT NULL,
    label_name TEXT NOT NULL,
    group_id TEXT NOT NULL,
    group_name TEXT NOT NULL,
    dependency_type TEXT NOT NULL,
    template_id TEXT NOT NULL,
    text TEXT NOT NULL,
    token_ids_json TEXT NOT NULL,
    critical_channels_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sample_id)
);
CREATE TABLE IF NOT EXISTS layer_channel_stats (
    run_id TEXT NOT NULL,
    layer_name TEXT NOT NULL,
    layer_order INTEGER NOT NULL,
    channel_index INTEGER NOT NULL,
    mean_abs_activation REAL NOT NULL,
    rank INTEGER NOT NULL,
    contributing_sample_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, layer_name, channel_index)
);
CREATE TABLE IF NOT EXISTS sample_contributions (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    split TEXT NOT NULL,
    label_id TEXT NOT NULL,
    dependency_type TEXT NOT NULL,
    layer_name TEXT NOT NULL,
    channel_count INTEGER NOT NULL,
    activation_observations INTEGER NOT NULL,
    nonzero_channel_means INTEGER NOT NULL,
    dominant_channel_hits INTEGER NOT NULL,
    contribution_score REAL NOT NULL,
    PRIMARY KEY (run_id, sample_id, layer_name)
);
CREATE TABLE IF NOT EXISTS pruning_plans (
    run_id TEXT NOT NULL,
    layer_name TEXT NOT NULL,
    layer_order INTEGER NOT NULL,
    channel_count INTEGER NOT NULL,
    group_width INTEGER NOT NULL,
    group_count INTEGER NOT NULL,
    requested_ratio REAL NOT NULL,
    prune_group_count INTEGER NOT NULL,
    actual_ratio REAL NOT NULL,
    retained_channels_json TEXT NOT NULL,
    pruned_channels_json TEXT NOT NULL,
    retained_groups_json TEXT NOT NULL,
    pruned_groups_json TEXT NOT NULL,
    group_scores_json TEXT NOT NULL,
    group_ranking_json TEXT NOT NULL,
    PRIMARY KEY (run_id, layer_name)
);
CREATE TABLE IF NOT EXISTS calibration_channels (
    run_id TEXT NOT NULL,
    layer_name TEXT NOT NULL,
    retained_position INTEGER NOT NULL,
    original_channel INTEGER NOT NULL,
    scale REAL NOT NULL,
    reference_mean REAL NOT NULL,
    pruned_raw_mean REAL NOT NULL,
    calibrated_mean REAL NOT NULL,
    deviation_before REAL NOT NULL,
    deviation_after REAL NOT NULL,
    PRIMARY KEY (run_id, layer_name, retained_position)
);
CREATE TABLE IF NOT EXISTS label_evaluation (
    run_id TEXT NOT NULL,
    label_id TEXT NOT NULL,
    label_name TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    accuracy_before REAL NOT NULL,
    accuracy_after REAL NOT NULL,
    accuracy_drop REAL NOT NULL,
    consistency REAL NOT NULL,
    flip_count INTEGER NOT NULL,
    flipped_sample_ids_json TEXT NOT NULL,
    harmful_flip_sample_ids_json TEXT NOT NULL,
    first_trigger_sample_id TEXT,
    PRIMARY KEY (run_id, label_id)
);
CREATE TABLE IF NOT EXISTS flip_records (
    run_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    label_id TEXT NOT NULL,
    dependency_type TEXT NOT NULL,
    text TEXT NOT NULL,
    pred_before TEXT NOT NULL,
    pred_after TEXT NOT NULL,
    confidence_before REAL NOT NULL,
    confidence_after REAL NOT NULL,
    correct_before INTEGER NOT NULL,
    correct_after INTEGER NOT NULL,
    changed INTEGER NOT NULL,
    harmful_flip INTEGER NOT NULL,
    PRIMARY KEY (run_id, sample_id)
);
CREATE TABLE IF NOT EXISTS confusion_pairs (
    run_id TEXT NOT NULL,
    true_label_id TEXT NOT NULL,
    predicted_label_id TEXT NOT NULL,
    true_label_name TEXT NOT NULL,
    predicted_label_name TEXT NOT NULL,
    count_before INTEGER NOT NULL,
    count_after INTEGER NOT NULL,
    sample_ids_json TEXT NOT NULL,
    PRIMARY KEY (run_id, true_label_id, predicted_label_id)
);
CREATE TABLE IF NOT EXISTS efficiency_metrics (
    run_id TEXT NOT NULL,
    phase TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    layer_name TEXT NOT NULL DEFAULT '',
    value REAL NOT NULL,
    PRIMARY KEY (run_id, phase, metric_name, layer_name)
);
CREATE TABLE IF NOT EXISTS pruned_weight_tensors (
    run_id TEXT NOT NULL,
    tensor_name TEXT NOT NULL,
    shape_json TEXT NOT NULL,
    dtype TEXT NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (run_id, tensor_name)
);
CREATE TABLE IF NOT EXISTS artifact_files (
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, kind, path)
);
"""


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error as exc:
        raise BusinessError(E_DB, f"cannot open SQLite database: {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def export_weights_npz(weights_path: str | Path, model: TinyLM) -> Path:
    path = Path(weights_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    for name, array in model.weights.items():
        arrays[name.replace(".", "__")] = np.asarray(array)
    if model.scales:
        for layer_name, scale in model.scales.items():
            arrays[f"calibration__{layer_name.replace('.', '__')}__scale"] = np.asarray(scale)
    np.savez_compressed(path, **arrays)
    return path


def _store_tensor(conn: sqlite3.Connection, run_id: str, tensor_name: str, array: np.ndarray) -> None:
    array = np.asarray(array)
    conn.execute(
        """
        INSERT OR REPLACE INTO pruned_weight_tensors
            (run_id, tensor_name, shape_json, dtype, data)
        VALUES (?, ?, ?, ?, ?)
        """,
        (run_id, tensor_name, json.dumps(list(array.shape)), str(array.dtype), array.tobytes()),
    )


def persist_run(
    db_path: str | Path,
    run_id: str,
    created_at: str,
    config: PruneConfig,
    report: dict[str, Any],
    dataset: Dataset,
    importance_by_layer: dict[str, LayerImportance],
    plan: PruningPlan,
    calibration_rows: list[dict[str, Any]],
    pruned_model: TinyLM,
    artifact_paths: dict[str, str],
) -> Path:
    conn = connect_db(db_path)
    try:
        verdict = report["verdict"]
        conn.execute(
            """
            INSERT OR REPLACE INTO runs
                (run_id, created_at, seed, config_json, verdict, reason_code, summary, report_json, db_path)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                created_at,
                config.seed,
                json.dumps(config.to_dict(), ensure_ascii=False),
                verdict["decision"],
                verdict["reason_code"],
                verdict["summary"],
                json.dumps(report, ensure_ascii=False),
                str(Path(db_path).resolve()),
            ),
        )

        for label in dataset.labels:
            conn.execute(
                "INSERT OR REPLACE INTO labels VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    label["label_id"],
                    label["name"],
                    label["group_id"],
                    label["group_name"],
                    json.dumps(label["keywords"], ensure_ascii=False),
                ),
            )

        for sample in dataset.all_samples:
            conn.execute(
                "INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    sample.sample_id,
                    sample.split,
                    sample.label_id,
                    sample.label_name,
                    sample.group_id,
                    sample.group_name,
                    sample.dependency_type,
                    sample.template_id,
                    sample.text,
                    json.dumps(sample.token_ids),
                    json.dumps(sample.critical_channels, ensure_ascii=False),
                ),
            )

        layer_order_map = {name: index for index, name in enumerate(("attn.qkv", "attn.out", "ffn.fc1", "ffn.fc2", "classifier"))}
        for layer_name, importance in importance_by_layer.items():
            for row in importance.channel_rows():
                conn.execute(
                    """
                    INSERT OR REPLACE INTO layer_channel_stats
                        (run_id, layer_name, layer_order, channel_index, mean_abs_activation, rank, contributing_sample_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        layer_name,
                        layer_order_map.get(layer_name, 999),
                        row["channel_index"],
                        row["mean_abs_activation"],
                        row["rank"],
                        row["contributing_sample_count"],
                    ),
                )

        for contribution in report.get("sample_contributions", []):
            conn.execute(
                "INSERT OR REPLACE INTO sample_contributions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    contribution["sample_id"],
                    contribution["split"],
                    contribution["label_id"],
                    contribution["dependency_type"],
                    contribution["layer_name"],
                    contribution["channel_count"],
                    contribution["activation_observations"],
                    contribution["nonzero_channel_means"],
                    contribution["dominant_channel_hits"],
                    contribution["contribution_score"],
                ),
            )

        for layer_name, layer_plan in plan.to_dict()["layers"].items():
            conn.execute(
                """
                INSERT OR REPLACE INTO pruning_plans VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    run_id,
                    layer_name,
                    layer_plan["layer_order"],
                    layer_plan["channel_count"],
                    layer_plan["group_width"],
                    layer_plan["group_count"],
                    layer_plan["requested_ratio"],
                    layer_plan["prune_group_count"],
                    layer_plan["actual_pruning_ratio"],
                    json.dumps(layer_plan["retained_channels"]),
                    json.dumps(layer_plan["pruned_channels"]),
                    json.dumps(layer_plan["retained_groups"]),
                    json.dumps(layer_plan["pruned_groups"]),
                    json.dumps(layer_plan["group_scores"]),
                    json.dumps(layer_plan["group_ranking"]),
                ),
            )

        for row in calibration_rows:
            conn.execute(
                "INSERT OR REPLACE INTO calibration_channels VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    row["layer_name"],
                    row["retained_position"],
                    row["original_channel"],
                    row["scale"],
                    row["reference_mean"],
                    row["pruned_raw_mean"],
                    row["calibrated_mean"],
                    row["deviation_before"],
                    row["deviation_after"],
                ),
            )

        for label_id, metric in report["evaluation"]["labels"].items():
            conn.execute(
                "INSERT OR REPLACE INTO label_evaluation VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    label_id,
                    metric["label_name"],
                    metric["sample_count"],
                    metric["accuracy_before"],
                    metric["accuracy_after"],
                    metric["accuracy_drop"],
                    metric["consistency"],
                    metric["flip_count"],
                    json.dumps(metric["flipped_sample_ids"], ensure_ascii=False),
                    json.dumps(metric["harmful_flip_sample_ids"], ensure_ascii=False),
                    metric["first_trigger_sample_id"],
                ),
            )

        for record in report["evaluation"]["records"]:
            conn.execute(
                "INSERT OR REPLACE INTO flip_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    record["sample_id"],
                    record["label_id"],
                    record["dependency_type"],
                    record["text"],
                    record["pred_before"],
                    record["pred_after"],
                    record["confidence_before"],
                    record["confidence_after"],
                    int(record["correct_before"]),
                    int(record["correct_after"]),
                    int(record["changed"]),
                    int(record["harmful_flip"]),
                ),
            )

        for pair in report["evaluation"]["confusion_pairs"]:
            conn.execute(
                "INSERT OR REPLACE INTO confusion_pairs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    pair["true_label_id"],
                    pair["predicted_label_id"],
                    pair["true_label_name"],
                    pair["predicted_label_name"],
                    pair["count_before"],
                    pair["count_after"],
                    json.dumps(pair["sample_ids_after"], ensure_ascii=False),
                ),
            )

        efficiency = report["efficiency"]
        for phase in ("before", "after"):
            phase_data = efficiency[phase]
            latency = phase_data["latency"]
            for metric_name, value in latency.items():
                if metric_name in ("batch_size", "repeats", "warmup"):
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO efficiency_metrics VALUES (?, ?, ?, ?, ?)",
                    (run_id, phase, metric_name, "", float(value)),
                )
            for layer_name, sparsity in phase_data["activation_sparsity"].items():
                conn.execute(
                    "INSERT OR REPLACE INTO efficiency_metrics VALUES (?, ?, ?, ?, ?)",
                    (run_id, phase, "activation_sparsity", layer_name, float(sparsity)),
                )
            for metric_name in ("nonzero_parameters", "total_parameters"):
                conn.execute(
                    "INSERT OR REPLACE INTO efficiency_metrics VALUES (?, ?, ?, ?, ?)",
                    (run_id, phase, metric_name, "", float(phase_data[metric_name])),
                )

        for tensor_name, array in pruned_model.weights.items():
            _store_tensor(conn, run_id, tensor_name, array)
        if pruned_model.scales:
            for layer_name, scale in pruned_model.scales.items():
                _store_tensor(conn, run_id, f"calibration.{layer_name}.scale", scale)

        for kind, path in artifact_paths.items():
            conn.execute(
                "INSERT OR REPLACE INTO artifact_files VALUES (?, ?, ?, ?)",
                (run_id, kind, str(Path(path).resolve()), created_at),
            )

        conn.commit()
        return Path(db_path)
    except sqlite3.Error as exc:
        conn.rollback()
        raise BusinessError(E_DB, f"failed to persist run to SQLite: {exc}") from exc
    finally:
        conn.close()


def _resolve_run_id(conn: sqlite3.Connection, run_id: str | None) -> str:
    if run_id:
        row = conn.execute("SELECT run_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise BusinessError(E_CONFIG, f"run_id not found in SQLite: {run_id}")
        return str(row["run_id"])
    row = conn.execute("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
    if row is None:
        raise BusinessError(E_CONFIG, "SQLite database has no pruning run; execute the run command first")
    return str(row["run_id"])


def _db_or_raise(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if not path.exists():
        raise BusinessError(E_CONFIG, f"SQLite database does not exist: {path}; run the pipeline first")
    return connect_db(path)


def query_by_label(db_path: str | Path, label_id: str, run_id: str | None = None) -> dict[str, Any]:
    conn = _db_or_raise(db_path)
    try:
        resolved_run = _resolve_run_id(conn, run_id)
        label_row = conn.execute(
            "SELECT * FROM labels WHERE run_id = ? AND label_id = ?", (resolved_run, label_id)
        ).fetchone()
        if label_row is None:
            available = [row["label_id"] for row in conn.execute(
                "SELECT label_id FROM labels WHERE run_id = ? ORDER BY rowid", (resolved_run,)
            )]
            raise BusinessError(E_INDEX, f"label not found: {label_id}", {"available_labels": available})
        evaluation = conn.execute(
            "SELECT * FROM label_evaluation WHERE run_id = ? AND label_id = ?", (resolved_run, label_id)
        ).fetchone()
        flips = [
            dict(row)
            for row in conn.execute(
                """
                SELECT sample_id, dependency_type, text, pred_before, pred_after,
                       correct_before, correct_after, harmful_flip
                FROM flip_records
                WHERE run_id = ? AND label_id = ? AND changed = 1
                ORDER BY sample_id
                """,
                (resolved_run, label_id),
            )
        ]
        confusion = [
            dict(row)
            for row in conn.execute(
                """
                SELECT * FROM confusion_pairs
                WHERE run_id = ? AND (true_label_id = ? OR predicted_label_id = ?)
                ORDER BY count_after DESC, true_label_id, predicted_label_id
                """,
                (resolved_run, label_id, label_id),
            )
        ]
        layer_evidence = _layer_evidence(conn, resolved_run)
        verdict = dict(conn.execute("SELECT * FROM runs WHERE run_id = ?", (resolved_run,)).fetchone())
        return {
            "ok": True,
            "query": "label",
            "run_id": resolved_run,
            "label": dict(label_row),
            "evaluation": dict(evaluation) if evaluation else None,
            "flip_samples": flips,
            "confusion_pairs": confusion,
            "layer_evidence": layer_evidence,
            "verdict": {
                "decision": verdict["verdict"],
                "reason_code": verdict["reason_code"],
                "summary": verdict["summary"],
                "created_at": verdict["created_at"],
            },
        }
    finally:
        conn.close()


def _layer_evidence(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    plans = conn.execute(
        "SELECT * FROM pruning_plans WHERE run_id = ? ORDER BY layer_order", (run_id,)
    ).fetchall()
    evidence = []
    for plan_row in plans:
        calibration = [
            dict(row)
            for row in conn.execute(
                """
                SELECT retained_position, original_channel, scale, reference_mean,
                       pruned_raw_mean, calibrated_mean, deviation_before, deviation_after
                FROM calibration_channels
                WHERE run_id = ? AND layer_name = ?
                ORDER BY retained_position
                """,
                (run_id, plan_row["layer_name"]),
            )
        ]
        evidence.append(
            {
                "layer_name": plan_row["layer_name"],
                "layer_order": plan_row["layer_order"],
                "channel_count": plan_row["channel_count"],
                "group_width": plan_row["group_width"],
                "actual_pruning_ratio": plan_row["actual_ratio"],
                "retained_channels": json.loads(plan_row["retained_channels_json"]),
                "pruned_channels": json.loads(plan_row["pruned_channels_json"]),
                "calibration_coefficients": calibration,
            }
        )
    return evidence


def query_by_layer(
    db_path: str | Path, layer_number: int, run_id: str | None = None
) -> dict[str, Any]:
    if not isinstance(layer_number, int) or isinstance(layer_number, bool) or layer_number < 1:
        raise BusinessError(E_INDEX, "layer number must be a positive 1-based integer", {"layer_number": layer_number})
    conn = _db_or_raise(db_path)
    try:
        resolved_run = _resolve_run_id(conn, run_id)
        plans = conn.execute(
            "SELECT * FROM pruning_plans WHERE run_id = ? ORDER BY layer_order", (resolved_run,)
        ).fetchall()
        if layer_number > len(plans):
            raise BusinessError(
                E_INDEX,
                "layer number is outside the prunable layer range",
                {"layer_number": layer_number, "available_layer_count": len(plans)},
            )
        plan_row = plans[layer_number - 1]
        channel_stats = [
            dict(row)
            for row in conn.execute(
                """
                SELECT channel_index, mean_abs_activation, rank, contributing_sample_count
                FROM layer_channel_stats
                WHERE run_id = ? AND layer_name = ?
                ORDER BY rank
                """,
                (resolved_run, plan_row["layer_name"]),
            )
        ]
        calibration = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM calibration_channels WHERE run_id = ? AND layer_name = ? ORDER BY retained_position",
                (resolved_run, plan_row["layer_name"]),
            )
        ]
        label_evaluations = [
            dict(row)
            for row in conn.execute(
                "SELECT label_id, label_name, accuracy_before, accuracy_after, accuracy_drop, consistency, flip_count, first_trigger_sample_id FROM label_evaluation WHERE run_id = ? ORDER BY rowid",
                (resolved_run,),
            )
        ]
        verdict = dict(conn.execute("SELECT * FROM runs WHERE run_id = ?", (resolved_run,)).fetchone())
        return {
            "ok": True,
            "query": "layer",
            "run_id": resolved_run,
            "layer_number": layer_number,
            "plan": {
                key: plan_row[key]
                for key in (
                    "layer_name",
                    "layer_order",
                    "channel_count",
                    "group_width",
                    "group_count",
                    "requested_ratio",
                    "prune_group_count",
                    "actual_ratio",
                    "retained_channels_json",
                    "pruned_channels_json",
                    "group_scores_json",
                    "group_ranking_json",
                )
            },
            "channel_importance_ranking": channel_stats,
            "calibration_coefficients": calibration,
            "label_evaluations": label_evaluations,
            "verdict": {"decision": verdict["verdict"], "reason_code": verdict["reason_code"], "summary": verdict["summary"]},
        }
    finally:
        conn.close()


def query_by_sample(db_path: str | Path, sample_id: str, run_id: str | None = None) -> dict[str, Any]:
    conn = _db_or_raise(db_path)
    try:
        resolved_run = _resolve_run_id(conn, run_id)
        sample_row = conn.execute(
            "SELECT * FROM samples WHERE run_id = ? AND sample_id = ?", (resolved_run, sample_id)
        ).fetchone()
        if sample_row is None:
            raise BusinessError(E_INDEX, f"sample not found: {sample_id}")
        flip_row = conn.execute(
            "SELECT * FROM flip_records WHERE run_id = ? AND sample_id = ?", (resolved_run, sample_id)
        ).fetchone()
        return {
            "ok": True,
            "query": "sample",
            "run_id": resolved_run,
            "sample": dict(sample_row),
            "prediction_comparison": dict(flip_row) if flip_row else None,
        }
    finally:
        conn.close()
