"""Texture continuity checks under the shape-constraint field."""

from __future__ import annotations

from typing import Any

import numpy as np

from .shape import Mesh


def _shape_reason_set(shape_field: dict[str, Any], vertex: int) -> list[str]:
    return list(shape_field["vertices"][vertex]["reasons"])


def validate_continuity(
    mesh: Mesh,
    colors: np.ndarray,
    shape_field: dict[str, Any],
    params_payload: Any,
) -> dict[str, Any]:
    limits = params_payload.get("limits", {}) if isinstance(params_payload, dict) else {}
    if not isinstance(limits, dict):
        limits = {}
    base_tolerance = float(limits.get("continuity_base_tolerance", 0.22))
    gradient_floor = float(limits.get("gradient_floor", 0.0))
    thickness_min = float(limits.get("thickness_min", 0.01))

    continuity: list[dict[str, Any]] = []
    violating_vertices: set[int] = set()
    for edge_index, ((a_i, b_i), length) in enumerate(zip(mesh.edges, mesh.edge_lengths)):
        a, b = int(a_i), int(b_i)
        color_delta = float(
            np.linalg.norm(colors[a].astype(np.float64) - colors[b].astype(np.float64))
            / (np.sqrt(3.0) * 255.0)
        )
        gradient = color_delta / max(float(length), 1e-12)
        curvature_a = float(shape_field["vertices"][a]["curvature"])
        curvature_b = float(shape_field["vertices"][b]["curvature"])
        rate_a = float(shape_field["vertices"][a]["curvature_rate"])
        rate_b = float(shape_field["vertices"][b]["curvature_rate"])
        thickness_a = float(shape_field["vertices"][a]["thickness"])
        thickness_b = float(shape_field["vertices"][b]["thickness"])

        curvature_abs = max(abs(curvature_a), abs(curvature_b))
        rate_abs = max(rate_a, rate_b)
        thin = min(thickness_a, thickness_b)
        thickness_risk = max(0.0, thickness_min - thin) / max(thickness_min, 1e-9)
        shape_factor = 1.0 + 1.8 * curvature_abs + 0.9 * rate_abs + 2.0 * thickness_risk
        allowed_continuity = (
            base_tolerance * max(float(length), 0.05) / max(shape_factor, 1e-9)
        )
        allowed_gradient = allowed_continuity / max(float(length), 1e-12)
        reasons_a = _shape_reason_set(shape_field, a)
        reasons_b = _shape_reason_set(shape_field, b)
        severe_shape = any(
            reason
            in {
                "zero_thickness",
                "curvature_jump",
                "curvature_below_minimum",
                "curvature_above_maximum",
                "thickness_below_minimum",
                "constraint_value_out_of_interval",
            }
            for reason in reasons_a + reasons_b
        )
        color_exceeded = color_delta > allowed_continuity or gradient > max(
            allowed_gradient, gradient_floor
        )
        # "Only formula" and "only shape" remain distinguishable: an edge gets a
        # shape cause only when an endpoint carries an explicit constraint flag.
        shape_contribution = severe_shape

        if color_exceeded and shape_contribution:
            cause = "both"
        elif color_exceeded:
            cause = "formula_only"
        elif severe_shape:
            cause = "shape_only"
        else:
            continue

        violating_vertices.add(a)
        violating_vertices.add(b)
        continuity.append(
            {
                "edge": edge_index,
                "vertices": [a, b],
                "cause": cause,
                "color_delta": color_delta,
                "gradient": gradient,
                "allowed_continuity": allowed_continuity,
                "allowed_gradient": max(allowed_gradient, gradient_floor),
                "shape_factor": shape_factor,
                "curvature": [curvature_a, curvature_b],
                "curvature_rate": [rate_a, rate_b],
                "thickness": [thickness_a, thickness_b],
                "shape_reasons": [reasons_a, reasons_b],
            }
        )

    cause_counts = {"formula_only": 0, "shape_only": 0, "both": 0}
    for item in continuity:
        cause_counts[item["cause"]] += 1

    return {
        "schema": "glaze-continuity/v1",
        "continuity": continuity,
        "violating_vertex_indices": sorted(violating_vertices),
        "summary": {
            "edge_count": int(mesh.edges.shape[0]),
            "violation_count": len(continuity),
            "cause_counts": cause_counts,
            "formula_only_present": cause_counts["formula_only"] > 0,
            "shape_only_present": cause_counts["shape_only"] > 0,
            "base_tolerance": base_tolerance,
            "gradient_floor": gradient_floor,
        },
    }


def build_violation_report(
    mesh: Mesh,
    colors: np.ndarray,
    shape_field: dict[str, Any],
    params_payload: Any,
) -> dict[str, Any]:
    continuity = validate_continuity(mesh, colors, shape_field, params_payload)
    shape_indices = set(shape_field["summary"]["violating_vertex_indices"])
    continuity_indices = set(continuity["violating_vertex_indices"])
    return {
        "schema": "glaze-violations/v1",
        "shape_constraint_violations": shape_field["violations"],
        "shape_violating_vertex_indices": sorted(shape_indices),
        "continuity_violations": continuity["continuity"],
        "continuity_violating_vertex_indices": sorted(continuity_indices),
        "violating_vertex_indices": sorted(shape_indices | continuity_indices),
        "summary": {
            "shape_violation_count": len(shape_field["violations"]),
            "continuity_violation_count": len(continuity["continuity"]),
            "continuity_cause_counts": continuity["summary"]["cause_counts"],
            "formula_only_count": continuity["summary"]["cause_counts"]["formula_only"],
            "shape_only_count": continuity["summary"]["cause_counts"]["shape_only"],
            "both_count": continuity["summary"]["cause_counts"]["both"],
        },
    }

