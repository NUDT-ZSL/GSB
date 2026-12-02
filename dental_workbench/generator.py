from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .bspline import clamped_knots, greville_abscissae
from .model import EDGE_NAMES, BoundaryCurve, DentalModel, SurfacePatch


SAMPLE_SEED = 20261203
SAMPLE_CONTROL_COUNT = 11
SAMPLE_DEGREE = 3


def analytic_crown_height(x: float, y: float) -> float:
    """Smooth analytic crown used to place B-spline control points."""
    cusp = 1.72 * np.exp(-(((x - 1.05) / 0.27) ** 2 + ((y - 0.82) / 0.31) ** 2))
    secondary = 0.60 * np.exp(-(((x + 0.92) / 0.48) ** 2 + ((y + 0.72) / 0.55) ** 2))
    base = 0.42 - 0.045 * (x * x + y * y)
    texture = 0.072 * np.sin(1.27 * x + 0.31) * np.cos(0.91 * y - 0.18)
    return float(base + cusp + secondary + texture)


def analytic_neighbor_plane(y: float, z: float) -> tuple[float, float, float]:
    """The neighbour surface is an exact plane in the form x = f(y, z)."""
    z_contact = analytic_crown_height(3.0, 0.0)
    x = 3.0 - 0.082 * y - 0.061 * (z - z_contact)
    return float(x), float(y), float(z)


def neighbor_plane_data() -> dict[str, Any]:
    return {
        "kind": "plane",
        "point": [3.0, 0.0, analytic_crown_height(3.0, 0.0)],
        "normal": normalize_plane_normal(),
        "domain_y": [-3.35, 3.35],
        "domain_z": [-1.15, 2.25],
    }


def normalize_plane_normal() -> list[float]:
    # Parameterization: y=u, z=v, x=3 - 0.082*y - 0.061*(z-zc).
    du = np.array([-0.082, 1.0, 0.0])
    dv = np.array([-0.061, 0.0, 1.0])
    # This normal points toward the crown (negative x side).
    normal = -np.cross(du, dv)
    normal /= np.linalg.norm(normal)
    return normal.tolist()


def _boundary_from_grid(
    control_points: np.ndarray,
    edge: str,
    degree_u: int,
    degree_v: int,
    knot_u: np.ndarray,
    knot_v: np.ndarray,
) -> BoundaryCurve:
    if edge in {"u_min", "u_max"}:
        index = 0 if edge == "u_min" else control_points.shape[0] - 1
        cp = control_points[index, :, :].copy()
        return BoundaryCurve(edge=edge, degree=degree_v, knots=knot_v.copy(), control_points=cp)
    index = 0 if edge == "v_min" else control_points.shape[1] - 1
    cp = control_points[:, index, :].copy()
    return BoundaryCurve(edge=edge, degree=degree_u, knots=knot_u.copy(), control_points=cp)


def _make_patch(
    patch_id: str,
    x_bounds: tuple[float, float],
    y_bounds: tuple[float, float],
    *,
    degree: int,
    control_count: int,
) -> SurfacePatch:
    knot = clamped_knots(control_count, degree)
    greville = greville_abscissae(knot, degree)
    x0, x1 = x_bounds
    y0, y1 = y_bounds
    xs = x0 + greville * (x1 - x0)
    ys = y0 + greville * (y1 - y0)
    control_points = np.empty((control_count, control_count, 3), dtype=float)
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            control_points[i, j] = [x, y, analytic_crown_height(float(x), float(y))]
    boundaries = {
        edge: _boundary_from_grid(control_points, edge, degree, degree, knot, knot)
        for edge in EDGE_NAMES
    }
    return SurfacePatch(
        patch_id=patch_id,
        control_points=control_points,
        degree_u=degree,
        degree_v=degree,
        knot_u=knot.copy(),
        knot_v=knot.copy(),
        boundaries=boundaries,
        role="crown",
    )


