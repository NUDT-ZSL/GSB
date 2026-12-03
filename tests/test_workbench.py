"""Acceptance-oriented tests for deterministic generation and incremental review."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from observatory.config import load_settings
from observatory.data import generate_observations, load_observations, write_demo_reviews
from observatory.encoding import CROSS_NUMERIC_FEATURES, Encoder
from observatory.run import main
from observatory.screening import screen_features
from observatory.state import load_state
from observatory.workbench import (
    resolve_workspace,
    review_workbench,
    train_workbench,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _test_settings():
    return load_settings(
        overrides={
            "seed": 731,
            "n_observations": 180,
            "stability_repeats": 8,
            "mi_top_k": 24,
            "rf_estimators": 80,
            "gb_estimators": 60,
            "incremental_rf_trees": 20,
            "incremental_gb_stages": 10,
            "queue_size": 24,
        }
    )


def test_generator_encoding_and_mapping_round_trip(tmp_path: Path) -> None:
    settings = _test_settings()
    first = tmp_path / "first.csv"
    second = tmp_path / "second.csv"
    frame, summary = generate_observations(settings, first)
    generate_observations(settings, second)
    assert _sha256(first) == _sha256(second)
    assert summary["conflict_rows"] > 0
    assert len(summary["class_counts"]) >= 5
    assert summary["class_counts"]["dragonfly"] <= 3

    cleaned, validation = load_observations(first)
    assert validation["bad_record_count"] == 0
    assert set(cleaned["station"]) == {"north_ridge", "south_marsh", "east_forest", "west_lake"}
    assert cleaned["annotation_agreement_ratio"].between(0.0, 1.0).all()
    assert cleaned["disagreement_degree"].between(0.0, 1.0).all()

    encoder = Encoder.fit(cleaned, settings)
    matrix = encoder.transform(cleaned)
    assert len(matrix) == len(cleaned)
    assert matrix.index.equals(cleaned.index)
    assert not matrix.columns.duplicated().any()
    assert "disagree__disagreement_degree" in matrix.columns
    assert "disagree__annotation_agreement_ratio" in matrix.columns
    assert any(
        column.startswith("cross__num__")
        for column in encoder.feature_names
    )
    mapping = encoder.mapping_frame()
    assert len(mapping) == len(encoder.feature_names)
    assert mapping["encoded_feature"].is_unique
    cross_mapping = mapping[mapping["kind"] == "cross_numeric_category"]
    assert set(cross_mapping["numeric_field"]) == set(CROSS_NUMERIC_FEATURES)
    assert set(mapping["source_fields"].dropna()).issuperset(
        set(CROSS_NUMERIC_FEATURES) | {"label_source", "station", "device_type"}
    )

    screening = screen_features(
        matrix,
        cleaned["current_label"],
        encoder.feature_kinds,
        encoder.mapping,
        settings,
    )
    assert screening.selected_features
    assert any(feature.startswith("cross") for feature in screening.selected_features)
    assert any(
        entry["reason"] == "low_variance"
        for entry in screening.eliminated
    )
    assert any(
        entry["reason"] in {"unstable_cross", "trimmed_by_top_k_budget"}
        for entry in screening.eliminated
    )
    for entry in screening.eliminated:
        if entry["kind"].startswith("cross"):
            assert entry["stability"] is not None


def test_train_review_and_restart_keep_same_queue(tmp_path: Path) -> None:
    settings = _test_settings()
    paths = resolve_workspace(tmp_path)
    data_path = paths.data / "observations.csv"
    frame, _ = generate_observations(settings, data_path)
    training = train_workbench(data_path, settings, paths)
    assert training["status"] == "completed"
    assert training["queue_rows"] == 24
    queue_before = pd.read_csv(paths.state / "queue.csv")
    assert queue_before["disagreement_flag"].sum() == len(queue_before)
    assert queue_before["review_reason"].str.len().gt(0).all()

    bundle = load_state(paths.state)
    assert bundle["queue"]["observation_id"].tolist() == queue_before["observation_id"].tolist()
    assert bundle["settings"].seed == settings.seed
    assert (paths.state / "encoding_mapping.csv").exists()
    assert bundle["encoder"].quantile_edges

    review_path = paths.data / "demo_reviews.csv"
    write_demo_reviews(frame, review_path, limit=6)
    review = review_workbench(review_path, data_path, settings, paths)
    assert review["applied_review_rows"] == 6
    assert review["affected_observation_count"] == 6
    assert review["training_mode"] in {
        "warm_start_added_trees",
        "fresh_selected_feature_refit",
    }
    report = json.loads((paths.reports / "incremental_report.json").read_text(encoding="utf-8"))
    assert report["comparison"]["features"]["jaccard"] >= 0.8
    assert report["comparison"]["queue"]["rank_correlation"] > 0.75
    assert report["comparison"]["queue"]["conflict_first_incremental"] is True
    assert report["comparison"]["queue"]["conflict_first_full_retrain"] is True
    assert report["comparison"]["queue"]["top_k_overlap_count"] >= 20
    incremental_queue = pd.read_csv(paths.reports / "queue_incremental.csv")
    assert incremental_queue["disagreement_flag"].sum() == len(incremental_queue)
    assert incremental_queue["observation_id"].nunique() == len(incremental_queue)

    restart_bundle = load_state(paths.state)
    persisted_queue = pd.read_csv(paths.state / "queue.csv")
    assert persisted_queue["observation_id"].tolist() == restart_bundle["queue"]["observation_id"].tolist()
    assert (
        persisted_queue["priority_score"].round(8).tolist()
        == incremental_queue["priority_score"].round(8).tolist()
    )


def test_structured_business_codes(tmp_path: Path) -> None:
    paths = resolve_workspace(tmp_path)
    bad_config = tmp_path / "bad_config.json"
    bad_config.write_text('{"unknown_setting": 1}\n', encoding="utf-8")
    exit_code = main(
        [
            "--root",
            str(tmp_path),
            "generate",
            "--config",
            str(bad_config),
        ]
    )
    assert exit_code == 1
    error_report = json.loads(
        (paths.reports / "error_report.json").read_text(encoding="utf-8")
    )
    assert error_report["error"]["code"] == "CFG_003"

    bad_data = tmp_path / "bad_observations.csv"
    pd.DataFrame(
        {
            "observation_id": ["OBS-1"],
            "uploaded_at": ["2026-01-01"],
            "label": ["bird"],
            "annotation_1": ["bird"],
        }
    ).to_csv(bad_data, index=False)
    exit_code = main(
        [
            "--root",
            str(tmp_path),
            "train",
            "--data",
            str(bad_data),
        ]
    )
    assert exit_code == 1
    error_report = json.loads(
        (paths.reports / "error_report.json").read_text(encoding="utf-8")
    )
    assert error_report["error"]["code"] == "DATA_002"

