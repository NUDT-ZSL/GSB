from __future__ import annotations

import platform
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__, PROTOCOL_VERSION
from .config import (
    COMMON_FEATURES,
    DIRECT,
    LABELS,
    RESOURCE,
    SPARSE,
    STRICT,
    SUFFICIENT,
    STATION_SPECS,
    Paths,
    StationSpec,
)
from .drift import calibration_difference_report, feature_shift_report
from .generator import generate_dataset
from .io_data import LoadedDataset, load_dataset
from .metrics import ResourceMeter, classification_metrics, format_confusion_csv_rows
from .models import ModelBundle
from .models import train_bundle, tune_threshold_oof
from .preprocess import align_columns, inject_extra_missing, missing_rate, stratified_subset_indices
from .sample_size import estimate_required_samples, run_learning_curves
from .reporting import render_diagnostics_markdown
from .storage import ModelRegistry, write_csv, write_json


PIPELINE_SEED = 20261212


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def choose_threshold_from_probabilities(probabilities: np.ndarray, y: np.ndarray) -> tuple[float, dict[str, Any]]:
    best_threshold = 0.40
    best_score = -1e9
    best_metrics: dict[str, Any] = {}
    for threshold in np.arange(0.22, 0.61, 0.025):
        predictions = np.argmax(probabilities, axis=1)
        predictions[probabilities[:, 2] >= threshold] = 2
        metrics = classification_metrics(y, predictions)
        feasible = metrics["heavy_recall"] >= STRICT["heavy_recall"] and metrics["macro_f1"] >= STRICT["macro_f1"] and metrics["min_class_recall"] >= STRICT["min_class_recall"]
        score = metrics["macro_f1"] + (0.08 if feasible else 0.0) + 0.01 * metrics["heavy_recall"]
        if score > best_score:
            best_score = score
            best_threshold = float(round(threshold, 3))
            best_metrics = metrics
    return best_threshold, best_metrics


def prediction_rows(station_id: str, regime: str, table: Any, y: np.ndarray, predictions: np.ndarray, probabilities: np.ndarray) -> list[dict[str, Any]]:
    rows = []
    for index in range(len(y)):
        rows.append(
            {
                "station_id": station_id,
                "regime": regime,
                "row_id": int(table.row_ids[index]) if table.row_ids is not None else index,
                "true_label_code": int(y[index]),
                "predicted_label_code": int(predictions[index]),
                "heavy_probability": round(float(probabilities[index, 2]), 8),
            }
        )
    return rows


def missingness_rows(dataset: LoadedDataset) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    tables: list[tuple[str, str, Any]] = [("SOURCE_ALL", "source_holdout", dataset.source_all_holdout)]
    for station_id, splits in dataset.target_labeled.items():
        for split_name, table in splits.items():
            tables.append((station_id, f"target_labeled_{split_name}", table))
    for station_id, table in dataset.target_unlabeled.items():
        tables.append((station_id, "target_unlabeled", table))
    for station_id, role, table in tables:
        if table is None:
            continue
        for column_index, column in enumerate(table.columns):
            values = table.X[:, column_index]
            rows.append(
                {
                    "station_id": station_id,
                    "role": role,
                    "feature": column,
                    "missing_rate": round(float(np.isnan(values).mean()), 6),
                    "non_missing_count": int(np.isfinite(values).sum()),
                    "n_rows": int(len(values)),
                }
            )
    return rows


def class_metric_rows(station_id: str, model_version: str, regime: str, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for label, values in metrics["per_class"].items():
        rows.append(
            {
                "station_id": station_id,
                "model_version": model_version,
                "regime": regime,
                "label": label,
                "label_cn": values["label_cn"],
                "support": values["support"],
                "precision": round(values["precision"], 6),
                "recall": round(values["recall"], 6),
                "f1": round(values["f1"], 6),
                "true_positive": values["true_positive"],
                "false_negative": values["false_negative"],
                "false_positive": values["false_positive"],
            }
        )
    return rows


def _key_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "n": metrics["n"],
        "accuracy": round(metrics["accuracy"], 6),
        "macro_f1": round(metrics["macro_f1"], 6),
        "macro_recall": round(metrics["macro_recall"], 6),
        "min_class_recall": round(metrics["min_class_recall"], 6),
        "heavy_recall": round(metrics["heavy_recall"], 6),
        "heavy_false_negative_count": metrics["heavy_false_negative_count"],
        "heavy_to_good_count": metrics["heavy_to_good_count"],
        "heavy_to_light_count": metrics["heavy_to_light_count"],
        "per_class": metrics["per_class"],
        "confusion": metrics["confusion"],
    }


