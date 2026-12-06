"""Stable candidate consistency ranking."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .condition import build_condition
from .errors import BusinessError, E_INPUT_FILE
from .generation import generate_surface
from .io_utils import load_json, path_from_manifest, write_json
from .shape import load_mesh
from .validation import build_violation_report


def _color_histogram(colors: np.ndarray, bins: int = 8) -> np.ndarray:
    clipped = np.clip(colors, 0, 255)
    indices = np.minimum((clipped * bins) // 256, bins - 1)
    flat = (indices[:, 0] * bins + indices[:, 1]) * bins + indices[:, 2]
    histogram = np.bincount(flat, minlength=bins**3).astype(np.float64)
    return histogram / max(float(np.sum(histogram)), 1.0)


def _gradient_histogram(
    mesh: Any,
    colors: np.ndarray,
    shape_field: dict[str, Any],
    bins: int = 16,
) -> np.ndarray:
    if mesh.edges.size == 0:
        return np.zeros(bins, dtype=np.float64)
    delta = np.linalg.norm(
        colors[mesh.edges[:, 0]].astype(np.float64)
        - colors[mesh.edges[:, 1]].astype(np.float64),
        axis=1,
    ) / (np.sqrt(3.0) * 255.0)
    gradient = delta / np.maximum(mesh.edge_lengths, 1e-9)
    curvature = np.asarray(
        [float(item["curvature"]) for item in shape_field["vertices"]],
        dtype=np.float64,
    )
    rate = np.asarray(
        [float(item["curvature_rate"]) for item in shape_field["vertices"]],
        dtype=np.float64,
    )
    weights = (
        1.0
        + np.abs(curvature[mesh.edges[:, 0]])
        + np.abs(curvature[mesh.edges[:, 1]])
        + 0.5 * np.maximum(rate[mesh.edges[:, 0]], rate[mesh.edges[:, 1]])
    )
    weighted = gradient * weights
    upper = max(float(np.max(weighted)), 1e-9)
    index = np.minimum((weighted / upper * bins).astype(np.int64), bins - 1)
    histogram = np.bincount(index, weights=weights, minlength=bins).astype(np.float64)
    return histogram / max(float(np.sum(histogram)), 1.0)


def _l1_half_distance(left: np.ndarray, right: np.ndarray) -> float:
    return float(0.5 * np.sum(np.abs(left - right)))


def _descriptor(result: dict[str, Any], mesh: Any) -> dict[str, Any]:
    return {
        "color_histogram": _color_histogram(result["colors"]),
        "gradient_histogram": _gradient_histogram(
            mesh, result["colors"], result["shape_field"]
        ),
        "colors": result["colors"],
        "result": result,
    }


def rank_candidates(manifest_path: str | Path) -> dict[str, Any]:
    manifest_path = Path(manifest_path)
    manifest = load_json(manifest_path)
    base_dir = manifest_path.parent
    seed = int(manifest.get("seed", 20261207))
    steps = int(manifest.get("steps", 12))
    histogram_weight = float(manifest.get("histogram_weight", 0.55))
    gradient_weight = float(manifest.get("gradient_weight", 0.45))
    low_threshold = float(manifest.get("low_score_threshold", 0.72))
    candidates = manifest.get("candidates", [])
    if not candidates:
        raise BusinessError(E_INPUT_FILE, "Manifest contains no candidates")

    entries: list[dict[str, Any]] = []
    for index, candidate in enumerate(candidates):
        candidate_id = str(candidate.get("id", f"candidate_{index + 1}"))
        generation_order = int(candidate.get("generation_order", index + 1))
        formula_path = path_from_manifest(base_dir, candidate["formula"])
        curve_path = path_from_manifest(base_dir, candidate["curve"])
        mesh_path = path_from_manifest(base_dir, candidate["mesh"])
        params_path = path_from_manifest(base_dir, candidate["params"])
        condition = build_condition(formula_path, curve_path)
        mesh = load_mesh(mesh_path)
        params_payload = load_json(params_path)
        result = generate_surface(condition, mesh, params_payload, seed, steps)
        violations = build_violation_report(
            mesh, result["colors"], result["shape_field"], params_payload
        )
        descriptor = _descriptor(result, mesh)
        entries.append(
            {
                "id": candidate_id,
                "generation_order": generation_order,
                "paths": {
                    "formula": str(formula_path),
                    "curve": str(curve_path),
                    "mesh": str(mesh_path),
                    "params": str(params_path),
                },
                "mesh": mesh,
                "condition": condition,
                "result": result,
                "violations": violations,
                "descriptor": descriptor,
            }
        )

    count = len(entries)
    score_matrix = np.zeros((count, count), dtype=np.float64)
    pair_records: list[dict[str, Any]] = []
    for left in range(count):
        for right in range(left + 1, count):
            hist_distance = _l1_half_distance(
                entries[left]["descriptor"]["color_histogram"],
                entries[right]["descriptor"]["color_histogram"],
            )
            gradient_distance = _l1_half_distance(
                entries[left]["descriptor"]["gradient_histogram"],
                entries[right]["descriptor"]["gradient_histogram"],
            )
            raw_score = 1.0 - (
                histogram_weight * hist_distance + gradient_weight * gradient_distance
            )
            score = round(float(np.clip(raw_score, 0.0, 1.0)), 6)
            score_matrix[left, right] = score
            score_matrix[right, left] = score
            pair_records.append(
                {
                    "left": entries[left]["id"],
                    "right": entries[right]["id"],
                    "score": score,
                    "histogram_distance": round(hist_distance, 9),
                    "gradient_distance": round(gradient_distance, 9),
                }
            )
    for index in range(count):
        score_matrix[index, index] = 1.0

    ranked: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        if count == 1:
            score = 1.0
            component_hist = 0.0
            component_gradient = 0.0
            worst_pair = None
        else:
            peers = np.delete(score_matrix[index], index)
            score = round(float(np.mean(peers)), 6)
            pair_for_entry = [
                record
                for record in pair_records
                if record["left"] == entry["id"] or record["right"] == entry["id"]
            ]
            component_hist = round(
                float(np.mean([item["histogram_distance"] for item in pair_for_entry])),
                9,
            )
            component_gradient = round(
                float(np.mean([item["gradient_distance"] for item in pair_for_entry])),
                9,
            )
            worst_pair = min(pair_for_entry, key=lambda item: item["score"])
        degraded = score < low_threshold
        explanation = None
        if degraded:
            explanation = {
                "grade": "degraded",
                "threshold": low_threshold,
                "reason": "consistency score is below the accepted trial threshold",
                "worst_pair": worst_pair,
            }
        else:
            explanation = {
                "grade": "accepted",
                "threshold": low_threshold,
                "reason": "consistency score meets the accepted trial threshold",
            }
        ranked.append(
            {
                "id": entry["id"],
                "generation_order": entry["generation_order"],
                "score": score,
                "components": {
                    "color_histogram_distance": component_hist,
                    "curvature_weighted_gradient_distance": component_gradient,
                    "color_histogram_similarity": round(1.0 - component_hist, 9),
                    "curvature_weighted_gradient_similarity": round(
                        1.0 - component_gradient, 9
                    ),
                },
                "degraded": degraded,
                "degradation": explanation,
                "violation_summary": entry["violations"]["summary"],
                "palette_interval": entry["result"]["palette_interval"],
            }
        )

    ranked.sort(key=lambda item: (-item["score"], item["generation_order"], item["id"]))
    return {
        "schema": "glaze-ranking/v1",
        "seed": seed,
        "steps": steps,
        "weights": {
            "color_histogram": histogram_weight,
            "curvature_weighted_gradient": gradient_weight,
        },
        "low_score_threshold": low_threshold,
        "tie_break": "generation_order_then_id",
        "candidate_count": count,
        "pairwise": pair_records,
        "ranking": ranked,
    }


def write_ranking(manifest_path: str | Path, out_path: str | Path) -> dict[str, Any]:
    ranking = rank_candidates(manifest_path)
    write_json(out_path, ranking)
    return ranking

