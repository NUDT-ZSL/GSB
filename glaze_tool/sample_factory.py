"""Reproducible sample fixture factory for the offline glaze workflow."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import write_json

SEED = 20261207
STEPS = 12


def _grid_mesh(
    name: str,
    columns: int = 5,
    rows: int = 5,
    x_extent: float = 1.1,
    y_extent: float = 1.0,
    shape: str = "bowl",
    spike_center: bool = False,
) -> dict[str, Any]:
    xs = np.linspace(-x_extent, x_extent, columns)
    ys = np.linspace(-y_extent, y_extent, rows)
    vertices: list[list[float]] = []
    for y in ys:
        for x in xs:
            if shape == "bowl":
                z = 0.22 * (x * x + y * y) + 0.055 * np.sin(1.7 * x) * np.cos(1.2 * y)
            elif shape == "tray":
                z = 0.10 * (x * x - y * y) + 0.035 * np.cos(1.5 * x + 0.6 * y)
            else:
                z = 0.16 * np.abs(x) + 0.12 * np.cos(1.1 * y) + 0.04 * x * y
            vertices.append([float(x), float(y), float(z)])
    if spike_center:
        center_row = rows // 2
        center_col = columns // 2
        vertices[center_row * columns + center_col][2] += 0.42

    faces: list[list[int]] = []
    for row in range(rows - 1):
        for column in range(columns - 1):
            top_left = row * columns + column
            top_right = top_left + 1
            bottom_left = top_left + columns
            bottom_right = bottom_left + 1
            faces.append([top_left, top_right, bottom_left])
            faces.append([top_right, bottom_right, bottom_left])
    return {"name": name, "vertices": vertices, "faces": faces}


def _params_for_mesh(
    mesh: dict[str, Any],
    name: str,
    defect: bool,
    curvature_scale: float = 1.0,
) -> dict[str, Any]:
    vertices = np.asarray(mesh["vertices"], dtype=np.float64)
    columns = int(np.unique(np.round(vertices[:, 0], 12)).size)
    x = vertices[:, 0]
    y = vertices[:, 1]
    curvature = curvature_scale * (
        0.36 + 0.11 * x * x + 0.08 * y * y + 0.035 * np.sin(2.0 * x + 1.0 * y)
    )
    thickness = 0.24 + 0.035 * np.cos(0.9 * x) + 0.025 * np.sin(1.3 * y)

    if defect:
        center = (vertices.shape[0] // 2)
        curvature[center] = 3.35
        thickness[center - columns] = 0.0
        thickness[center + columns] = 0.008

    params: dict[str, Any] = {
        "name": name,
        "curvature": np.round(curvature, 9).tolist(),
        "thickness": np.round(thickness, 9).tolist(),
        "limits": {
            "curvature_rate_limit": 2.5,
            "thickness_min": 0.02,
            "thickness_max": 0.60,
            "curvature_max": 3.0,
            "constraint_value_max": 4.0,
            "continuity_base_tolerance": 0.15,
        },
    }
    return params


def _formula(
    identifier: str,
    sio2: float,
    al2o3: float,
    fe2o3: float,
    cao: float,
    mgo: float,
    k2o: float,
    na2o: float,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "notes": "reproducible sample formula, mass parts",
        "oxides": {
            "SiO2": sio2,
            "Al2O3": al2o3,
            "Fe2O3": fe2o3,
            "CaO": cao,
            "MgO": mgo,
            "K2O": k2o,
            "Na2O": na2o,
        },
    }


def _curve(
    identifier: str,
    temperatures: list[float],
    target_samples: int = 25,
) -> dict[str, Any]:
    times = [0.0, 120.0, 300.0, 600.0, 840.0, 1100.0]
    return {
        "id": identifier,
        "time_unit": "min",
        "temperature_unit": "degC",
        "target_samples": target_samples,
        "points": [
            {"time": time, "temperature": temperature}
            for time, temperature in zip(times, temperatures)
        ],
    }


def create_samples(root: str | Path, force: bool = False) -> dict[str, Any]:
    root = Path(root)
    if root.exists() and force:
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    directories = {
        name: root / name
        for name in ("formulas", "curves", "meshes", "shapes", "truth", "invalid")
    }
    for directory in directories.values():
        directory.mkdir(parents=True, exist_ok=True)

    formulas = {
        "glaze_a.json": _formula("trial-A", 58.0, 14.0, 4.2, 8.5, 3.2, 4.8, 3.0),
        "glaze_b.json": _formula("trial-B", 61.5, 12.0, 6.4, 7.4, 2.6, 4.1, 2.7),
        "glaze_c.json": _formula("trial-C", 55.0, 16.0, 2.9, 9.3, 3.8, 5.2, 3.4),
        "glaze_a_fe_plus.json": _formula("trial-A-edit", 58.0, 14.0, 5.2, 8.5, 3.2, 4.8, 3.0),
    }
    for filename, payload in formulas.items():
        write_json(directories["formulas"] / filename, payload)

    curves = {
        "curve_a.json": _curve("curve-A", [20.0, 980.0, 1180.0, 1240.0, 1020.0, 60.0]),
        "curve_b.json": _curve("curve-B", [20.0, 940.0, 1150.0, 1210.0, 980.0, 55.0]),
        "curve_c.json": _curve("curve-C", [22.0, 1010.0, 1200.0, 1260.0, 1050.0, 65.0]),
        "curve_a_hold_plus.json": _curve(
            "curve-A-edit", [20.0, 980.0, 1180.0, 1215.0, 1020.0, 60.0]
        ),
    }
    for filename, payload in curves.items():
        write_json(directories["curves"] / filename, payload)

    meshes = {
        "bowl_a.json": _grid_mesh(
            "bowl-A-defect",
            columns=5,
            rows=5,
            shape="bowl",
            spike_center=True,
        ),
        "bowl_b.json": _grid_mesh(
            "bowl-B-smooth", columns=6, rows=4, shape="tray"
        ),
        "bowl_c.json": _grid_mesh(
            "bowl-C-ridge", columns=5, rows=5, shape="ridge", x_extent=1.0
        ),
    }
    for filename, payload in meshes.items():
        write_json(directories["meshes"] / filename, payload)

    shapes = {
        "bowl_a_params.json": _params_for_mesh(meshes["bowl_a.json"], "bowl-A-defect", True),
        "bowl_b_params.json": _params_for_mesh(meshes["bowl_b.json"], "bowl-B-smooth", False, 0.9),
        "bowl_c_params.json": _params_for_mesh(meshes["bowl_c.json"], "bowl-C-ridge", False, 1.1),
    }
    for filename, payload in shapes.items():
        write_json(directories["shapes"] / filename, payload)

    invalid_formula = {
        "id": "invalid-zero-iron",
        "oxides": {"SiO2": 58.0, "Al2O3": 14.0, "Fe2O3": 0.0},
    }
    invalid_curve = {
        "id": "invalid-backtracking",
        "target_samples": 10,
        "points": [
            {"time": 0.0, "temperature": 20.0},
            {"time": 300.0, "temperature": 1100.0},
            {"time": 240.0, "temperature": 1200.0},
        ],
    }
    write_json(directories["invalid"] / "formula_zero.json", invalid_formula)
    write_json(directories["invalid"] / "curve_backtrack.json", invalid_curve)

    manifest = {
        "name": "glaze-trials-fixed-seed",
        "seed": SEED,
        "steps": STEPS,
        "low_score_threshold": 0.77,
        "histogram_weight": 0.55,
        "gradient_weight": 0.45,
        "candidates": [
            {
                "id": "trial-A",
                "generation_order": 1,
                "formula": "formulas/glaze_a.json",
                "curve": "curves/curve_a.json",
                "mesh": "meshes/bowl_a.json",
                "params": "shapes/bowl_a_params.json",
            },
            {
                "id": "trial-B",
                "generation_order": 2,
                "formula": "formulas/glaze_b.json",
                "curve": "curves/curve_b.json",
                "mesh": "meshes/bowl_b.json",
                "params": "shapes/bowl_b_params.json",
            },
            {
                "id": "trial-C",
                "generation_order": 3,
                "formula": "formulas/glaze_c.json",
                "curve": "curves/curve_c.json",
                "mesh": "meshes/bowl_c.json",
                "params": "shapes/bowl_c_params.json",
            },
        ],
        "partial_edit_examples": {
            "formula_base": "formulas/glaze_a.json",
            "formula_edited": "formulas/glaze_a_fe_plus.json",
            "curve_base": "curves/curve_a.json",
            "curve_edited": "curves/curve_a_hold_plus.json",
            "mesh": "meshes/bowl_a.json",
            "params": "shapes/bowl_a_params.json",
        },
    }
    write_json(root / "manifest.json", manifest)

    formula_truth: dict[str, Any] = {
        "schema": "glaze-formula-truth/v1",
        "mapping": "embedded-oxide-pigment-v1",
        "seed": SEED,
        "steps": STEPS,
        "candidates": {},
    }
    for candidate in manifest["candidates"]:
        from .condition import build_condition
        from .truth import truth_summary

        condition = build_condition(
            root / candidate["formula"], root / candidate["curve"]
        )
        formula_truth["candidates"][candidate["id"]] = {
            "condition_source": {
                "formula": candidate["formula"],
                "curve": candidate["curve"],
            },
            **truth_summary(
                np.asarray(condition["composition_values"], dtype=np.float64),
                np.asarray(condition["temperature_values"], dtype=np.float64),
                condition["oxide_order"],
            ),
        }
    write_json(directories["truth"] / "formula_truth.json", formula_truth)

    # The truth set is intentionally small and inspection-friendly. Additional
    # constraint flags are allowed, but these injected defects must be present.
    defect_center = (5 * 5) // 2
    shape_truth = {
        "schema": "glaze-shape-truth/v1",
        "meshes": {
            "meshes/bowl_a.json": {
                "params": "shapes/bowl_a_params.json",
                "must_violate": [defect_center - 5, defect_center],
                "must_pass": [0],
                "notes": "zero thickness and supplied curvature jump must be flagged",
            },
            "meshes/bowl_b.json": {
                "params": "shapes/bowl_b_params.json",
                "must_violate": [],
                "must_pass": [0, 5, 10, 15, 20],
            },
            "meshes/bowl_c.json": {
                "params": "shapes/bowl_c_params.json",
                "must_violate": [],
                "must_pass": [0, 6, 12, 18, 24],
            },
        },
    }
    write_json(directories["truth"] / "shape_truth.json", shape_truth)
    return {
        "root": str(root),
        "manifest": str(root / "manifest.json"),
        "seed": SEED,
        "steps": STEPS,
        "candidate_count": len(manifest["candidates"]),
    }