def run_pipeline(paths: Paths) -> dict[str, Any]:
    meter = ResourceMeter()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    started_at = utc_now()
    paths.ensure()
    registry = ModelRegistry(paths.registry_path)

    has_local_input = (
        (paths.db_path.exists() if paths.db_path else (paths.data_dir / "air_monitoring.sqlite3").exists())
        or any(paths.data_dir.glob("*.sqlite3"))
        or any(paths.data_dir.glob("*.db"))
        or any(paths.data_dir.glob("*.csv"))
    )
    if not has_local_input:
        generate_dataset(paths.data_dir, seed=PIPELINE_SEED)
    load_started = time.perf_counter()
    dataset = load_dataset(paths.data_dir)
    load_seconds = time.perf_counter() - load_started

    class_rows: list[dict[str, Any]] = []
    confusion_rows: list[dict[str, Any]] = []
    prediction_rows_all: list[dict[str, Any]] = []
    drift_rows: list[dict[str, Any]] = []
    calibration_rows: list[dict[str, Any]] = []
    calibration_common_rows: list[dict[str, Any]] = []
    curve_rows_all: list[dict[str, Any]] = []
    condition_rows: list[dict[str, Any]] = []
    station_payloads: list[dict[str, Any]] = []

    source_train = dataset.source_all_train
    source_holdout = dataset.source_all_holdout
    if source_train is None or source_holdout is None:
        raise RuntimeError("Source train/holdout tables are required")

    source_columns = list(COMMON_FEATURES)
    X_source_train_all = align_columns(source_train.X, source_train.columns, source_columns)
    y_source_train = np.asarray(source_train.y, dtype=int)
    X_source_holdout = align_columns(source_holdout.X, source_holdout.columns, source_columns)
    y_source_holdout = np.asarray(source_holdout.y, dtype=int)

    fit_index, calibration_index = stratified_split_indices_safe(y_source_train, 0.10, np.random.default_rng(31001))
    source_bundle = train_bundle(
        X_source_train_all[fit_index],
        y_source_train[fit_index],
        source_columns,
        seed=31001,
        epochs=170,
        heavy_boost=1.18,
        heavy_threshold=0.42,
        metadata_extra={
            "role": "existing_source_baseline",
            "run_id": run_id,
            "training_n": int(len(fit_index)),
            "calibration_n": int(len(calibration_index)),
            "source_total_n": int(len(y_source_train)),
        },
    )
    source_calibration_probability = source_bundle.predict_proba(X_source_train_all[calibration_index])
    source_threshold, _ = choose_threshold_from_probabilities(
        source_calibration_probability, y_source_train[calibration_index]
    )
    source_bundle.metadata["heavy_threshold"] = source_threshold
    source_metrics = source_bundle.evaluate(X_source_holdout, y_source_holdout)
    source_version = "source-baseline-v1"
    source_model_dir = paths.model_dir / source_version
    source_bundle.save(source_model_dir)
    source_record = {
        "model_version": source_version,
        "model_family": source_bundle.metadata["model_family"],
        "model_path": str(source_model_dir),
        "created_at_utc": utc_now(),
        "run_id": run_id,
        "feature_columns": source_columns,
        "heavy_threshold": source_threshold,
        "evaluation": "source_holdout",
        "metrics": _key_metrics(source_metrics),
        "resource": meter.report(),
    }
    write_json(paths.output_dir / "source_holdout_record.json", source_record)
    registry.record_model(
        model_version=source_version,
        station_id="SOURCE_NETWORK",
        model_kind="existing_source_baseline",
        model_path=str(source_model_dir),
        feature_columns=source_columns,
        metrics=_key_metrics(source_metrics),
        created_at_utc=utc_now(),
        status="existing_baseline",
        parent_version=None,
    )
    registry.record_evaluation(
        model_version=source_version,
        station_id="SOURCE_NETWORK",
        regime="source_holdout",
        split_name="holdout",
        metrics=source_metrics,
        created_at_utc=utc_now(),
    )
    class_rows.extend(class_metric_rows("SOURCE_NETWORK", source_version, "source_holdout", source_metrics))
    confusion_rows.extend(format_confusion_csv_rows("SOURCE_NETWORK", "source_holdout", source_metrics))
    source_pred = source_bundle.predict(X_source_holdout, source_threshold)
    source_proba = source_bundle.predict_proba(X_source_holdout)
    prediction_rows_all.extend(
        prediction_rows("SOURCE_NETWORK", "source_holdout", source_holdout, y_source_holdout, source_pred, source_proba)
    )

    for spec in STATION_SPECS:
        station_payload = process_station(
            spec=spec,
            dataset=dataset,
            paths=paths,
            registry=registry,
            source_bundle=source_bundle,
            source_metrics=source_metrics,
            run_id=run_id,
            class_rows=class_rows,
            confusion_rows=confusion_rows,
            prediction_rows_all=prediction_rows_all,
            drift_rows=drift_rows,
            calibration_rows=calibration_rows,
            calibration_common_rows=calibration_common_rows,
            curve_rows_all=curve_rows_all,
            condition_rows=condition_rows,
        )
        station_payloads.append(station_payload)

    missing_rows = missingness_rows(dataset)
    write_csv(paths.output_dir / "missingness_audit.csv", missing_rows)
    write_csv(paths.output_dir / "class_metrics.csv", class_rows)
    write_csv(paths.output_dir / "confusion_matrices.csv", confusion_rows)
    write_csv(paths.output_dir / "station_cross_tabs.csv", confusion_rows)
    write_csv(paths.output_dir / "predictions_all.csv", prediction_rows_all)
    write_csv(paths.output_dir / "drift_feature_metrics.csv", drift_rows)
    write_csv(paths.output_dir / "calibration_field_differences.csv", calibration_rows)
    write_csv(paths.output_dir / "common_calibration_differences.csv", calibration_common_rows)
    write_csv(paths.output_dir / "sample_size_curves.csv", curve_rows_all)
    write_csv(paths.output_dir / "condition_evaluations.csv", condition_rows)

    model_versions = registry.all_versions()
    write_json(paths.output_dir / "model_versions.json", model_versions)
    registry.close()

    finished_at = utc_now()
    resource = meter.report()
    summary = {
        "protocol_version": PROTOCOL_VERSION,
        "package_version": __version__,
        "run_id": run_id,
        "started_at_utc": started_at,
        "finished_at_utc": finished_at,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "machine": platform.machine(),
        },
        "paths": {
            "data_dir": str(paths.data_dir),
            "output_dir": str(paths.output_dir),
            "model_dir": str(paths.model_dir),
            "registry": str(paths.registry_path),
        },
        "data_loading": {"load_seconds": round(load_seconds, 3), "manifest": dataset.manifest},
        "resource": resource,
        "source": source_record,
        "stations": station_payloads,
        "output_files": {
            "summary": str(paths.output_dir / "summary.json"),
            "decisions": str(paths.output_dir / "decisions.json"),
            "acceptance": str(paths.output_dir / "acceptance.json"),
            "diagnostics": str(paths.output_dir / "diagnostics.md"),
            "class_metrics": str(paths.output_dir / "class_metrics.csv"),
            "confusion": str(paths.output_dir / "confusion_matrices.csv"),
            "missingness": str(paths.output_dir / "missingness_audit.csv"),
            "drift": str(paths.output_dir / "drift_feature_metrics.csv"),
            "calibration": str(paths.output_dir / "calibration_field_differences.csv"),
            "sample_curves": str(paths.output_dir / "sample_size_curves.csv"),
            "conditions": str(paths.output_dir / "condition_evaluations.csv"),
            "model_versions": str(paths.output_dir / "model_versions.json"),
            "registry": str(paths.registry_path),
        },
    }
    write_json(paths.output_dir / "summary.json", summary)
    decisions = [
        {
            "station_id": item["station_id"],
            "station_type": item["station_type"],
            "decision": item["decision"],
            "decision_cn": item["decision_cn"],
            "selected_model_version": item["selected_model_version"],
            "evidence": item["decision_evidence"],
            "metrics": item["selected_metrics"],
            "minimum_samples": item["sample_estimate_strict"],
            "drift": item["shift_report"],
            "calibration": item["calibration_report"],
            "conditions": item["conditions"],
        }
        for item in station_payloads
    ]
    write_json(paths.output_dir / "decisions.json", {"protocol_version": PROTOCOL_VERSION, "run_id": run_id, "decisions": decisions})
    diagnostics_markdown = render_diagnostics_markdown(summary)
    (paths.output_dir / "diagnostics.md").write_text(diagnostics_markdown, encoding="utf-8")
    return summary


