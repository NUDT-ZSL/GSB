from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    dataset_kind TEXT NOT NULL,
    dataset_name TEXT NOT NULL,
    seed INTEGER NOT NULL,
    n_samples INTEGER NOT NULL,
    n_features INTEGER NOT NULL,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    cv_splits INTEGER NOT NULL,
    knn_k INTEGER NOT NULL,
    pca_components INTEGER NOT NULL,
    selected_config_id TEXT,
    selected_family TEXT,
    selected_params_json TEXT,
    selection_score REAL,
    selection_reason TEXT,
    artifact_dir TEXT,
    status TEXT NOT NULL DEFAULT 'completed'
);

CREATE TABLE IF NOT EXISTS samples (
    batch_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    action TEXT NOT NULL,
    grade TEXT NOT NULL,
    source_config_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, sample_id)
);

CREATE TABLE IF NOT EXISTS cv_splits (
    batch_id TEXT NOT NULL,
    fold INTEGER NOT NULL,
    train_indices_json TEXT NOT NULL,
    val_indices_json TEXT NOT NULL,
    train_ids_json TEXT NOT NULL,
    val_ids_json TEXT NOT NULL,
    train_size INTEGER NOT NULL,
    val_size INTEGER NOT NULL,
    stratify_key TEXT NOT NULL,
    PRIMARY KEY (batch_id, fold)
);

CREATE TABLE IF NOT EXISTS kernel_accuracy (
    batch_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    config_label TEXT NOT NULL,
    params_json TEXT NOT NULL,
    fold INTEGER NOT NULL,
    n_val INTEGER NOT NULL,
    correct_action INTEGER NOT NULL,
    correct_grade INTEGER NOT NULL,
    action_acc REAL NOT NULL,
    grade_acc REAL NOT NULL,
    PRIMARY KEY (batch_id, config_id, fold)
);

CREATE TABLE IF NOT EXISTS kernel_selection (
    batch_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    params_json TEXT NOT NULL,
    mean_action_acc REAL NOT NULL,
    mean_grade_acc REAL NOT NULL,
    pooled_action_acc REAL NOT NULL,
    pooled_grade_acc REAL NOT NULL,
    mean_combined REAL NOT NULL,
    std_combined REAL NOT NULL,
    std_action_acc REAL NOT NULL,
    std_grade_acc REAL NOT NULL,
    is_family_champion INTEGER NOT NULL,
    selected INTEGER NOT NULL,
    tie_threshold REAL NOT NULL,
    selection_reason TEXT NOT NULL,
    PRIMARY KEY (batch_id, config_id)
);

CREATE TABLE IF NOT EXISTS predictions (
    batch_id TEXT NOT NULL,
    fold INTEGER NOT NULL,
    config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    true_action TEXT NOT NULL,
    true_grade TEXT NOT NULL,
    pred_action TEXT NOT NULL,
    pred_grade TEXT NOT NULL,
    action_correct INTEGER NOT NULL,
    grade_correct INTEGER NOT NULL,
    neighbor_ids_json TEXT NOT NULL,
    neighbor_sims_json TEXT NOT NULL,
    neighbor_actions_json TEXT NOT NULL,
    neighbor_grades_json TEXT NOT NULL,
    grade_votes_json TEXT NOT NULL,
    action_votes_json TEXT NOT NULL,
    grade_weighted_json TEXT NOT NULL DEFAULT '{}',
    action_weighted_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (batch_id, config_id, sample_id)
);

CREATE TABLE IF NOT EXISTS neighbor_evidence (
    batch_id TEXT NOT NULL,
    fold INTEGER NOT NULL,
    config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    query_sample_id TEXT NOT NULL,
    query_action TEXT NOT NULL,
    query_grade TEXT NOT NULL,
    neighbor_rank INTEGER NOT NULL,
    neighbor_sample_id TEXT NOT NULL,
    neighbor_similarity REAL NOT NULL,
    neighbor_action TEXT NOT NULL,
    neighbor_grade TEXT NOT NULL,
    PRIMARY KEY (batch_id, config_id, query_sample_id, neighbor_rank)
);

