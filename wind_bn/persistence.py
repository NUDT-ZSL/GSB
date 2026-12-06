from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np

from .common import read_json, round_floats, write_json
from .generator import generate_samples
from .inference import BayesianNetwork, infer_blade_record


def write_split_csv(
    path: str | Path,
    rows: list[dict[str, Any]],
) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        destination.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with open(destination, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            clean_row = {
                key: ("" if value is None else value) for key, value in row.items()
            }
            writer.writerow(clean_row)


def _max_numeric_difference(left: Any, right: Any) -> float:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right))
    if isinstance(left, dict) and isinstance(right, dict):
        return max(
            (
                _max_numeric_difference(left[key], right[key])
                for key in set(left) | set(right)
                if key in left and key in right
            ),
            default=0.0,
        )
    if isinstance(left, list) and isinstance(right, list):
        return max(
            (
                _max_numeric_difference(left_item, right_item)
                for left_item, right_item in zip(left, right)
            ),
            default=0.0,
        )
    return 0.0


def verify_reload_consistency(
    run_directory: str | Path,
    tolerance: float,
) -> dict[str, Any]:
    run_path = Path(run_directory)
    config = read_json(run_path / "config_snapshot.json")
    model = read_json(run_path / "model.json")
    test_evidence = read_json(run_path / "data" / "test_evidence.json")
    inference_results = read_json(run_path / "inference_results.json")
    network = BayesianNetwork(model)

    feature_metadata = {
        item["name"]: item for item in config["data"]["features"]
    }
    target_names = list(config["inference"]["query_nodes"])
    feature_names = list(model["retained_features"])
    records_by_id = {
        record["blade_id"]: record
        for record in inference_results["blades"]
    }
    recomputed_post_error = 0.0
    recomputed_contribution_error = 0.0
    mismatches: list[dict[str, Any]] = []
    for evidence_record in test_evidence["records"]:
        blade_id = evidence_record["blade_id"]
        original = records_by_id.get(blade_id)
        if original is None:
            mismatches.append({"blade_id": blade_id, "reason": "missing persisted result"})
            continue
        raw_values = {
            feature_name: evidence_record["raw_features"].get(feature_name)
            for feature_name in model["retained_features"]
        }
        recomputed = infer_blade_record(
            network=network,
            blade_id=blade_id,
            sample_index=int(evidence_record["sample_index"]),
            evidence={
                key: int(value)
                for key, value in evidence_record["evidence_bins"].items()
            },
            raw_values=raw_values,
            target_names=target_names,
            feature_names=feature_names,
            feature_metadata=feature_metadata,
            inference_config=config["inference"],
            model_version=model["model_version"],
            injected_conflict=bool(evidence_record["injected_conflict"]),
            conflict_type=evidence_record["conflict_type"],
        )
        for target in target_names:
            difference = abs(
                float(recomputed["posterior"][target]["positive_probability"])
                - float(original["posterior"][target]["positive_probability"])
            )
            recomputed_post_error = max(recomputed_post_error, difference)
            if difference > tolerance:
                mismatches.append(
                    {
                        "blade_id": blade_id,
                        "target": target,
                        "reason": "posterior mismatch",
                        "difference": difference,
                    }
                )
        for target in target_names:
            left = recomputed["contributions"]["all_variables"][target]
            right = original["contributions"]["all_variables"][target]
            contribution_difference = _max_numeric_difference(left, right)
            recomputed_contribution_error = max(
                recomputed_contribution_error, contribution_difference
            )
            if contribution_difference > tolerance:
                mismatches.append(
                    {
                        "blade_id": blade_id,
                        "target": target,
                        "reason": "contribution mismatch",
                        "difference": contribution_difference,
                    }
                )

    regenerated = generate_samples(config)
    expected_fingerprint = inference_results["data_bundle_fingerprint"]
    regenerated_fingerprint = regenerated.metadata()["bundle_fingerprint"]
    sample_count_match = (
        regenerated.n_samples == int(test_evidence["n_samples_total"])
    )
    return {
        "status": (
            "PASS"
            if not mismatches
            and sample_count_match
            and regenerated_fingerprint == expected_fingerprint
            else "FAIL"
        ),
        "model_version": model["model_version"],
        "reload_tolerance": tolerance,
        "samples_checked": len(test_evidence["records"]),
        "max_posterior_abs_difference": recomputed_post_error,
        "max_contribution_abs_difference": recomputed_contribution_error,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "fixed_seed_regeneration": {
            "seed": int(config["runtime"]["seed"]),
            "expected_bundle_fingerprint": expected_fingerprint,
            "regenerated_bundle_fingerprint": regenerated_fingerprint,
            "bundle_match": regenerated_fingerprint == expected_fingerprint,
            "sample_count_match": sample_count_match,
        },
        "method": (
            "Reload model.json and test_evidence.json from disk, rebuild the "
            "Bayesian network, and recompute every test posterior and evidence "
            "contribution without using in-memory parameters."
        ),
    }


