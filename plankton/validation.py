"""Ground-truth validation of reconstruction, body length and counting."""

from __future__ import annotations

import json
import os

import numpy as np


def load_ground_truth(sequence_dir: str) -> dict:
    with open(os.path.join(sequence_dir, "ground_truth.json"), encoding="utf-8") as fh:
        return json.load(fh)


def validate_against_ground_truth(sequence_dir: str, report: dict) -> dict:
    gt = load_ground_truth(sequence_dir)
    individuals = report["individuals"]
    truths = gt["individuals"]

    pred_centres = np.asarray([ind["position_mm"] for ind in individuals]) if individuals else np.empty((0, 3))
    true_centres = np.asarray([ind["centre_mm"] for ind in truths])

    # Greedy nearest-neighbour one-to-one assignment by 3D distance.
    assignments = []
    used_truth = set()
    for pred_idx, centre in enumerate(pred_centres):
        if true_centres.shape[0] == 0:
            break
        distances = np.linalg.norm(true_centres - centre, axis=1)
        order = np.argsort(distances)
        chosen = next((int(j) for j in order if j not in used_truth), None)
        if chosen is None:
            continue
        used_truth.add(chosen)
        truth = truths[chosen]
        assignments.append(
            {
                "predicted_individual_id": individuals[pred_idx]["individual_id"],
                "ground_truth_id": truth["id"],
                "position_error_mm": float(distances[chosen]),
                "body_length_predicted_mm": individuals[pred_idx]["body_length_mm"],
                "body_length_truth_mm": truth["body_length_mm"],
                "body_length_error_mm": float(
                    individuals[pred_idx]["body_length_mm"] - truth["body_length_mm"]
                ),
                "body_length_relative_error": float(
                    abs(individuals[pred_idx]["body_length_mm"] - truth["body_length_mm"])
                    / truth["body_length_mm"]
                ),
            }
        )

    missed = [t["id"] for t in truths if t["id"] not in used_truth]
    false_detections = max(0, len(individuals) - len(assignments))
    position_errors = np.asarray([a["position_error_mm"] for a in assignments])
    length_errors = np.asarray([a["body_length_error_mm"] for a in assignments])
    relative_errors = np.asarray([a["body_length_relative_error"] for a in assignments])

    # Degradation branch checks driven by scenario design.
    scenario_checks = _scenario_degradation_checks(gt["scenario"], report)

    return {
        "scenario": gt["scenario"],
        "count_truth": len(truths),
        "count_reconstructed": len(individuals),
        "count_correct": len(assignments),
        "count_missed": len(missed),
        "false_detections": false_detections,
        "missed_ground_truth_ids": missed,
        "position_error_mm": {
            "mean": float(position_errors.mean()) if position_errors.size else None,
            "median": float(np.median(position_errors)) if position_errors.size else None,
            "max": float(position_errors.max()) if position_errors.size else None,
        },
        "body_length_error_mm": {
            "mean_abs": float(np.abs(length_errors).mean()) if length_errors.size else None,
            "median_abs": float(np.median(np.abs(length_errors))) if length_errors.size else None,
            "max_abs": float(np.abs(length_errors).max()) if length_errors.size else None,
        },
        "body_length_relative_error": {
            "mean": float(relative_errors.mean()) if relative_errors.size else None,
            "median": float(np.median(relative_errors)) if relative_errors.size else None,
        },
        "per_individual": assignments,
        "scenario_degradation_checks": scenario_checks,
    }


def _scenario_degradation_checks(scenario: str, report: dict) -> dict:
    categories = report["degradation"]["category_counts"]
    checks = {
        "scenario": scenario,
        "degraded_points_excluded_from_count": report["degradation"][
            "excluded_from_individual_statistics"
        ],
        "observed_categories": categories,
    }
    if scenario == "weak_texture":
        checks["expects"] = ["weak_texture", "matching_insufficient|pose_unreliable|triangulation_rejected"]
        checks["weak_texture_flag_present"] = categories.get("weak_texture", 0) > 0
        checks["failure_branch_exercised"] = any(
            categories.get(key, 0) > 0
            for key in ("matching_insufficient", "pose_unreliable", "triangulation_rejected")
        )
    elif scenario == "overlap":
        checks["expects"] = ["overlap_events record 3D separation basis"]
        checks["overlap_events_recorded"] = len(report["overlap_events"])
        checks["overlap_separation_basis_present"] = all(
            bool(ev["basis"]) for ev in report["overlap_events"]
        )
    else:
        checks["expects"] = ["clean run; no required degradation"]
    return checks
