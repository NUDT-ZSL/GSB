from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from .config import Catalog, load_applications, load_catalog
from .hierarchy import HierarchyCorrector, merge_hierarchy, validate_hierarchy, load_hierarchy
from .metrics import evaluate_sets, per_label_metrics
from .model import LabelModel, threshold_labels
from .normalization import TermMatcher, normalize_application
from .review import build_review_items
from .storage import SQLiteStore
from .thresholds import (
    BASE_THRESHOLD,
    compare_thresholds,
    select_thresholds,
    stratified_split_by_label_frequency,
)


def _canonicalize_labels(applications: Sequence[dict], catalog: Catalog) -> None:
    for application in applications:
        application["labels"] = sorted(
            {
                catalog.canonicalize_label(label)
                for label in application.get("labels", [])
                if str(label).strip()
            }
        )


def _version_hash(value: Any, prefix: str) -> str:
    digest = hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    return f"{prefix}-{digest}"


def _correct_sets(
    corrector: HierarchyCorrector | None,
    labels: list[str],
    probabilities: dict[str, float],
) -> tuple[list[str], list[dict], list[dict]]:
    if corrector is None:
        return sorted(labels), [], []
    result = corrector.correct(labels, probabilities)
    return result.labels, result.corrections, result.violations


def _threshold_comparison(
    labels: Sequence[str],
    validation_truth: Sequence[set[str]],
    before_sets: Sequence[set[str]],
    after_sets: Sequence[set[str]],
    threshold_info: dict,
    training_frequencies: Counter,
) -> dict:
    before = evaluate_sets(validation_truth, before_sets, labels)
    after = evaluate_sets(validation_truth, after_sets, labels)
    before_items = {item["label"]: item for item in before["per_label"]}
    after_items = {item["label"]: item for item in after["per_label"]}
    decisions = {item["label"]: item for item in threshold_info["decisions"]}
    return {
        "version": threshold_info["version"],
        "evaluation_basis": "hierarchy-corrected predictions",
        "before_thresholds": {label: BASE_THRESHOLD for label in labels},
        "after_thresholds": {
            label: threshold_info["thresholds"].get(label, BASE_THRESHOLD)
            for label in labels
        },
        "selection_rule": threshold_info["selection_rule"],
        "candidate_policy": threshold_info["candidate_policy"],
        "zero_division_convention": "0.0 when the corresponding denominator is zero",
        "before": before["overall"],
        "after": after["overall"],
        "per_label": [
            {
                "label": label,
                "training_support": training_frequencies.get(label, 0),
                "frequency_bucket": decisions.get(label, {}).get("frequency_bucket", "unseen_in_split_training"),
                "candidate_thresholds": decisions.get(label, {}).get(
                    "candidate_thresholds", [BASE_THRESHOLD]
                ),
                "selected_threshold": threshold_info["thresholds"].get(label, BASE_THRESHOLD),
                "before": before_items[label],
                "after": after_items[label],
                "delta_f1": after_items[label]["f1"] - before_items[label]["f1"],
            }
            for label in labels
        ],
        "threshold_decisions": threshold_info["decisions"],
    }


def _prediction_record(
    application: dict,
    probabilities: dict[str, float],
    thresholded: list[str],
    corrected: list[str],
    corrections: list[dict],
    violations: list[dict],
    review_items: list[dict],
    feature_dimension: int,
    training_samples: int,
    unknown_feature_count: int,
    threshold_version: str,
    hierarchy_version: str,
    model_version: str,
    source_type: str,
) -> dict:
    return {
        "application_id": application["id"],
        "source_type": source_type,
        "text": application["text"],
        "normalized_text": application["normalized_text"],
        "normalized_tokens": application["normalized_tokens"],
        "probabilities": {
            label: float(probabilities[label])
            for label in sorted(probabilities)
        },
        "thresholded_labels": sorted(thresholded),
        "labels": sorted(corrected),
        "corrections": corrections,
        "violations": violations,
        "review_items": review_items,
        "feature_dimension": feature_dimension,
        "training_samples": training_samples,
        "unknown_feature_count": unknown_feature_count,
        "threshold_version": threshold_version,
        "hierarchy_version": hierarchy_version,
        "model_version": model_version,
        "label_diff": {
            "added": sorted(set(corrected) - set(thresholded)),
            "removed": sorted(set(thresholded) - set(corrected)),
        },
    }