def make_test_evidence_artifact(
    bundle: Any,
    test_indices: np.ndarray,
    feature_names: list[str],
    discretizers: dict[str, Any],
    evidence_by_index: dict[int, dict[str, int]],
    target_names: list[str],
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for row_index in test_indices:
        index = int(row_index)
        raw_features = {
            feature_name: (
                None
                if not np.isfinite(float(bundle.features[index, column]))
                else float(bundle.features[index, column])
            )
            for column, feature_name in enumerate(feature_names)
        }
        records.append(
            {
                "blade_id": bundle.blade_ids[index],
                "sample_index": index,
                "raw_features": raw_features,
                "evidence_bins": {
                    key: int(value)
                    for key, value in evidence_by_index[index].items()
                },
                "true_labels": {
                    target: int(bundle.labels[target][index])
                    for target in target_names
                },
                "injected_conflict": bool(bundle.injected_conflict[index]),
                "conflict_type": bundle.conflict_type[index],
            }
        )
    return {
        "n_samples_total": bundle.n_samples,
        "records": records,
        "missing_policy": "NaN features are omitted from inference evidence",
    }


def make_diagnostics_view(
    inference_results: dict[str, Any],
    target_names: list[str],
) -> dict[str, Any]:
    blades: list[dict[str, Any]] = []
    conflict_blades: list[str] = []
    boundary_blades: list[str] = []
    for record in inference_results["blades"]:
        if record["injected_conflict"]:
            conflict_blades.append(record["blade_id"])
        boundary_flags = [
            target
            for target in target_names
            if record["boundary_diagnostics"][target]["near_decision_boundary"]
        ]
        if boundary_flags:
            boundary_blades.append(record["blade_id"])
        contribution_ranking = {
            target: [
                {
                    "rank": item["rank"],
                    "variable": item["variable"],
                    "display_name": item["display_name"],
                    "value_state_label": item["value_state_label"],
                    "raw_value": item["raw_value"],
                    "delta": item["delta"],
                    "direction": item["direction"],
                }
                for item in record["contributions"]["all_variables"][target]
            ]
            for target in target_names
        }
        blades.append(
            {
                "blade_id": record["blade_id"],
                "model_version": record["model_version"],
                "injected_conflict": record["injected_conflict"],
                "conflict_type": record["conflict_type"],
                "posterior": record["posterior"],
                "maintenance_priority": record["maintenance_priority"],
                "evidence": record["evidence"],
                "contribution_ranking": contribution_ranking,
                "top3": record["contributions"]["top3_by_target"],
                "opposing_evidence": record["contributions"]["opposing_evidence"],
                "boundary_diagnostics": record["boundary_diagnostics"],
            }
        )
    maintenance_queue = sorted(
        (
            {
                "blade_id": record["blade_id"],
                "risk_score": max(
                    float(
                        record["posterior"][target]["positive_probability"]
                    )
                    for target in target_names
                ),
                "damage_positive_probability": float(
                    record["posterior"]["damage"]["positive_probability"]
                ),
                "abnormal_vibration_positive_probability": float(
                    record["posterior"][
                        "abnormal_vibration"
                    ]["positive_probability"]
                ),
                "decision": record["maintenance_priority"]["decision"],
                "injected_conflict": record["injected_conflict"],
            }
            for record in inference_results["blades"]
        ),
        key=lambda item: (
            -item["risk_score"],
            -item["damage_positive_probability"],
            item["blade_id"],
        ),
    )
    for rank, item in enumerate(maintenance_queue, start=1):
        item["maintenance_rank"] = rank
    return {
        "view": "blade_by_blade_posterior_and_evidence_contribution",
        "model_version": inference_results["model_version"],
        "maintenance_queue_rule": (
            "risk_score = max(P(damage=1), P(abnormal_vibration=1)); "
            "ties prefer higher damage posterior, then blade_id"
        ),
        "summary": {
            "blade_count": len(blades),
            "conflict_blade_count": len(conflict_blades),
            "near_boundary_blade_count": len(boundary_blades),
            "conflict_blades": conflict_blades,
            "near_boundary_blades": boundary_blades,
        },
        "maintenance_queue_top20": maintenance_queue[:20],
        "blades": blades,
    }
