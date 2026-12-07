from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

from .anomalies import audit_consistency
from .constants import (
    DEFAULT_SEED,
    HOLDOUT_WORKPIECES,
    STAGE_LABELS,
    UPGRADE_ANALYSIS_AT,
)
from .dedup import build_normalized_samples, dedup_summary, decision_set_hash
from .evaluator import align_evaluations, evaluate_dataset
from .features import FEATURE_INPUTS, FEATURE_NAMES, changed_features, compute_features
from .generator import load_measurements
from .util import (
    canonical_json,
    parse_datetime,
    read_json,
    round_float,
    sha256_file,
    sha256_json,
    write_csv,
    write_json,
)
from .versions import CalibrationRegistry, load_registry


SAMPLE_FIELDS = (
    "sample_id",
    "workpiece_id",
    "process_stage",
    "measurement_id",
    "measurement_at",
    "label",
    "label_measured_at",
    "phase_signature",
    "fringe_density",
    "phase_point_count",
    "sequence_no",
    "exact_duplicate_suffix_count",
    "measurement_status",
    "label_after_snapshot",
)

DECISION_FIELDS = (
    "decision_id",
    "workpiece_id",
    "process_stage",
    "measurement_id",
    "measured_at",
    "status",
    "phase_signature",
    "fringe_density",
    "decision",
    "retained_measurement_id",
    "duplicate_of",
    "final_retained_measurement_id",
    "reason",
    "record_purpose",
)

BINDING_FIELDS = (
    "binding_id",
    "dataset_mode",
    "sample_id",
    "workpiece_id",
    "process_stage",
    "measurement_id",
    "phase_signature",
    "feature_name",
    "value",
    "calibration_version",
    "method",
    "params_json",
    "dependency_inputs",
    "snapshot_at",
    "revision",
    "active",
    "recomputed",
    "reused_from_binding_id",
    "supersedes_binding_id",
)

DIFF_FIELDS = (
    "sample_id",
    "workpiece_id",
    "process_stage",
    "feature_name",
    "old_value",
    "new_value",
    "delta",
    "absolute_delta",
    "relative_delta",
    "old_calibration_version",
    "new_calibration_version",
    "dependency_inputs",
    "recomputed_at",
    "base_binding_id",
    "new_binding_id",
)


def _binding_row(
    *,
    binding_id: str,
    dataset_mode: str,
    sample: Mapping[str, Any],
    feature_name: str,
    value: float,
    version_id: str,
    spec: Mapping[str, Any],
    snapshot_at: str,
    revision: int,
    active: bool,
    recomputed: bool,
    reused_from_binding_id: str = "",
    supersedes_binding_id: str = "",
) -> dict[str, Any]:
    return {
        "binding_id": binding_id,
        "dataset_mode": dataset_mode,
        "sample_id": sample["sample_id"],
        "workpiece_id": sample["workpiece_id"],
        "process_stage": sample["process_stage"],
        "measurement_id": sample["measurement_id"],
        "phase_signature": sample["phase_signature"],
        "feature_name": feature_name,
        "value": round_float(float(value), 10),
        "calibration_version": version_id,
        "method": spec["method"],
        "params_json": canonical_json(spec["params"]),
        "dependency_inputs": "|".join(FEATURE_INPUTS[feature_name]),
        "snapshot_at": snapshot_at,
        "revision": revision,
        "active": active,
        "recomputed": recomputed,
        "reused_from_binding_id": reused_from_binding_id,
        "supersedes_binding_id": supersedes_binding_id,
    }