CREATE TABLE IF NOT EXISTS misclassifications (
    mis_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    fold INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    row_index INTEGER NOT NULL,
    true_action TEXT NOT NULL,
    true_grade TEXT NOT NULL,
    pred_action TEXT NOT NULL,
    pred_grade TEXT NOT NULL,
    error_scope TEXT NOT NULL,
    neighbor_ids_json TEXT NOT NULL,
    neighbor_sims_json TEXT NOT NULL,
    neighbor_grades_json TEXT NOT NULL,
    neighbor_grade_dist_json TEXT NOT NULL,
    neighbor_action_dist_json TEXT NOT NULL,
    euclidean_grade_dist_json TEXT,
    kernel_consensus_json TEXT NOT NULL,
    diagnosis_category TEXT NOT NULL,
    diagnosis_detail TEXT NOT NULL,
    grouped_key TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS selected_config (
    batch_id TEXT PRIMARY KEY,
    selected_config_id TEXT NOT NULL,
    family TEXT NOT NULL,
    kernel_params_json TEXT NOT NULL,
    knn_k INTEGER NOT NULL,
    pca_n_components INTEGER NOT NULL,
    transform_stats_json TEXT NOT NULL,
    reference_npz_path TEXT NOT NULL,
    samples_npz_path TEXT NOT NULL,
    replay_spec_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replay_checks (
    replay_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    true_action TEXT NOT NULL,
    true_grade TEXT NOT NULL,
    pred_action TEXT NOT NULL,
    pred_grade TEXT NOT NULL,
    action_correct INTEGER NOT NULL,
    grade_correct INTEGER NOT NULL,
    neighbor_ids_json TEXT NOT NULL,
    neighbor_sims_json TEXT NOT NULL,
    seed INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_acc_batch ON kernel_accuracy(batch_id);
CREATE INDEX IF NOT EXISTS idx_ev_batch_query ON neighbor_evidence(batch_id, query_sample_id);
CREATE INDEX IF NOT EXISTS idx_mis_batch ON misclassifications(batch_id, config_id);
CREATE INDEX IF NOT EXISTS idx_pred_batch ON predictions(batch_id, config_id);
"""


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class AnalysisDB:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "AnalysisDB":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, params)
        self.conn.commit()
        return cur

    def executemany(self, sql: str, rows: Iterable[tuple[Any, ...]]) -> None:
        self.conn.executemany(sql, list(rows))
        self.conn.commit()

    def create_batch(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO batches (
                batch_id, created_at, dataset_kind, dataset_name, seed, n_samples,
                n_features, config_hash, config_json, cv_splits, knn_k,
                pca_components, artifact_dir, status
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'running')
            """,
            (
                row["batch_id"], row["created_at"], row["dataset_kind"], row["dataset_name"],
                row["seed"], row["n_samples"], row["n_features"], row["config_hash"],
                row["config_json"], row["cv_splits"], row["knn_k"], row["pca_components"],
                row["artifact_dir"],
            ),
        )
        self.conn.commit()

    def complete_batch(self, batch_id: str, selection: dict[str, Any]) -> None:
        self.conn.execute(
            """
            UPDATE batches SET selected_config_id=?, selected_family=?, selected_params_json=?,
                selection_score=?, selection_reason=?, status='completed'
            WHERE batch_id=?
            """,
            (
                selection["config_id"], selection["family"], dumps(selection["params"]),
                selection["score"], selection["reason"], batch_id,
            ),
        )
        self.conn.commit()

    def insert_samples(self, batch_id: str, sample_ids: list[str], actions: list[str],
                       grades: list[str], source_config_json: str) -> None:
        rows = [
            (batch_id, sid, idx, actions[idx], grades[idx], source_config_json)
            for idx, sid in enumerate(sample_ids)
        ]
        self.executemany(
            "INSERT INTO samples (batch_id, sample_id, row_index, action, grade, source_config_json) VALUES (?,?,?,?,?,?)",
            rows,
        )

    def insert_splits(self, batch_id: str, splits: list[dict[str, Any]], stratify_key: str) -> None:
        rows = [
            (
                batch_id, s["fold"], dumps(s["train_indices"]), dumps(s["val_indices"]),
                dumps(s["train_ids"]), dumps(s["val_ids"]), len(s["train_indices"]),
                len(s["val_indices"]), stratify_key,
            )
            for s in splits
        ]
        self.executemany(
            """INSERT INTO cv_splits
               (batch_id, fold, train_indices_json, val_indices_json, train_ids_json, val_ids_json,
                train_size, val_size, stratify_key)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )

    def insert_accuracy(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT INTO kernel_accuracy
               (batch_id, config_id, family, config_label, params_json, fold, n_val,
                correct_action, correct_grade, action_acc, grade_acc)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["config_id"], r["family"], r["label"], dumps(r["params"]),
                    r["fold"], r["n_val"], r["correct_action"], r["correct_grade"],
                    r["action_acc"], r["grade_acc"],
                )
                for r in rows
            ],
        )

    def insert_selection_rows(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT INTO kernel_selection
               (batch_id, config_id, family, params_json, mean_action_acc, mean_grade_acc,
                pooled_action_acc, pooled_grade_acc, mean_combined, std_combined,
                std_action_acc, std_grade_acc, is_family_champion, selected, tie_threshold,
                selection_reason)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["config_id"], r["family"], dumps(r["params"]),
                    r["mean_action_acc"], r["mean_grade_acc"], r["pooled_action_acc"],
                    r["pooled_grade_acc"], r["mean_combined"], r["std_combined"],
                    r["std_action_acc"], r["std_grade_acc"], int(r["is_family_champion"]),
                    int(r["selected"]), r["tie_threshold"], r["selection_reason"],
                )
                for r in rows
            ],
        )

    def insert_predictions(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT INTO predictions
               (batch_id, fold, config_id, family, sample_id, row_index, true_action, true_grade,
                pred_action, pred_grade, action_correct, grade_correct, neighbor_ids_json,
                neighbor_sims_json, neighbor_actions_json, neighbor_grades_json,
                grade_votes_json, action_votes_json, grade_weighted_json, action_weighted_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["fold"], r["config_id"], r["family"], r["sample_id"],
                    r["row_index"], r["true_action"], r["true_grade"], r["pred_action"],
                    r["pred_grade"], int(r["action_correct"]), int(r["grade_correct"]),
                    dumps(r["neighbor_ids"]), dumps([float(v) for v in r["neighbor_sims"]]),
                    dumps(r["neighbor_actions"]), dumps(r["neighbor_grades"]),
                    dumps(r["grade_votes"]), dumps(r["action_votes"]),
                    dumps(r.get("grade_weighted", {})), dumps(r.get("action_weighted", {})),
                )
                for r in rows
            ],
        )

    def insert_evidence(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT OR IGNORE INTO neighbor_evidence
               (batch_id, fold, config_id, family, query_sample_id, query_action, query_grade,
                neighbor_rank, neighbor_sample_id, neighbor_similarity, neighbor_action, neighbor_grade)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["fold"], r["config_id"], r["family"], r["query_sample_id"],
                    r["query_action"], r["query_grade"], r["rank"], r["neighbor_sample_id"],
                    float(r["similarity"]), r["neighbor_action"], r["neighbor_grade"],
                )
                for r in rows
            ],
        )

    def insert_misclassifications(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT INTO misclassifications
               (batch_id, config_id, family, fold, sample_id, row_index, true_action, true_grade,
                pred_action, pred_grade, error_scope, neighbor_ids_json, neighbor_sims_json,
                neighbor_grades_json, neighbor_grade_dist_json, neighbor_action_dist_json,
                euclidean_grade_dist_json, kernel_consensus_json, diagnosis_category,
                diagnosis_detail, grouped_key, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["config_id"], r["family"], r["fold"], r["sample_id"],
                    r["row_index"], r["true_action"], r["true_grade"], r["pred_action"],
                    r["pred_grade"], r["error_scope"], dumps(r["neighbor_ids"]),
                    dumps([float(v) for v in r["neighbor_sims"]]), dumps(r["neighbor_grades"]),
                    dumps(r["neighbor_grade_dist"]), dumps(r["neighbor_action_dist"]),
                    dumps(r.get("euclidean_grade_dist")), dumps(r["kernel_consensus"]),
                    r["diagnosis_category"], r["diagnosis_detail"], r["grouped_key"], r["created_at"],
                )
                for r in rows
            ],
        )

    def insert_selected_config(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            """INSERT INTO selected_config
               (batch_id, selected_config_id, family, kernel_params_json, knn_k, pca_n_components,
                transform_stats_json, reference_npz_path, samples_npz_path, replay_spec_json,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row["batch_id"], row["config_id"], row["family"], dumps(row["kernel_params"]),
                row["knn_k"], row["pca_n_components"], row["transform_stats_json"],
                row["reference_npz_path"], row["samples_npz_path"], dumps(row["replay_spec"]),
                row["created_at"],
            ),
        )
        self.conn.commit()

    def insert_replay_checks(self, rows: list[dict[str, Any]]) -> None:
        self.executemany(
            """INSERT INTO replay_checks
               (batch_id, sample_id, true_action, true_grade, pred_action, pred_grade,
                action_correct, grade_correct, neighbor_ids_json, neighbor_sims_json, seed,
                created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    r["batch_id"], r["sample_id"], r["true_action"], r["true_grade"],
                    r["pred_action"], r["pred_grade"], int(r["action_correct"]),
                    int(r["grade_correct"]), dumps(r["neighbor_ids"]),
                    dumps([float(v) for v in r["neighbor_sims"]]), r["seed"], r["created_at"],
                )
                for r in rows
            ],
        )

    def list_batches(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM batches ORDER BY created_at, batch_id"
        ).fetchall()

    def get_batch(self, batch_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()

    def get_accuracy(self, batch_id: str, config_id: str | None = None) -> list[sqlite3.Row]:
        if config_id:
            return self.conn.execute(
                "SELECT * FROM kernel_accuracy WHERE batch_id=? AND config_id=? ORDER BY config_id, fold",
                (batch_id, config_id),
            ).fetchall()
        return self.conn.execute(
            "SELECT * FROM kernel_accuracy WHERE batch_id=? ORDER BY config_id, fold", (batch_id,)
        ).fetchall()

    def get_selection(self, batch_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM kernel_selection WHERE batch_id=? ORDER BY selected DESC, mean_combined DESC",
            (batch_id,),
        ).fetchall()

    def get_predictions(self, batch_id: str, config_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM predictions WHERE batch_id=? AND config_id=? ORDER BY fold, row_index",
            (batch_id, config_id),
        ).fetchall()

    def get_evidence(self, batch_id: str, sample_id: str, config_id: str | None = None) -> list[sqlite3.Row]:
        if config_id:
            return self.conn.execute(
                """SELECT * FROM neighbor_evidence
                   WHERE batch_id=? AND query_sample_id=? AND config_id=?
                   ORDER BY config_id, neighbor_rank""",
                (batch_id, sample_id, config_id),
            ).fetchall()
        return self.conn.execute(
            """SELECT * FROM neighbor_evidence WHERE batch_id=? AND query_sample_id=?
               ORDER BY config_id, neighbor_rank""",
            (batch_id, sample_id),
        ).fetchall()

    def get_all_evidence(self, batch_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM neighbor_evidence WHERE batch_id=? ORDER BY config_id, fold, query_sample_id, neighbor_rank",
            (batch_id,),
        ).fetchall()

    def get_misclassifications(self, batch_id: str, config_id: str | None = None) -> list[sqlite3.Row]:
        if config_id:
            return self.conn.execute(
                "SELECT * FROM misclassifications WHERE batch_id=? AND config_id=? ORDER BY grouped_key, sample_id",
                (batch_id, config_id),
            ).fetchall()
        return self.conn.execute(
            "SELECT * FROM misclassifications WHERE batch_id=? ORDER BY config_id, grouped_key, sample_id",
            (batch_id,),
        ).fetchall()

    def get_selected_config(self, batch_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM selected_config WHERE batch_id=?", (batch_id,)
        ).fetchone()

    def get_splits(self, batch_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM cv_splits WHERE batch_id=? ORDER BY fold", (batch_id,)
        ).fetchall()

    def get_samples(self, batch_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM samples WHERE batch_id=? ORDER BY row_index", (batch_id,)
        ).fetchall()

    def latest_batch_id(self, dataset_kind: str | None = None) -> str | None:
        if dataset_kind:
            row = self.conn.execute(
                "SELECT batch_id FROM batches WHERE dataset_kind=? ORDER BY created_at DESC, batch_id DESC LIMIT 1",
                (dataset_kind,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT batch_id FROM batches ORDER BY created_at DESC, batch_id DESC LIMIT 1"
            ).fetchone()
        return row["batch_id"] if row else None
