from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Sequence

from .constants import DEFAULT_SEED
from .generator import generate_all, load_measurements
from .pipeline import run_pipeline
from .util import (
    canonical_json,
    first_difference,
    read_csv,
    read_json,
    sha256_file,
    sha256_json,
    write_json,
)


def _compare_csv(
    left_path: Path,
    right_path: Path,
    *,
    name: str,
    key_fields: Sequence[str],
) -> dict[str, Any]:
    left_rows = read_csv(left_path)
    right_rows = read_csv(right_path)
    difference = first_difference(left_rows, right_rows, key_fields=key_fields, label=name)
    return {
        "name": name,
        "identical": difference is None,
        "first_difference": difference,
    }


def _evaluation_metric_rows(path: Path) -> list[dict[str, Any]]:
    evaluation = read_json(path)
    metrics = evaluation["metrics"]
    row = {
        "sample_id": f"EVAL-{evaluation['mode'].upper()}",
        "mode": evaluation["mode"],
        "dataset_mode": evaluation["dataset_mode"],
        "accuracy": metrics["accuracy"],
        "precision": metrics["precision"],
        "recall": metrics["recall"],
        "f1": metrics["f1"],
        "test_sample_count": metrics["test_sample_count"],
        "positive_label_count": metrics["positive_label_count"],
        "positive_prediction_count": metrics["positive_prediction_count"],
        "confusion_matrix_json": canonical_json(metrics["confusion_matrix"]),
        "model_json": canonical_json(evaluation["model"]),
        "misclassified_workpieces_json": canonical_json(evaluation["misclassified_workpieces"]),
        "evaluation_hash": evaluation["evaluation_hash"],
    }
    return [row]


def _compare_metric_files(left_path: Path, right_path: Path, name: str) -> dict[str, Any]:
    difference = first_difference(
        _evaluation_metric_rows(left_path),
        _evaluation_metric_rows(right_path),
        key_fields=("mode",),
        label=name,
    )
    return {"name": name, "identical": difference is None, "first_difference": difference}


def _scope_rows(path: Path) -> list[dict[str, Any]]:
    payload = read_json(path)
    rows = []
    for sample in payload["affected_samples"]:
        rows.append(
            {
                "sample_id": sample["sample_id"],
                "workpiece_id": sample["workpiece_id"],
                "process_stage": sample["process_stage"],
                "base_version": sample["base_version"],
                "candidate_version": sample["candidate_version"],
                "affected_features_json": canonical_json(sample["affected_features"]),
                "recomputed_features_json": canonical_json(sample["recomputed_features"]),
                "reason": sample["reason"],
            }
        )
    for sample in payload["reused_samples"]:
        rows.append(
            {
                "sample_id": sample["sample_id"],
                "workpiece_id": sample["workpiece_id"],
                "process_stage": sample["process_stage"],
                "base_version": sample["base_version"],
                "candidate_version": sample["candidate_version"],
                "affected_features_json": "[]",
                "recomputed_features_json": "[]",
                "reason": sample["reason"],
            }
        )
    return sorted(rows, key=lambda row: row["sample_id"])


def _compare_scope(left_path: Path, right_path: Path) -> dict[str, Any]:
    left = read_json(left_path)
    right = read_json(right_path)
    summary_fields = (
        "analysis_at",
        "calibration_version_set_hash",
        "affected_sample_count",
        "recomputed_feature_count",
        "reused_sample_count",
        "reused_feature_count",
        "immutable_base_binding_count",
        "base_rows_mutated",
        "reason_counts",
    )
    summary_diff = None
    for field in summary_fields:
        if left.get(field) != right.get(field):
            summary_diff = {
                "artifact": "affected_scope_summary",
                "sample_id": "AFFECTED-SCOPE",
                "field": field,
                "left": left.get(field),
                "right": right.get(field),
            }
            break
    sample_diff = first_difference(
        _scope_rows(left_path),
        _scope_rows(right_path),
        key_fields=("sample_id",),
        label="affected_scope_samples",
    )
    difference = summary_diff or sample_diff
    return {
        "name": "affected_scope",
        "identical": difference is None,
        "first_difference": difference,
    }