def _make_neighbor_patch() -> SurfacePatch:
    degree = 1
    knot = np.array([0.0, 0.0, 1.0, 1.0], dtype=float)
    y0, y1 = -3.35, 3.35
    z0, z1 = -1.15, 2.25
    control_points = np.empty((2, 2, 3), dtype=float)
    for i, y in enumerate((y0, y1)):
        for j, z in enumerate((z0, z1)):
            control_points[i, j] = analytic_neighbor_plane(float(y), float(z))
    boundaries = {
        edge: _boundary_from_grid(control_points, edge, degree, degree, knot, knot)
        for edge in EDGE_NAMES
    }
    return SurfacePatch(
        patch_id="neighbor_tooth",
        control_points=control_points,
        degree_u=degree,
        degree_v=degree,
        knot_u=knot.copy(),
        knot_v=knot.copy(),
        boundaries=boundaries,
        role="neighbor",
        metadata={"geometry": neighbor_plane_data()},
    )


def _contact_records(patch: SurfacePatch, y_values: list[float]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for y in y_values:
        u, v = 1.0, (y + 3.0) / 3.0 if patch.patch_id.endswith("r0c2") else (y / 3.0)
        # Right-column patches use row-local y: r0 [0,1] <-> [-3,0],
        # r1 [0,1] <-> [0,3].
        if patch.patch_id.endswith("r1c2"):
            y0, y1 = 0.0, 3.0
            v = (y - y0) / (y1 - y0)
        else:
            y0, y1 = -3.0, 0.0
            v = (y - y0) / (y1 - y0)
        v = min(max(v, 0.0), 1.0)
        point = patch.evaluate(u, v)
        plane = neighbor_plane_data()
        normal = np.asarray(plane["normal"], dtype=float)
        point0 = np.asarray(plane["point"], dtype=float)
        gap = float(np.dot(point - point0, normal))
        records.append(
            {
                "u": float(u),
                "v": float(v),
                "xyz": point.tolist(),
                "true_gap": gap,
                "kind": "zero_contact" if abs(gap) <= 1.0e-6 else "contact",
            }
        )
    return records


def generate_model(seed: int = SAMPLE_SEED, scenario: str = "acceptance") -> DentalModel:
    rng = np.random.default_rng(seed)
    x_edges = [-3.0, -1.0, 1.0, 3.0]
    y_edges = [-3.0, 0.0, 3.0]
    patches: dict[str, SurfacePatch] = {}
    for row in range(2):
        for column in range(3):
            pid = f"crown_r{row}c{column}"
            patch = _make_patch(
                pid,
                (x_edges[column], x_edges[column + 1]),
                (y_edges[row], y_edges[row + 1]),
                degree=SAMPLE_DEGREE,
                control_count=SAMPLE_CONTROL_COUNT,
            )
            patches[pid] = patch

    neighbor = _make_neighbor_patch()
    patches[neighbor.patch_id] = neighbor

    for row in range(2):
        for column in range(3):
            pid = f"crown_r{row}c{column}"
            patch = patches[pid]
            if column > 0:
                patch.neighbors["u_min"] = f"crown_r{row}c{column - 1}"
            if column < 2:
                patch.neighbors["u_max"] = f"crown_r{row}c{column + 1}"
            if row > 0:
                patch.neighbors["v_min"] = f"crown_r{row - 1}c{column}"
            if row < 1:
                patch.neighbors["v_max"] = f"crown_r{row + 1}c{column}"
            if column == 2:
                patch.contact_neighbor_id = "neighbor_tooth"
                patch.neighbors["u_max"] = "neighbor_tooth"
                contact_y = [-1.6, -0.8, 0.0, 0.35, 1.2]
                if row == 0:
                    contact_y = [-1.6, -0.75, 0.0]
                if row == 1:
                    contact_y = [0.0, 0.45, 1.2]
                patch.contact_points = _contact_records(patch, contact_y)
                patch.metadata["contact_gap_truth"] = "signed distance to exact neighbor plane"
            patch.metadata["high_curvature_points"] = []
            if pid == "crown_r1c2":
                patch.metadata["high_curvature_points"] = [
                    {
                        "u": (1.05 - 1.0) / 2.0,
                        "v": (0.82 - 0.0) / 3.0,
                        "kind": "occlusal_cusp",
                    }
                ]
            if pid == "crown_r0c1":
                patch.metadata["high_curvature_points"] = [
                    {
                        "u": (-0.92 + 1.0) / 2.0,
                        "v": (-0.72 + 3.0) / 3.0,
                        "kind": "secondary_cusp",
                    }
                ]

    curvature_truth = []
    for patch in sorted(patches.values(), key=lambda item: item.patch_id):
        for location in patch.metadata.get("high_curvature_points", []):
            u, v = float(location["u"]), float(location["v"])
            k1, k2, k_min, k_max, direction_max, direction_min = patch.curvature(u, v)
            curvature_truth.append(
                {
                    "patch_id": patch.patch_id,
                    "u": u,
                    "v": v,
                    "kind": location.get("kind"),
                    "k1": k1,
                    "k2": k2,
                    "k_min": k_min,
                    "k_max": k_max,
                    "direction_max": direction_max.tolist(),
                    "direction_min": direction_min.tolist(),
                }
            )

    # Keep the deterministic/noise stream in the file contract. The jitter is
    # fixed and tiny, and only influences metadata, not geometry ordering.
    deterministic_jitter = float(rng.normal(0.0, 1.0e-12))
    model = DentalModel(
        seed=int(seed),
        scenario=scenario,
        patches=patches,
        metadata={
            "generator": "dental_workbench.generator",
            "layout": {"x_edges": x_edges, "y_edges": y_edges},
            "acceptance_features": {
                "large_curvature_cusp": [1.05, 0.82],
                "zero_gap_point": [3.0, 0.0, analytic_crown_height(3.0, 0.0)],
                "negative_gap_side": "y > 0 along crown right boundary",
            },
            "deterministic_jitter": deterministic_jitter,
            "contact_truth": neighbor_plane_data(),
            "curvature_truth": {
                "method": "exact tensor-product B-spline derivatives through second order",
                "samples": curvature_truth,
            },
        },
    )
    return model


def model_to_document(model: DentalModel) -> dict[str, Any]:
    return {
        "format": "dental-workbench-v1",
        "seed": model.seed,
        "scenario": model.scenario,
        "metadata": model.metadata,
        "patches": [model.patches[pid].to_dict() for pid in sorted(model.patches, key=_patch_sort_key)],
    }


def _patch_sort_key(pid: str) -> tuple[int, str]:
    if pid.startswith("crown_r"):
        try:
            body = pid[len("crown_r") :]
            row_text, column_text = body.split("c")
            return (0, f"{int(row_text):02d}{int(column_text):02d}")
        except ValueError:
            return (0, pid)
    return (1, pid)


def write_sample(path: str | Path, seed: int = SAMPLE_SEED, scenario: str = "acceptance") -> Path:
    model = generate_model(seed=seed, scenario=scenario)
    document = model_to_document(model)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
    destination.write_text(text + "\n", encoding="utf-8")
    return destination


def analytic_principal_curvature(x: float, y: float) -> tuple[float, float]:
    """Large-scale analytic curvature reference for the generator acceptance."""
    eps = 1.0e-4
    z = analytic_crown_height(x, y)
    zx = (analytic_crown_height(x + eps, y) - analytic_crown_height(x - eps, y)) / (2 * eps)
    zy = (analytic_crown_height(x, y + eps) - analytic_crown_height(x, y - eps)) / (2 * eps)
    zxx = (analytic_crown_height(x + eps, y) - 2 * z + analytic_crown_height(x - eps, y)) / eps**2
    zyy = (analytic_crown_height(x, y + eps) - 2 * z + analytic_crown_height(x, y - eps)) / eps**2
    zxy = (
        analytic_crown_height(x + eps, y + eps)
        - analytic_crown_height(x + eps, y - eps)
        - analytic_crown_height(x - eps, y + eps)
        + analytic_crown_height(x - eps, y - eps)
    ) / (4 * eps**2)
    e = 1.0 + zx * zx
    f = zx * zy
    g = 1.0 + zy * zy
    denominator = math.sqrt(1.0 + zx * zx + zy * zy)
    l = zxx / denominator
    m = zxy / denominator
    n = zyy / denominator
    trace = (e * n - 2 * f * m + g * l) / (2 * (e * g - f * f))
    gaussian = (l * n - m * m) / (e * g - f * f)
    offset = math.sqrt(max(trace * trace - gaussian, 0.0))
    return trace - offset, trace + offset