def stratified_split_indices_safe(y: np.ndarray, test_fraction: float, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    from .models import stratified_split_indices

    return stratified_split_indices(y, test_fraction, rng)


def process_station(
    *,
    spec: StationSpec,
    dataset: LoadedDataset,
    paths: Paths,
    registry: ModelRegistry,
    source_bundle: ModelBundle,
    source_metrics: dict[str, Any],
    run_id: str,
    class_rows: list[dict[str, Any]],
    confusion_rows: list[dict[str, Any]],
    prediction_rows_all: list[dict[str, Any]],
    drift_rows: list[dict[str, Any]],
    calibration_rows: list[dict[str, Any]],
    calibration_common_rows: list[dict[str, Any]],
    curve_rows_all: list[dict[str, Any]],
    condition_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    station_id = spec.station_id
    labeled = dataset.target_labeled[station_id]
    train_table = labeled["train"]
    holdout_table = labeled["holdout"]
    unlabeled_table = dataset.target_unlabeled[station_id]
    feature_columns = dataset.station_feature_columns(station_id)

    X_train = align_columns(train_table.X, train_table.columns, feature_columns)
    y_train = np.asarray(train_table.y, dtype=int)
    X_holdout = align_columns(holdout_table.X, holdout_table.columns, feature_columns)
    y_holdout = np.asarray(holdout_table.y, dtype=int)
    X_common_holdout = align_columns(holdout_table.X, holdout_table.columns, COMMON_FEATURES)

    baseline_metrics = source_bundle.evaluate(X_common_holdout, y_holdout)
    baseline_version = "source-baseline-v1"
    baseline_pred = source_bundle.predict(X_common_holdout)
    baseline_proba = source_bundle.predict_proba(X_common_holdout)
    prediction_rows_all.extend(
        prediction_rows(station_id, "existing_source_baseline_holdout", holdout_table, y_holdout, baseline_pred, baseline_proba)
    )
    class_rows.extend(class_metric_rows(station_id, baseline_version, "existing_source_baseline_holdout", baseline_metrics))
    confusion_rows.extend(format_confusion_csv_rows(station_id, "existing_source_baseline_holdout", baseline_metrics))
    registry.record_evaluation(
        model_version=baseline_version,
        station_id=station_id,
        regime="target_holdout_existing_model",
        split_name="holdout",
        metrics=baseline_metrics,
        created_at_utc=utc_now(),
    )

    threshold, _oof = tune_threshold_oof(
        X_train,
        y_train,
        feature_columns,
        seed=spec.seed + 300,
        n_splits=5,
        epochs=120,
        heavy_boost=1.45,
    )
    station_version = f"{station_id.lower()}-station-v1"
    station_model_dir = paths.model_dir / station_version
    candidate = train_bundle(
        X_train,
        y_train,
        feature_columns,
        seed=spec.seed + 301,
        epochs=260,
        heavy_boost=1.45,
        heavy_threshold=threshold,
        metadata_extra={
            "role": "station_retrain",
            "station_id": station_id,
            "run_id": run_id,
            "training_n": int(len(y_train)),
            "oof_tuned_threshold": threshold,
        },
    )
    candidate_metrics = candidate.evaluate(X_holdout, y_holdout)
    candidate.save(station_model_dir)
    registry.record_model(
        model_version=station_version,
        station_id=station_id,
        model_kind="station_retrain_logistic",
        model_path=str(station_model_dir),
        parent_version=baseline_version,
        feature_columns=feature_columns,
        metrics=_key_metrics(candidate_metrics),
        created_at_utc=utc_now(),
        status="retrain_candidate",
    )
    registry.record_evaluation(
        model_version=station_version,
        station_id=station_id,
        regime="standard_target_holdout_retrained",
        split_name="holdout",
        metrics=candidate_metrics,
        created_at_utc=utc_now(),
    )
    class_rows.extend(class_metric_rows(station_id, station_version, "standard_target_holdout_retrained", candidate_metrics))
    confusion_rows.extend(format_confusion_csv_rows(station_id, "standard_target_holdout_retrained", candidate_metrics))
    candidate_pred = candidate.predict(X_holdout)
    candidate_proba = candidate.predict_proba(X_holdout)
    prediction_rows_all.extend(
        prediction_rows(station_id, "standard_target_holdout_retrained", holdout_table, y_holdout, candidate_pred, candidate_proba)
    )

    repeat_metrics: list[dict[str, Any]] = []
    for repeat_index, repeat_seed in enumerate((spec.seed + 401, spec.seed + 402)):
        repeat_bundle = train_bundle(
            X_train,
            y_train,
            feature_columns,
            seed=repeat_seed,
            epochs=200,
            heavy_boost=1.45,
            heavy_threshold=threshold,
            metadata_extra={"role": "station_repeat_check", "repeat_index": repeat_index},
        )
        repeat_metric = repeat_bundle.evaluate(X_holdout, y_holdout)
        repeat_metrics.append(
            {
                "seed": repeat_seed,
                "heavy_recall": round(repeat_metric["heavy_recall"], 6),
                "macro_f1": round(repeat_metric["macro_f1"], 6),
                "min_class_recall": round(repeat_metric["min_class_recall"], 6),
            }
        )

    shift_report = feature_shift_report(
        dataset.source_all_holdout.X,
        unlabeled_table.X,
        dataset.columns,
        COMMON_FEATURES,
    )
    for row in shift_report["rows"]:
        drift_rows.append({"station_id": station_id, **row})
    calibration_report = calibration_difference_report(
        dataset.columns,
        dataset.source_all_holdout.X,
        unlabeled_table.X,
        spec.extra_columns,
    )
    for row in calibration_report["extra_column_rows"]:
        calibration_rows.append({"station_id": station_id, **row})
    for row in calibration_report["common_calibration_rows"]:
        calibration_common_rows.append({"station_id": station_id, **row})

    curves = run_learning_curves(
        station_id=station_id,
        train_table=train_table,
        holdout_table=holdout_table,
        feature_columns=feature_columns,
        seed=spec.seed + 5000,
        repeats=3,
        epochs=120,
    )
    curve_rows_all.extend(curves)
    estimate_strict = estimate_required_samples(curves, regime="strict", seed=spec.seed + 6000)
    estimate_sparse = estimate_required_samples(curves, regime="sparse", seed=spec.seed + 6001)

    sparse_result = run_sparse_condition(
        spec=spec,
        train_table=train_table,
        holdout_table=holdout_table,
        feature_columns=feature_columns,
        registry=registry,
        paths=paths,
        condition_rows=condition_rows,
    )
    confusion_rows.extend(
        format_confusion_csv_rows(
            station_id,
            "sparse_100_200_missing_20",
            {"labels": list(LABELS), "confusion": sparse_result["payload"]["confusion"]},
        )
    )

    direct_pass = baseline_metrics["macro_f1"] >= DIRECT["macro_f1"] and baseline_metrics["heavy_recall"] >= DIRECT["heavy_recall"]
    strict_candidate_pass = (
        candidate_metrics["heavy_recall"] >= STRICT["heavy_recall"]
        and candidate_metrics["macro_f1"] >= STRICT["macro_f1"]
        and candidate_metrics["min_class_recall"] >= STRICT["min_class_recall"]
    )
    gap_source_baseline = abs(baseline_metrics["macro_f1"] - source_metrics["macro_f1"])
    gap_source_candidate = abs(candidate_metrics["macro_f1"] - source_metrics["macro_f1"])

    decision, decision_cn, selected_version, selected_metrics, evidence = adjudicate_station(
        spec=spec,
        direct_pass=direct_pass,
        baseline_metrics=baseline_metrics,
        candidate_metrics=candidate_metrics,
        strict_candidate_pass=strict_candidate_pass,
        shift_report=shift_report,
        estimate_strict=estimate_strict,
        sparse_result=sparse_result,
        gap_source_candidate=gap_source_candidate,
    )
    registry.record_model(
        model_version=station_version,
        station_id=station_id,
        model_kind="station_retrain_logistic",
        model_path=str(station_model_dir),
        parent_version=baseline_version,
        feature_columns=feature_columns,
        metrics=_key_metrics(candidate_metrics),
        created_at_utc=utc_now(),
        status="selected_station_model" if decision == "retrain_required" else "unavailable_evidence_candidate",
    )

    sufficient = build_sufficient_record(spec, selected_metrics, source_metrics, station_id)
    condition_rows.append(sufficient["csv_row"])

    diagnosis = build_diagnosis_text(
        spec=spec,
        decision_cn=decision_cn,
        baseline=baseline_metrics,
        candidate=candidate_metrics,
        shift=shift_report,
        calibration=calibration_report,
        estimate=estimate_strict,
        sparse=sparse_result,
    )

    return {
        "station_id": station_id,
        "station_type": spec.station_type,
        "profile": spec.shift_profile,
        "annotation": {
            "n_labeled_total": spec.n_labeled_total,
            "n_train": spec.n_train,
            "n_holdout": spec.n_holdout,
            "n_unlabeled": spec.n_unlabeled,
        },
        "feature_columns": feature_columns,
        "decision": decision,
        "decision_cn": decision_cn,
        "decision_evidence": evidence,
        "selected_model_version": selected_version,
        "selected_metrics": selected_metrics,
        "baseline_model_version": baseline_version,
        "baseline_metrics": _key_metrics(baseline_metrics),
        "station_model_version": station_version,
        "candidate_metrics": _key_metrics(candidate_metrics),
        "repeat_checks": repeat_metrics,
        "threshold_oof": threshold,
        "source_target_macro_gap_baseline": round(gap_source_baseline, 6),
        "source_target_macro_gap_candidate": round(gap_source_candidate, 6),
        "shift_report": shift_report,
        "calibration_report": calibration_report,
        "sample_estimate_strict": {key: value for key, value in estimate_strict.items() if key != "curve_aggregates"},
        "sample_estimate_sparse": {key: value for key, value in estimate_sparse.items() if key != "curve_aggregates"},
        "sample_curve_aggregates": estimate_strict["curve_aggregates"],
        "conditions": {"sparse": sparse_result["payload"], "sufficient": sufficient["payload"]},
        "diagnosis_text": diagnosis,
    }


def run_sparse_condition(
    *,
    spec: StationSpec,
    train_table: Any,
    holdout_table: Any,
    feature_columns: list[str],
    registry: ModelRegistry,
    paths: Paths,
    condition_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    station_id = spec.station_id
    X_train = align_columns(train_table.X, train_table.columns, feature_columns)
    y_train = np.asarray(train_table.y, dtype=int)
    X_holdout = align_columns(holdout_table.X, holdout_table.columns, feature_columns)
    y_holdout = np.asarray(holdout_table.y, dtype=int)
    sparse_n = min(200, len(y_train))
    subset_rng = np.random.default_rng(spec.seed + 7001)
    indices = stratified_subset_indices(y_train, sparse_n, subset_rng)
    common_positions = [index for index, name in enumerate(feature_columns) if name in COMMON_FEATURES]
    missing_rng_train = np.random.default_rng(spec.seed + 7002)
    missing_rng_hold = np.random.default_rng(spec.seed + 7003)
    X_train_sparse, train_missing_after = inject_extra_missing(X_train[indices], common_positions, SPARSE["missing_rate"], missing_rng_train)
    X_holdout_sparse, holdout_missing_after = inject_extra_missing(X_holdout, common_positions, SPARSE["missing_rate"], missing_rng_hold)
    sparse_threshold, _ = tune_threshold_oof(
        X_train_sparse,
        y_train[indices],
        feature_columns,
        seed=spec.seed + 7050,
        n_splits=4,
        epochs=100,
        heavy_boost=1.55,
    )
    version = f"{station_id.lower()}-sparse100-200-v1"
    model_dir = paths.model_dir / version
    bundle = train_bundle(
        X_train_sparse,
        y_train[indices],
        feature_columns,
        seed=spec.seed + 7100,
        epochs=220,
        heavy_boost=1.55,
        heavy_threshold=sparse_threshold,
        metadata_extra={"role": "sparse_condition_retrain", "station_id": station_id, "condition": "100-200_labels_20pct_missing"},
    )
    metrics = bundle.evaluate(X_holdout_sparse, y_holdout)
    bundle.save(model_dir)
    registry.record_model(
        model_version=version,
        station_id=station_id,
        model_kind="sparse_condition_station_retrain",
        model_path=str(model_dir),
        parent_version=f"{station_id.lower()}-station-v1",
        feature_columns=feature_columns,
        metrics=_key_metrics(metrics),
        created_at_utc=utc_now(),
        status="sparse_condition_evidence",
    )
    registry.record_evaluation(
        model_version=version,
        station_id=station_id,
        regime="sparse_100_200_missing_20",
        split_name="holdout_corrupted",
        metrics=metrics,
        created_at_utc=utc_now(),
    )
    passed = metrics["heavy_recall"] >= SPARSE["heavy_recall"] and metrics["macro_f1"] >= SPARSE["macro_f1"]
    payload = {
        "regime": "sparse_100_200_missing_20pct",
        "annotation_train_n": int(len(indices)),
        "annotation_range_applied": "100-200",
        "target_missing_rate": SPARSE["missing_rate"],
        "train_common_missing_rate_after": round(train_missing_after, 6),
        "holdout_common_missing_rate_after": round(holdout_missing_after, 6),
        "heavy_recall": round(metrics["heavy_recall"], 6),
        "macro_f1": round(metrics["macro_f1"], 6),
        "min_class_recall": round(metrics["min_class_recall"], 6),
        "limits": dict(SPARSE),
        "pass": bool(passed),
        "existing_model_direct_use": False,
        "model_version": version,
        "tuned_heavy_threshold": sparse_threshold,
        "confusion": metrics["confusion"],
    }
    condition_rows.append(
        {
            "station_id": station_id,
            "regime": payload["regime"],
            "annotation_train_n": payload["annotation_train_n"],
            "missing_rate": payload["holdout_common_missing_rate_after"],
            "heavy_recall": payload["heavy_recall"],
            "macro_f1": payload["macro_f1"],
            "min_class_recall": payload["min_class_recall"],
            "pass": payload["pass"],
            "direct_existing_model": False,
            "model_version": version,
        }
    )
    return {"payload": payload, "metrics": metrics}


def build_sufficient_record(spec: StationSpec, candidate_metrics: dict[str, Any], source_metrics: dict[str, Any], station_id: str) -> dict[str, Any]:
    eligible = SUFFICIENT["n_min"] <= spec.n_labeled_total <= SUFFICIENT["n_max"]
    gap = abs(candidate_metrics["macro_f1"] - source_metrics["macro_f1"])
    passed = (
        eligible
        and candidate_metrics["heavy_recall"] >= SUFFICIENT["heavy_recall"]
        and candidate_metrics["macro_f1"] >= SUFFICIENT["macro_f1"]
        and gap <= SUFFICIENT["source_target_macro_gap"]
    )
    payload = {
        "regime": "sufficient_600_800_general_thresholds",
        "eligible": bool(eligible),
        "n_labeled_total": spec.n_labeled_total,
        "heavy_recall": round(candidate_metrics["heavy_recall"], 6),
        "macro_f1": round(candidate_metrics["macro_f1"], 6),
        "source_macro_f1": round(source_metrics["macro_f1"], 6),
        "source_target_macro_gap": round(gap, 6),
        "gap_limit": SUFFICIENT["source_target_macro_gap"],
        "pass": bool(passed if eligible else True),
        "note": "仅 600-800 条标注站点适用收紧后的两站宏 F1 差；其他站点不适用该档。",
    }
    csv_row = {
        "station_id": station_id,
        "regime": payload["regime"],
        "annotation_train_n": spec.n_labeled_total,
        "missing_rate": "",
        "heavy_recall": payload["heavy_recall"],
        "macro_f1": payload["macro_f1"],
        "min_class_recall": round(candidate_metrics["min_class_recall"], 6),
        "pass": payload["pass"],
        "direct_existing_model": False,
        "model_version": f"{station_id.lower()}-station-v1",
    }
    return {"payload": payload, "csv_row": csv_row}


def adjudicate_station(
    *,
    spec: StationSpec,
    direct_pass: bool,
    baseline_metrics: dict[str, Any],
    candidate_metrics: dict[str, Any],
    strict_candidate_pass: bool,
    shift_report: dict[str, Any],
    estimate_strict: dict[str, Any],
    sparse_result: dict[str, Any],
    gap_source_candidate: float,
) -> tuple[str, str, str, dict[str, Any], list[str]]:
    evidence: list[str] = []
    if direct_pass:
        evidence.append(
            f"既有源模型在 {spec.station_id} 留出集 macro-F1={baseline_metrics['macro_f1']:.4f}（≥{DIRECT['macro_f1']}），"
            f"重度召回={baseline_metrics['heavy_recall']:.4f}（≥{DIRECT['heavy_recall']}）。"
        )
        evidence.append(f"特征偏移指数={shift_report['shift_index']:.4f}，硬上限={shift_report['declared_hard_cap']}。")
        return "direct_reuse", "可直接沿用", "source-baseline-v1", _key_metrics(baseline_metrics), evidence

    evidence.append(
        f"既有模型未达到直接沿用门槛：macro-F1={baseline_metrics['macro_f1']:.4f}、重度召回={baseline_metrics['heavy_recall']:.4f}，"
        f"重度漏判 {baseline_metrics['heavy_false_negative_count']} 条。"
    )
    if strict_candidate_pass:
        evidence.append(
            f"按站重训模型达到一般界限：重度召回={candidate_metrics['heavy_recall']:.4f}≥{STRICT['heavy_recall']}，"
            f"macro-F1={candidate_metrics['macro_f1']:.4f}≥{STRICT['macro_f1']}，"
            f"任一等级最低召回={candidate_metrics['min_class_recall']:.4f}≥{STRICT['min_class_recall']}。"
        )
        evidence.append(
            f"最小标注估计={estimate_strict['minimum_training_samples_estimate']} 条，"
            f"95% CI=[{estimate_strict['ci_lower']},{estimate_strict['ci_upper']}]，"
            f"曲线实际达标档={estimate_strict['empirical_pass_budget']}，档位偏差={estimate_strict['bin_deviation']}。"
        )
        return "retrain_required", "需按站重训", f"{spec.station_id.lower()}-station-v1", _key_metrics(candidate_metrics), evidence

    evidence.append(
        f"按站重训后仍未同时满足一般界限：重度召回={candidate_metrics['heavy_recall']:.4f}、"
        f"macro-F1={candidate_metrics['macro_f1']:.4f}、最低等级召回={candidate_metrics['min_class_recall']:.4f}。"
    )
    evidence.append(
        f"标注档位为 {spec.n_labeled_total} 条（100-300 区间内带区间估计）；"
        f"学习曲线给出的最少训练标注估计={estimate_strict['minimum_training_samples_estimate']}，"
        f"95% CI=[{estimate_strict['ci_lower']},{estimate_strict['ci_upper']}]；当前训练池 {spec.n_train} 条、留出 {spec.n_holdout} 条。"
    )
    if int(estimate_strict["minimum_training_samples_estimate"]) > spec.n_train:
        evidence.append("估计所需训练标注高于当前训练池，属于标注量不足档位。")
    else:
        evidence.append("当前样本量位于 100-200 稀疏档位，少量重度留出样本使严格召回边界不稳定，需结合偏移上限裁决。")
    if shift_report["exceeds_hard_cap"]:
        evidence.append(
            f"特征偏移指数 {shift_report['shift_index']:.4f} 超过声明硬上限 {shift_report['declared_hard_cap']:.2f}；"
            f"PSI 最大列={shift_report['psi_max']:.4f}。"
        )
    evidence.append(
        f"稀疏 100-200 条/20% 缺失条件下重训记录：重度召回={sparse_result['payload']['heavy_recall']:.4f}、"
        f"macro-F1={sparse_result['payload']['macro_f1']:.4f}，按放宽界限 {'通过' if sparse_result['payload']['pass'] else '未通过'}。"
    )
    return "unavailable", "暂不可用", f"{spec.station_id.lower()}-station-v1", _key_metrics(candidate_metrics), evidence


def build_diagnosis_text(
    *,
    spec: StationSpec,
    decision_cn: str,
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    shift: dict[str, Any],
    calibration: dict[str, Any],
    estimate: dict[str, Any],
    sparse: dict[str, Any],
) -> str:
    lines = [
        f"## {spec.station_id}（{spec.station_type} / {decision_cn}）",
        "",
        f"- 既有模型：macro-F1={baseline['macro_f1']:.4f}，重度召回={baseline['heavy_recall']:.4f}；"
        f"重污染漏判 {baseline['heavy_false_negative_count']} 条（重度等级），其中判为优良 {baseline['heavy_to_good_count']}、判为轻度 {baseline['heavy_to_light_count']}。",
        f"- 按站重训：macro-F1={candidate['macro_f1']:.4f}，重度召回={candidate['heavy_recall']:.4f}，"
        f"最低等级召回={candidate['min_class_recall']:.4f}；重污染漏判降至 {candidate['heavy_false_negative_count']} 条。",
        f"- 特征偏移：mean PSI={shift['psi_mean']:.4f}，median PSI={shift['psi_median']:.4f}，max PSI={shift['psi_max']:.4f}，"
        f"shift_index={shift['shift_index']:.4f}（声明硬上限 {shift['declared_hard_cap']:.2f}）；"
        f"共有列平均缺失率源/目标={shift['overall_source_missing_rate']:.4f}/{shift['overall_target_missing_rate']:.4f}。",
        f"- 校准字段：特有列 {calibration['station_specific_column_count']} 个，校准偏移评分={calibration['calibration_shift_score']:.4f}；"
        f"这些列在其他站覆盖率为 0，不能按普通共有缺失列处理。",
        f"- 标注量估计：最少训练标注 {estimate['minimum_training_samples_estimate']} 条，95% CI "
        f"[{estimate['ci_lower']}, {estimate['ci_upper']}]；曲线实际达标档={estimate['empirical_pass_budget']}，档位偏差={estimate['bin_deviation']}。",
        f"- 稀疏条件：{sparse['payload']['annotation_train_n']} 条训练标注、缺失率 {sparse['payload']['holdout_common_missing_rate_after']:.2%} 下，"
        f"重度召回={sparse['payload']['heavy_recall']:.4f}、macro-F1={sparse['payload']['macro_f1']:.4f}，"
        f"放宽界限判定={'通过' if sparse['payload']['pass'] else '未通过'}；该条件未直接沿用既有模型。",
        "- 诊断结论：" + diagnostic_conclusion(baseline, candidate, shift, calibration, decision_cn),
        "",
    ]
    return "\n".join(lines)


def diagnostic_conclusion(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    shift: dict[str, Any],
    calibration: dict[str, Any],
    decision_cn: str,
) -> str:
    miss_driven = baseline["heavy_false_negative_count"] >= max(3, int(round(0.25 * baseline["per_class"]["heavy"]["support"])))
    shift_driven = shift["shift_index"] >= 0.12 or calibration["calibration_shift_score"] >= 0.8
    recovery = candidate["heavy_recall"] - baseline["heavy_recall"] >= 0.15
    if decision_cn == "可直接沿用":
        return "漏判和偏移均在声明包络内，既有模型可直接沿用；持续监控 PSI 与重度漏判即可。"
    if decision_cn == "需按站重训" and recovery and shift_driven:
        return "既有模型的主要问题是站点校准/特征偏移导致重度过程被低估；加入目标站标注与特有校准字段后漏判显著回收，属于可通过按站重训解决的偏移，而非数据标签本身错误。"
    if decision_cn == "暂不可用":
        return "当前重训的宏观 F1 已接近门槛，但重度召回仍低于 0.78，且特征/校准偏移超过声明硬上限；小样本重度留出使边界不稳定，应先校准站点字段并补充重度标注后再重新裁决。"
    if miss_driven:
        return "指标短板主要来自重度样本漏判；偏移度量显示次要的分布变化，需结合重训阈值与校准字段复核。"
    return "指标差异主要来自特征与校准记录偏移；应优先统一校准口径并按站重训。"