def run_pipeline(
    historical_path: str | Path,
    pending_path: str | Path,
    catalog_path: str | Path,
    hierarchy_path: str | Path,
    database_path: str | Path,
    report_path: str | Path | None = None,
    validation_predictions_path: str | Path | None = None,
    validation_ratio: float = 0.25,
    seed: int = 42,
    confidence_threshold: float = 0.60,
    review_candidate_floor: float = 0.10,
    max_features: int | None = 50000,
) -> dict:
    catalog = load_catalog(catalog_path)
    hierarchy = load_hierarchy(hierarchy_path)
    validation = validate_hierarchy(catalog, hierarchy)
    corrector = HierarchyCorrector(catalog, hierarchy) if validation.ok else None

    matcher = TermMatcher(catalog)
    historical_raw = load_applications(historical_path)
    pending_raw = load_applications(pending_path)
    _canonicalize_labels(historical_raw, catalog)
    _canonicalize_labels(pending_raw, catalog)
    historical = [normalize_application(application, matcher) for application in historical_raw]
    pending = [normalize_application(application, matcher) for application in pending_raw]

    if not historical:
        raise ValueError("historical applications are empty")

    train_apps, validation_apps, split_info = stratified_split_by_label_frequency(
        historical, validation_ratio=validation_ratio, seed=seed
    )
    if not validation_apps:
        validation_apps = []
    train_token_documents = [application["normalized_tokens"] for application in train_apps]
    train_label_sets = [set(application["labels"]) for application in train_apps]
    split_model = LabelModel.fit(
        train_token_documents,
        train_label_sets,
        max_features=max_features,
        random_state=seed,
    )

    validation_probabilities, validation_unknown_counts = (
        split_model.predict_batch([application["normalized_tokens"] for application in validation_apps])
        if validation_apps
        else ([], [])
    )
    validation_truth = [set(application["labels"]) for application in validation_apps]
    if validation_apps:
        selected_thresholds, threshold_info = select_thresholds(
            split_model.labels,
            validation_probabilities,
            validation_truth,
            seed=seed,
            frequency_sets=train_label_sets,
        )
    else:
        selected_thresholds = {label: BASE_THRESHOLD for label in split_model.labels}
        threshold_info = {
            "version": _version_hash(
                {"base": BASE_THRESHOLD, "thresholds": selected_thresholds, "seed": seed},
                "thr",
            ),
            "base_threshold": BASE_THRESHOLD,
            "selection_rule": "validation set unavailable; base threshold used",
            "candidate_policy": {},
            "decisions": [],
            "thresholds": selected_thresholds,
        }
    threshold_info["thresholds"] = selected_thresholds

    before_sets: list[set[str]] = []
    after_sets: list[set[str]] = []
    validation_items: list[dict] = []
    for application, probabilities in zip(validation_apps, validation_probabilities):
        before_labels = threshold_labels(probabilities, {}, default=BASE_THRESHOLD)
        after_labels = threshold_labels(probabilities, selected_thresholds, default=BASE_THRESHOLD)
        before_corrected, before_corrections, before_violations = _correct_sets(
            corrector, before_labels, probabilities
        )
        after_corrected, after_corrections, after_violations = _correct_sets(
            corrector, after_labels, probabilities
        )
        before_sets.append(set(before_corrected))
        after_sets.append(set(after_corrected))
        validation_items.append(
            {
                "application_id": application["id"],
                "text": application["text"],
                "true_labels": sorted(application["labels"]),
                "before_thresholded_labels": before_labels,
                "before_corrected_labels": before_corrected,
                "after_thresholded_labels": after_labels,
                "after_corrected_labels": after_corrected,
                "before_corrections": before_corrections,
                "before_violations": before_violations,
                "after_corrections": after_corrections,
                "after_violations": after_violations,
            }
        )

    observed_history_labels = sorted(
        set(catalog.predictable_labels) | set().union(*train_label_sets)
        | (set().union(*validation_truth) if validation_truth else set())
    )
    metric_labels = observed_history_labels or split_model.labels
    threshold_comparison = _threshold_comparison(
        metric_labels,
        validation_truth,
        before_sets,
        after_sets,
        threshold_info,
        Counter(label for application in train_apps for label in application["labels"]),
    )

    final_model = LabelModel.fit(
        [application["normalized_tokens"] for application in historical],
        [set(application["labels"]) for application in historical],
        max_features=max_features,
        random_state=seed,
    )
    final_model_version = _version_hash(
        {
            "strategy": "ovr-logistic-v1",
            "labels": final_model.labels,
            "feature_dimension": final_model.feature_space.dimension,
            "max_features": max_features,
        },
        "model",
    )
    threshold_version = threshold_info["version"]
    hierarchy_version = hierarchy.version

    pending_probabilities, pending_unknown_counts = final_model.predict_batch(
        [application["normalized_tokens"] for application in pending]
    )
    pending_records: list[dict] = []
    review_list: list[dict] = []
    for application, probabilities, unknown_count in zip(
        pending, pending_probabilities, pending_unknown_counts
    ):
        thresholded = threshold_labels(probabilities, selected_thresholds, default=BASE_THRESHOLD)
        corrected, corrections, violations = _correct_sets(corrector, thresholded, probabilities)
        review_items = build_review_items(
            application,
            probabilities,
            corrected,
            confidence_threshold,
            review_candidate_floor,
            catalog,
            hierarchy,
            hierarchy_violations=violations,
        )
        review_list.extend(review_items)
        pending_records.append(
            _prediction_record(
                application,
                probabilities,
                thresholded,
                corrected,
                corrections,
                violations,
                review_items,
                final_model.feature_space.dimension,
                final_model.training_samples,
                unknown_count,
                threshold_version,
                hierarchy_version,
                final_model_version,
                "pending",
            )
        )

    database_summaries = []
    with SQLiteStore(database_path) as store:
        for record in pending_records:
            database_summaries.append(store.upsert_application(record))
        store.write_run_metadata(
            "last_run",
            {
                "threshold_version": threshold_version,
                "hierarchy_version": hierarchy_version,
                "model_version": final_model_version,
                "feature_dimension": final_model.feature_space.dimension,
                "training_samples": final_model.training_samples,
                "business_code": None if validation.ok else "E_HIER",
            },
        )
        store.write_run_metadata("thresholds", threshold_info)

    final_unknown_examples: list[list[str]] = []
    if pending:
        _, final_unknown_examples = final_model.feature_space.transform(
            [application["normalized_tokens"] for application in pending]
        )

    report = {
        "status": "ok" if validation.ok else "error",
        "business_code": None if validation.ok else "E_HIER",
        "hierarchy_validation": validation.as_dict(),
        "hierarchy_correction_enabled": validation.ok,
        "model": {
            **final_model.metadata(final_unknown_examples),
            "final_model_version": final_model_version,
            "split_model_feature_dimension": split_model.feature_space.dimension,
            "final_model_feature_dimension": final_model.feature_space.dimension,
            "max_features": max_features,
            "unknown_feature_policy": "unseen features are counted into the explicit <UNK> dimension, never silently dropped",
        },
        "split": split_info,
        "threshold_comparison": threshold_comparison,
        "validation": {
            "items": validation_items,
            "unknown_feature_counts": validation_unknown_counts,
            "labels": metric_labels,
            "metrics_before": threshold_comparison["before"],
            "metrics_after": threshold_comparison["after"],
        },
        "predictions": pending_records,
        "review_list": review_list,
        "review_application_count": len({item["application_id"] for item in review_list}),
        "database": {
            "path": str(Path(database_path).resolve()),
            "written": database_summaries,
        },
        "paths": {
            "historical": str(Path(historical_path).resolve()),
            "pending": str(Path(pending_path).resolve()),
            "catalog": str(Path(catalog_path).resolve()),
            "hierarchy": str(Path(hierarchy_path).resolve()),
        },
    }

    if report_path:
        path = Path(report_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        report["artifacts"] = {**report.get("artifacts", {}), "report": str(path.resolve())}

    if validation_predictions_path:
        path = Path(validation_predictions_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        validation_predictions = {
            "labels": metric_labels,
            "prediction_field": "corrected_labels",
            "items": validation_items,
            "report_metrics": {
                "before": threshold_comparison["before"],
                "after": threshold_comparison["after"],
            },
            "threshold_version": threshold_version,
        }
        with path.open("w", encoding="utf-8") as handle:
            json.dump(validation_predictions, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        if "artifacts" not in report:
            report["artifacts"] = {}
        report["artifacts"]["validation_predictions"] = str(path.resolve())

    if report_path and isinstance(report.get("artifacts"), dict):
        path = Path(report_path)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")

    return report