def build_base_snapshots(
    samples: Iterable[Mapping[str, Any]],
    selected_records: Mapping[str, Mapping[str, Any]],
    registry: CalibrationRegistry,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    bindings: list[dict[str, Any]] = []
    version_by_sample: dict[str, str] = {}
    for sample in sorted(samples, key=lambda row: row["sample_id"]):
        record = selected_records[sample["sample_id"]]
        version = registry.active_at(sample["workpiece_id"], sample["measurement_at"])
        version_by_sample[sample["sample_id"]] = version.version_id
        features = compute_features(
            record["phase_sequence"],
            float(record["fringe_density"]),
            version.feature_specs,
        )
        for feature_name in FEATURE_NAMES:
            spec = version.feature_specs[feature_name]
            bindings.append(
                _binding_row(
                    binding_id=f"BND-{sample['sample_id']}-{feature_name}-{version.version_id}-r1",
                    dataset_mode="base",
                    sample=sample,
                    feature_name=feature_name,
                    value=features[feature_name],
                    version_id=version.version_id,
                    spec=spec,
                    snapshot_at=sample["measurement_at"],
                    revision=1,
                    active=True,
                    recomputed=False,
                )
            )
    bindings.sort(key=lambda row: (row["sample_id"], row["feature_name"]))
    return bindings, version_by_sample


def build_upgraded_snapshots(
    *,
    samples: Iterable[Mapping[str, Any]],
    selected_records: Mapping[str, Mapping[str, Any]],
    base_bindings: Iterable[Mapping[str, Any]],
    base_versions: Mapping[str, str],
    registry: CalibrationRegistry,
    analysis_at: str,
) -> dict[str, Any]:
    samples = list(samples)
    base_rows_by_sample: dict[str, list[Mapping[str, Any]]] = {}
    for binding in base_bindings:
        base_rows_by_sample.setdefault(str(binding["sample_id"]), []).append(binding)

    new_bindings: list[dict[str, Any]] = []
    affected_samples: list[dict[str, Any]] = []
    recompute_diffs: list[dict[str, Any]] = []
    reused_samples: list[dict[str, Any]] = []
    reused_features: list[dict[str, Any]] = []
    attribution_rows: list[dict[str, Any]] = []

    for sample in sorted(samples, key=lambda row: row["sample_id"]):
        sample_id = str(sample["sample_id"])
        base_rows = sorted(base_rows_by_sample[sample_id], key=lambda row: row["feature_name"])
        base_version_id = base_versions[sample_id]
        base_version = registry.get(base_version_id)
        candidate = registry.latest(str(sample["workpiece_id"]), analysis_at)
        recomputed_rows: list[dict[str, Any]] = []

        if candidate.version_id == base_version_id:
            changed: dict[str, list[str]] = {}
            affected_reason = "latest_version_not_applicable_to_workpiece"
        else:
            changed = changed_features(base_version.feature_specs, candidate.feature_specs)
            affected_reason = (
                "dependent_feature_spec_changed"
                if changed
                else "new_version_changes_no_feature_spec_used_by_sample"
            )

        for base_row in base_rows:
            feature_name = str(base_row["feature_name"])
            if feature_name not in changed:
                reused = dict(base_row)
                reused["dataset_mode"] = "new"
                reused["active"] = True
                reused["recomputed"] = False
                reused["reused_from_binding_id"] = base_row["binding_id"]
                reused["supersedes_binding_id"] = ""
                new_bindings.append(reused)
                reused_features.append(reused)
                continue

            record = selected_records[sample_id]
            feature = compute_features(
                record["phase_sequence"],
                float(record["fringe_density"]),
                candidate.feature_specs,
            )[feature_name]
            new_binding_id = (
                f"BND-{sample_id}-{feature_name}-{candidate.version_id}-r2"
            )
            new_row = _binding_row(
                binding_id=new_binding_id,
                dataset_mode="new",
                sample=sample,
                feature_name=feature_name,
                value=feature,
                version_id=candidate.version_id,
                spec=candidate.feature_specs[feature_name],
                snapshot_at=analysis_at,
                revision=2,
                active=True,
                recomputed=True,
                supersedes_binding_id=str(base_row["binding_id"]),
            )
            new_bindings.append(new_row)
            recomputed_rows.append(new_row)

            old_value = float(base_row["value"])
            delta = float(feature) - old_value
            relative_delta = delta / old_value if abs(old_value) > 1e-15 else 0.0
            recompute_diffs.append(
                {
                    "sample_id": sample_id,
                    "workpiece_id": sample["workpiece_id"],
                    "process_stage": sample["process_stage"],
                    "feature_name": feature_name,
                    "old_value": round_float(old_value, 10),
                    "new_value": round_float(float(feature), 10),
                    "delta": round_float(delta, 10),
                    "absolute_delta": round_float(abs(delta), 10),
                    "relative_delta": round_float(relative_delta, 10),
                    "old_calibration_version": base_version_id,
                    "new_calibration_version": candidate.version_id,
                    "dependency_inputs": "|".join(changed[feature_name]),
                    "recomputed_at": analysis_at,
                    "base_binding_id": base_row["binding_id"],
                    "new_binding_id": new_binding_id,
                }
            )

        feature_versions = {
            str(row["feature_name"]): str(row["calibration_version"])
            for row in new_bindings
            if row["sample_id"] == sample_id
        }
        if recomputed_rows:
            affected_samples.append(
                {
                    "sample_id": sample_id,
                    "workpiece_id": sample["workpiece_id"],
                    "process_stage": sample["process_stage"],
                    "measurement_id": sample["measurement_id"],
                    "base_version": base_version_id,
                    "candidate_version": candidate.version_id,
                    "affected_features": sorted(changed),
                    "recomputed_features": sorted(row["feature_name"] for row in recomputed_rows),
                    "preserved_features": sorted(
                        row["feature_name"]
                        for row in new_bindings
                        if row["sample_id"] == sample_id and not row["recomputed"]
                    ),
                    "reason": affected_reason,
                    "dependencies": {
                        feature: changed[feature] for feature in sorted(changed)
                    },
                    "finalized_base_rows_preserved": len(base_rows),
                }
            )
        else:
            reused_samples.append(
                {
                    "sample_id": sample_id,
                    "workpiece_id": sample["workpiece_id"],
                    "process_stage": sample["process_stage"],
                    "measurement_id": sample["measurement_id"],
                    "base_version": base_version_id,
                    "candidate_version": candidate.version_id,
                    "reason": affected_reason,
                    "reused_feature_count": len(base_rows),
                }
            )

        attribution_rows.append(
            {
                "sample_id": sample_id,
                "workpiece_id": sample["workpiece_id"],
                "process_stage": sample["process_stage"],
                "measurement_id": sample["measurement_id"],
                "base_calibration_version": base_version_id,
                "active_feature_versions_json": canonical_json(feature_versions),
                "affected_feature_count": len(recomputed_rows),
                "recomputed_features": "|".join(sorted(row["feature_name"] for row in recomputed_rows)),
                "reused_features": "|".join(
                    sorted(
                        row["feature_name"]
                        for row in new_bindings
                        if row["sample_id"] == sample_id and not row["recomputed"]
                    )
                ),
                "analysis_at": analysis_at,
            }
        )

    new_bindings.sort(key=lambda row: (row["sample_id"], row["feature_name"]))
    recompute_diffs.sort(key=lambda row: (row["sample_id"], row["feature_name"]))
    reused_samples.sort(key=lambda row: row["sample_id"])
    reused_features.sort(key=lambda row: (row["sample_id"], row["feature_name"]))
    attribution_rows.sort(key=lambda row: row["sample_id"])

    reasons = Counter(
        row["reason"] for row in list(affected_samples) + list(reused_samples)
    )
    return {
        "new_bindings": new_bindings,
        "affected_samples": affected_samples,
        "recompute_diffs": recompute_diffs,
        "reused_samples": reused_samples,
        "reused_features": reused_features,
        "attribution_rows": attribution_rows,
        "reason_counts": dict(sorted(reasons.items())),
        "base_binding_count": sum(len(rows) for rows in base_rows_by_sample.values()),
        "base_rows_mutated": 0,
    }


def build_workpiece_version_matrix(
    *,
    registry: CalibrationRegistry,
    analysis_at: str,
    samples: Iterable[Mapping[str, Any]],
    affected_sample_ids: Iterable[str],
) -> list[dict[str, Any]]:
    samples = list(samples)
    affected = set(affected_sample_ids)
    rows: list[dict[str, Any]] = []
    for workpiece_id in sorted({sample["workpiece_id"] for sample in samples}):
        workpiece_samples = [sample for sample in samples if sample["workpiece_id"] == workpiece_id]
        base_version = registry.active_at(workpiece_id, workpiece_samples[0]["measurement_at"])
        candidate = registry.latest(workpiece_id, analysis_at)
        changed = changed_features(base_version.feature_specs, candidate.feature_specs)
        affected_count = sum(1 for sample in workpiece_samples if sample["sample_id"] in affected)
        if candidate.version_id == base_version.version_id:
            applied_version = base_version.version_id
            partial_versions = [
                version
                for version in registry.versions
                if version.scope_mode == "selected_workpieces"
                and not version.applies_to(workpiece_id)
                and parse_datetime(version.effective_at) <= parse_datetime(analysis_at)
            ]
            partial_version = partial_versions[-1] if partial_versions else None
            unchanged_reason = (
                f"{partial_version.version_id}_partial_scope_excludes_{workpiece_id}; "
                f"{base_version.version_id} is retained"
                if partial_version
                else f"no newer applicable calibration version; {base_version.version_id} is retained"
            )
            in_upgrade_scope = False
        else:
            applied_version = candidate.version_id
            unchanged_reason = "" if changed else "candidate_version_changes_no_dependent_feature"
            in_upgrade_scope = True
        rows.append(
            {
                "workpiece_id": workpiece_id,
                "sample_count": len(workpiece_samples),
                "base_calibration_version": base_version.version_id,
                "candidate_version_at_analysis": candidate.version_id,
                "applied_version": applied_version,
                "in_upgrade_scope": in_upgrade_scope,
                "changed_features": "|".join(sorted(changed)),
                "affected_sample_count": affected_count,
                "unchanged_reason": unchanged_reason,
                "analysis_at": analysis_at,
            }
        )
    return rows


def _evaluation_score_rows(evaluation: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for score in evaluation["scores"]:
        row = {
            "mode": evaluation["mode"],
            "dataset_mode": evaluation["dataset_mode"],
            "sample_id": score["sample_id"],
            "workpiece_id": score["workpiece_id"],
            "process_stage": score["process_stage"],
            "split": score["split"],
            "label": score["label"],
            "prediction": score["prediction"],
            "correct": score["correct"],
            "logit": score["logit"],
            "probability": score["probability"],
            "intercept": score["intercept"],
            "contributions_json": canonical_json(score["contributions"]),
            "feature_values_json": canonical_json(score["feature_values"]),
            "standardized_values_json": canonical_json(score["standardized_values"]),
        }
        for feature_name in FEATURE_NAMES:
            row[f"contribution_{feature_name}"] = score["contributions"][feature_name]
        rows.append(row)
    return sorted(rows, key=lambda row: (row["mode"], row["split"], row["sample_id"]))


def _misclassified_rows(evaluation: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for score in evaluation["misclassified_samples"]:
        rows.append(
            {
                "mode": evaluation["mode"],
                "sample_id": score["sample_id"],
                "workpiece_id": score["workpiece_id"],
                "process_stage": score["process_stage"],
                "label": score["label"],
                "prediction": score["prediction"],
                "probability": score["probability"],
                "logit": score["logit"],
            }
        )
    return sorted(rows, key=lambda row: (row["mode"], row["sample_id"]))


def _artifact_hashes(out_dir: Path) -> dict[str, str]:
    ignored = {"interferometry.sqlite", "run_manifest.json"}
    return {
        path.name: sha256_file(path)
        for path in sorted(out_dir.iterdir())
        if path.is_file() and path.name not in ignored
    }


def run_pipeline(
    *,
    data_dir: str | Path,
    out_dir: str | Path,
    seed: int = DEFAULT_SEED,
    analysis_at: str = UPGRADE_ANALYSIS_AT,
    write_database: bool = True,
    run_id: str = "RUN-MAIN",
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    measurements = load_measurements(data_dir / "measurements.json")
    versions_payload = read_json(data_dir / "calibration_versions.json")
    registry = load_registry(versions_payload)
    legacy_pool = read_json(data_dir / "legacy_pool.json")
    generator_manifest = read_json(data_dir / "generator_manifest.json")

    dedup = build_normalized_samples(measurements)
    base_bindings, base_versions = build_base_snapshots(
        dedup.samples,
        dedup.selected_records,
        registry,
    )
    upgrade = build_upgraded_snapshots(
        samples=dedup.samples,
        selected_records=dedup.selected_records,
        base_bindings=base_bindings,
        base_versions=base_versions,
        registry=registry,
        analysis_at=analysis_at,
    )
    affected_ids = [row["sample_id"] for row in upgrade["affected_samples"]]
    workpiece_matrix = build_workpiece_version_matrix(
        registry=registry,
        analysis_at=analysis_at,
        samples=dedup.samples,
        affected_sample_ids=affected_ids,
    )

    old_evaluation = evaluate_dataset(
        mode="old",
        dataset_mode="base",
        samples=dedup.samples,
        bindings=base_bindings,
        holdout_workpieces=HOLDOUT_WORKPIECES,
        analysis_at=analysis_at,
    )
    new_evaluation = evaluate_dataset(
        mode="new",
        dataset_mode="new",
        samples=dedup.samples,
        bindings=upgrade["new_bindings"],
        holdout_workpieces=HOLDOUT_WORKPIECES,
        analysis_at=analysis_at,
    )
    alignment = align_evaluations(
        old_evaluation=old_evaluation,
        new_evaluation=new_evaluation,
        affected_sample_ids=affected_ids,
    )

    anomaly_report = audit_consistency(
        samples=dedup.samples,
        active_bindings=upgrade["new_bindings"],
        legacy_pool=legacy_pool,
    )
    anomaly_rows = anomaly_report["anomalies"]
    label_late_ids = sorted(
        row["sample_ids"]
        for row in anomaly_rows
        if row["anomaly_type"] == "LABEL_AFTER_SNAPSHOT"
    )
    voided_pool_ids = sorted(
        row["sample_ids"]
        for row in anomaly_rows
        if row["anomaly_type"] == "VOIDED_MEASUREMENT_IN_POOL"
    )
    dual_version_ids = sorted(
        row["sample_ids"]
        for row in anomaly_rows
        if row["anomaly_type"] == "DUAL_ACTIVE_CALIBRATION_FEATURES"
    )
    duplicate_pool_ids = sorted(
        row["sample_ids"]
        for row in anomaly_rows
        if row["anomaly_type"] == "DUPLICATE_MEASUREMENT_IN_POOL"
    )
    alignment["data_quality_context"] = {
        "normalized_sample_count": len(dedup.samples),
        "duplicate_measurements_excluded": dedup_summary(dedup.decisions).get(
            "EXCLUDE_SAME_SIGNATURE_DUPLICATE", 0
        ),
        "superseded_measurements_excluded": dedup_summary(dedup.decisions).get(
            "EXCLUDE_SUPERSEDED_BY_LATER_MEASUREMENT", 0
        ),
        "voided_measurements_excluded": dedup_summary(dedup.decisions).get(
            "EXCLUDE_VOIDED", 0
        ),
        "anomaly_count": anomaly_report["anomaly_count"],
        "anomaly_type_counts": anomaly_report["anomaly_type_counts"],
        "label_after_snapshot_sample_ids": label_late_ids,
        "voided_measurement_in_pool_sample_ids": voided_pool_ids,
        "dual_active_calibration_sample_ids": dual_version_ids,
        "duplicate_measurement_in_pool_sample_ids": duplicate_pool_ids,
        "metric_status": (
            "provisional_until_current_pool_anomalies_are_resolved"
            if label_late_ids or voided_pool_ids or dual_version_ids or duplicate_pool_ids
            else "current_pool_consistent"
        ),
    }

    normalized_payload = {
        "schema_version": "1.0",
        "seed": seed,
        "samples": dedup.samples,
        "dedup_summary": dedup_summary(dedup.decisions),
        "decision_set_hash": decision_set_hash(dedup.decisions),
    }
    affected_payload = {
        "schema_version": "1.0",
        "analysis_at": analysis_at,
        "calibration_version_set_hash": registry.version_set_hash(),
        "affected_sample_count": len(upgrade["affected_samples"]),
        "recomputed_feature_count": len(upgrade["recompute_diffs"]),
        "reused_sample_count": len(upgrade["reused_samples"]),
        "reused_feature_count": len(upgrade["reused_features"]),
        "immutable_base_binding_count": upgrade["base_binding_count"],
        "finalized_sample_count": len(dedup.samples),
        "finalized_base_snapshot_mutated": False,
        "base_rows_mutated": upgrade["base_rows_mutated"],
        "reason_counts": upgrade["reason_counts"],
        "affected_samples": upgrade["affected_samples"],
        "reused_samples": upgrade["reused_samples"],
        "workpiece_version_matrix": workpiece_matrix,
    }
    evaluation_payload = {
        "schema_version": "1.0",
        "old": old_evaluation,
        "new": new_evaluation,
        "alignment": alignment,
    }

    write_json(out_dir / "normalized_samples.json", normalized_payload)
    write_csv(out_dir / "normalized_samples.csv", dedup.samples, SAMPLE_FIELDS)
    write_csv(out_dir / "dedup_decisions.csv", dedup.decisions, DECISION_FIELDS)
    write_csv(out_dir / "feature_bindings.csv", base_bindings, BINDING_FIELDS)
    write_csv(out_dir / "feature_bindings_new.csv", upgrade["new_bindings"], BINDING_FIELDS)
    write_csv(out_dir / "recompute_diffs.csv", upgrade["recompute_diffs"], DIFF_FIELDS)
    write_csv(
        out_dir / "reused_samples.csv",
        upgrade["reused_samples"],
        (
            "sample_id",
            "workpiece_id",
            "process_stage",
            "measurement_id",
            "base_version",
            "candidate_version",
            "reason",
            "reused_feature_count",
        ),
    )
    write_csv(out_dir / "reused_features.csv", upgrade["reused_features"], BINDING_FIELDS)
    write_json(out_dir / "affected_scope.json", affected_payload)
    write_csv(
        out_dir / "workpiece_version_matrix.csv",
        workpiece_matrix,
        (
            "workpiece_id",
            "sample_count",
            "base_calibration_version",
            "candidate_version_at_analysis",
            "applied_version",
            "in_upgrade_scope",
            "changed_features",
            "affected_sample_count",
            "unchanged_reason",
            "analysis_at",
        ),
    )
    write_csv(
        out_dir / "sample_calibration_attribution.csv",
        upgrade["attribution_rows"],
        (
            "sample_id",
            "workpiece_id",
            "process_stage",
            "measurement_id",
            "base_calibration_version",
            "active_feature_versions_json",
            "affected_feature_count",
            "recomputed_features",
            "reused_features",
            "analysis_at",
        ),
    )
    write_json(out_dir / "evaluation_old.json", old_evaluation)
    write_json(out_dir / "evaluation_new.json", new_evaluation)
    write_json(out_dir / "evaluation_alignment.json", alignment)
    write_json(out_dir / "evaluation_summary.json", evaluation_payload)
    write_csv(out_dir / "evaluation_scores.csv", _evaluation_score_rows(old_evaluation) + _evaluation_score_rows(new_evaluation))
    write_csv(out_dir / "evaluation_misclassified.csv", _misclassified_rows(old_evaluation) + _misclassified_rows(new_evaluation))
    write_json(out_dir / "anomalies.json", anomaly_report)
    write_csv(
        out_dir / "anomalies.csv",
        anomaly_report["anomalies"],
        (
            "anomaly_id",
            "anomaly_type",
            "source",
            "workpiece_id",
            "process_stage",
            "sample_ids",
            "measurement_ids",
            "calibration_versions",
            "severity",
            "details",
            "recommendation",
        ),
    )

    summary = {
        "schema_version": "1.0",
        "seed": seed,
        "analysis_at": analysis_at,
        "source_data_hash": sha256_json(
            {
                "measurements": measurements,
                "versions": versions_payload,
                "legacy_pool": legacy_pool,
            }
        ),
        "generator_manifest_hash": sha256_json(generator_manifest),
        "sample_count": len(dedup.samples),
        "dedup_decision_count": len(dedup.decisions),
        "dedup_summary": dedup_summary(dedup.decisions),
        "base_binding_count": len(base_bindings),
        "new_binding_count": len(upgrade["new_bindings"]),
        "affected_sample_count": len(upgrade["affected_samples"]),
        "recompute_diff_count": len(upgrade["recompute_diffs"]),
        "anomaly_count": anomaly_report["anomaly_count"],
        "anomaly_type_counts": anomaly_report["anomaly_type_counts"],
        "metric_status": alignment["data_quality_context"]["metric_status"],
        "old_accuracy": old_evaluation["metrics"]["accuracy"],
        "new_accuracy": new_evaluation["metrics"]["accuracy"],
        "accuracy_delta": alignment["accuracy_delta"],
        "holdout_workpieces": list(HOLDOUT_WORKPIECES),
        "stage_labels": STAGE_LABELS,
    }
    write_json(out_dir / "pipeline_summary.json", summary)

    db_path = out_dir / "interferometry.sqlite"
    if write_database:
        from .database import write_run

        write_run(
            db_path=db_path,
            run_id=run_id,
            batch_id=f"BATCH-{seed}-{summary['source_data_hash'][:10]}-MAIN",
            seed=seed,
            analysis_at=analysis_at,
            source_data_hash=summary["source_data_hash"],
            calibration_versions=registry.to_rows(),
            version_set_hash=registry.version_set_hash(),
            samples=dedup.samples,
            decisions=dedup.decisions,
            base_bindings=base_bindings,
            new_bindings=upgrade["new_bindings"],
            recompute_diffs=upgrade["recompute_diffs"],
            affected_samples=upgrade["affected_samples"],
            workpiece_versions=workpiece_matrix,
            old_evaluation=old_evaluation,
            new_evaluation=new_evaluation,
            alignment=alignment,
            anomalies=anomaly_report["anomalies"],
            summary=summary,
        )

    manifest = {
        "schema_version": "1.0",
        "seed": seed,
        "analysis_at": analysis_at,
        "artifact_hashes": _artifact_hashes(out_dir),
        "summary": summary,
    }
    write_json(out_dir / "run_manifest.json", manifest)
    return manifest