def _compare_json_file(left_path: Path, right_path: Path, name: str) -> dict[str, Any]:
    left = read_json(left_path)
    right = read_json(right_path)
    if isinstance(left, list) and isinstance(right, list):
        difference = first_difference(left, right, key_fields=("sample_id",), label=name)
    else:
        left_text = canonical_json(left)
        right_text = canonical_json(right)
        difference = None
        if left_text != right_text:
            difference = {
                "artifact": name,
                "sample_id": name,
                "field": "__json__",
                "left": left_text[:500],
                "right": right_text[:500],
            }
    return {"name": name, "identical": difference is None, "first_difference": difference}


def _compare_anomalies(left_path: Path, right_path: Path) -> dict[str, Any]:
    left_rows = read_json(left_path)["anomalies"]
    right_rows = read_json(right_path)["anomalies"]
    difference = first_difference(
        left_rows,
        right_rows,
        key_fields=("anomaly_id",),
        label="anomalies",
    )
    return {"name": "anomalies", "identical": difference is None, "first_difference": difference}


def _compare_alignment(left_path: Path, right_path: Path) -> dict[str, Any]:
    left = read_json(left_path)
    right = read_json(right_path)
    scalar_fields = (
        "accuracy_old",
        "accuracy_new",
        "accuracy_delta",
        "affected_test_sample_count",
        "unchanged_correct_count",
        "unchanged_wrong_count",
        "affected_flip_contribution_to_accuracy_delta",
        "metric_change_attribution",
    )
    difference = None
    for field in scalar_fields:
        if left.get(field) != right.get(field):
            difference = {
                "artifact": "evaluation_alignment",
                "sample_id": "ALIGNMENT",
                "field": field,
                "left": left.get(field),
                "right": right.get(field),
            }
            break
    if difference is None:
        list_fields = (
            "affected_test_samples",
            "improved_samples",
            "degraded_samples",
            "affected_improved_samples",
            "affected_degraded_samples",
        )
        for field in list_fields:
            left_ids = set(left.get(field, []))
            right_ids = set(right.get(field, []))
            if left_ids != right_ids:
                symmetric = sorted(left_ids ^ right_ids)
                affected_sample = symmetric[0] if symmetric else "ALIGNMENT"
                difference = {
                    "artifact": "evaluation_alignment",
                    "sample_id": affected_sample,
                    "field": field,
                    "left": sorted(left_ids),
                    "right": sorted(right_ids),
                }
                break
    if difference is None and canonical_json(left.get("data_quality_context")) != canonical_json(right.get("data_quality_context")):
        difference = {
            "artifact": "evaluation_alignment",
            "sample_id": "ALIGNMENT",
            "field": "data_quality_context",
            "left": left.get("data_quality_context"),
            "right": right.get("data_quality_context"),
        }
    return {"name": "evaluation_alignment", "identical": difference is None, "first_difference": difference}


def _compare_measurement_records(left_path: Path, right_path: Path) -> dict[str, Any]:
    left_rows = load_measurements(left_path)
    right_rows = load_measurements(right_path)
    for row in left_rows:
        row["sample_id"] = row["measurement_id"]
    for row in right_rows:
        row["sample_id"] = row["measurement_id"]
    difference = first_difference(
        left_rows,
        right_rows,
        key_fields=("measurement_id",),
        label="generated_measurements",
    )
    return {
        "name": "generated_measurements",
        "identical": difference is None,
        "first_difference": difference,
    }


