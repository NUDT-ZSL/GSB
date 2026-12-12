import json
from pathlib import Path

import numpy as np
import pytest

from air_migration.metrics import classification_metrics
from air_migration.models import LogisticClassifier
from air_migration.preprocess import Preprocessor, align_columns, inject_extra_missing
from air_migration.sample_size import annotation_bin_index


def test_classification_metrics_and_heavy_miss():
    y_true = np.asarray([0, 1, 2, 2])
    y_pred = np.asarray([0, 0, 1, 2])
    metrics = classification_metrics(y_true, y_pred)
    assert metrics["heavy_recall"] == 0.5
    assert metrics["heavy_false_negative_count"] == 1
    assert metrics["heavy_to_light_count"] == 1
    assert metrics["confusion"][2] == [0, 1, 1]
    assert metrics["macro_f1"] > 0


def test_preprocessor_imputes_and_adds_missing_indicators():
    x = np.asarray([[1.0, np.nan], [3.0, 4.0], [np.nan, 2.0]])
    preprocessor = Preprocessor(feature_names=["a", "b"]).fit(x)
    transformed = preprocessor.transform(x)
    assert transformed.shape == (3, 4)
    assert np.isfinite(transformed).all()
    assert transformed[0, 2] == 0.0
    assert transformed[0, 3] == 1.0
    assert transformed[2, 2] == 1.0


def test_align_columns_keeps_target_schema():
    x = np.arange(12, dtype=float).reshape(3, 4)
    aligned = align_columns(x, ["a", "b", "c", "d"], ["d", "a", "missing"])
    assert aligned[:, 0].tolist() == x[:, 3].tolist()
    assert aligned[:, 1].tolist() == x[:, 0].tolist()
    assert np.isnan(aligned[:, 2]).all()


def test_inject_extra_missing_reaches_target_rate():
    rng = np.random.default_rng(7)
    x = np.full((100, 5), 1.0)
    result, rate = inject_extra_missing(x, [0, 1, 2], 0.20, rng)
    assert 0.18 <= rate <= 0.22
    assert np.isnan(result[:, 3:]).sum() == 0


def test_annotation_bin_mapping_adjacent_tiers():
    assert annotation_bin_index(100) == 0
    assert annotation_bin_index(199) == 0
    assert annotation_bin_index(200) == 0
    assert annotation_bin_index(201) == 1
    assert annotation_bin_index(300) == 1
    assert annotation_bin_index(800) == 6


def test_logistic_classifier_learns_separable_three_classes():
    rng = np.random.default_rng(11)
    centers = np.asarray([[-3.0, 0.0], [0.0, 0.0], [3.0, 3.0]])
    x_parts = []
    y_parts = []
    for code, center in enumerate(centers):
        x_parts.append(rng.normal(center, 0.35, size=(120, 2)))
        y_parts.append(np.full(120, code))
    x = np.concatenate(x_parts)
    y = np.concatenate(y_parts)
    preprocessor = Preprocessor(feature_names=["x1", "x2"]).fit(x)
    model = LogisticClassifier(n_features=4, epochs=120, learning_rate=0.25, seed=3).fit(preprocessor.transform(x), y)
    predictions = model.predict(preprocessor.transform(x))
    metrics = classification_metrics(y, predictions)
    assert metrics["macro_f1"] > 0.95
    assert metrics["heavy_recall"] > 0.95


def test_final_release_acceptance_if_present():
    path = Path("artifacts/final_release/acceptance.json")
    if not path.exists():
        pytest.skip("final_release artifacts not generated")
    acceptance = json.loads(path.read_text(encoding="utf-8"))
    assert acceptance["passed"] is True
    assert acceptance["passed_check_count"] == acceptance["check_count"]