def compare_artifacts(left_dir: str | Path, right_dir: str | Path, data_left: str | Path | None = None, data_right: str | Path | None = None) -> dict[str, Any]:
    left_dir = Path(left_dir)
    right_dir = Path(right_dir)
    checks: list[dict[str, Any]] = []
    if data_left and data_right:
        checks.append(_compare_measurement_records(Path(data_left) / "measurements.json", Path(data_right) / "measurements.json"))

    checks.extend(
        [
            _compare_csv(
                left_dir / "normalized_samples.csv",
                right_dir / "normalized_samples.csv",
                name="normalized_samples",
                key_fields=("sample_id",),
            ),
            _compare_csv(
                left_dir / "dedup_decisions.csv",
                right_dir / "dedup_decisions.csv",
                name="dedup_decisions",
                key_fields=("decision_id",),
            ),
            _compare_csv(
                left_dir / "feature_bindings.csv",
                right_dir / "feature_bindings.csv",
                name="feature_bindings_base",
                key_fields=("binding_id",),
            ),
            _compare_csv(
                left_dir / "feature_bindings_new.csv",
                right_dir / "feature_bindings_new.csv",
                name="feature_bindings_new",
                key_fields=("binding_id",),
            ),
            _compare_csv(
                left_dir / "recompute_diffs.csv",
                right_dir / "recompute_diffs.csv",
                name="recompute_diffs",
                key_fields=("sample_id", "feature_name"),
            ),
            _compare_csv(
                left_dir / "evaluation_scores.csv",
                right_dir / "evaluation_scores.csv",
                name="evaluation_scores",
                key_fields=("mode", "sample_id"),
            ),
            _compare_metric_files(
                left_dir / "evaluation_old.json",
                right_dir / "evaluation_old.json",
                "evaluation_old_metrics",
            ),
            _compare_metric_files(
                left_dir / "evaluation_new.json",
                right_dir / "evaluation_new.json",
                "evaluation_new_metrics",
            ),
            _compare_scope(left_dir / "affected_scope.json", right_dir / "affected_scope.json"),
            _compare_alignment(
                left_dir / "evaluation_alignment.json",
                right_dir / "evaluation_alignment.json",
            ),
            _compare_anomalies(
                left_dir / "anomalies.json",
                right_dir / "anomalies.json",
            ),
            _compare_csv(
                left_dir / "workpiece_version_matrix.csv",
                right_dir / "workpiece_version_matrix.csv",
                name="workpiece_version_matrix",
                key_fields=("workpiece_id",),
            ),
        ]
    )
    first = next((check["first_difference"] for check in checks if not check["identical"]), None)
    payload = {
        "schema_version": "1.0",
        "identical": all(check["identical"] for check in checks),
        "check_count": len(checks),
        "first_difference": first,
        "checks": checks,
    }
    payload["comparison_hash"] = sha256_json(
        {
            "identical": payload["identical"],
            "check_ids": [(check["name"], check["identical"]) for check in checks],
        }
    )
    return payload


def reproduce_twice(
    *,
    seed: int = DEFAULT_SEED,
    output_path: str | Path,
    run_label: str = "REPRO",
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="interferometry-repro-") as temp_root:
        root = Path(temp_root)
        data_a = root / "data_a"
        data_b = root / "data_b"
        out_a = root / "out_a"
        out_b = root / "out_b"
        generate_all(data_a, seed=seed)
        generate_all(data_b, seed=seed)
        data_files = (
            "measurements.json",
            "calibration_versions.json",
            "calibration_versions_updated.json",
            "legacy_pool.json",
            "generator_manifest.json",
        )
        data_hashes_a = {name: sha256_file(data_a / name) for name in data_files}
        data_hashes_b = {name: sha256_file(data_b / name) for name in data_files}
        run_pipeline(
            data_dir=data_a,
            out_dir=out_a,
            seed=seed,
            write_database=False,
            run_id=f"{run_label}-A",
        )
        run_pipeline(
            data_dir=data_b,
            out_dir=out_b,
            seed=seed,
            write_database=False,
            run_id=f"{run_label}-B",
        )
        comparison = compare_artifacts(out_a, out_b, data_left=data_a, data_right=data_b)
    comparison["seed"] = seed
    comparison["generated_twice"] = True
    comparison["generated_data_sha256"] = {
        name: {"a": data_hashes_a[name], "b": data_hashes_b[name], "identical": data_hashes_a[name] == data_hashes_b[name]}
        for name in data_files
    }
    if not all(item["identical"] for item in comparison["generated_data_sha256"].values()) and comparison["identical"]:
        first_file = next(
            name
            for name, item in comparison["generated_data_sha256"].items()
            if not item["identical"]
        )
        comparison["identical"] = False
        comparison["first_difference"] = {
            "artifact": "generated_data_file",
            "sample_id": first_file,
            "field": "sha256",
            "left": data_hashes_a[first_file],
            "right": data_hashes_b[first_file],
        }
    write_json(output_path, comparison)
    return comparison

