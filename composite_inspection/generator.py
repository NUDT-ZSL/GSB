from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import (
    directory_fingerprint,
    load_json,
    project_root,
    save_npz_deterministic,
    write_json,
)
from .surface import BezierSurface, regular_sample_grid


def _sample_base_face(uv: np.ndarray, config: dict[str, Any]) -> str:
    macro_u = int(config["sampling_grid"]["macro_u_cells"])
    macro_v = int(config["sampling_grid"]["macro_v_cells"])
    u = float(np.clip(uv[0], 0.0, np.nextafter(1.0, 0.0)))
    v = float(np.clip(uv[1], 0.0, np.nextafter(1.0, 0.0)))
    col = min(int(np.floor(u * macro_u)), macro_u - 1)
    row = min(int(np.floor(v * macro_v)), macro_v - 1)
    s = (u - col / macro_u) * macro_u
    t = (v - row / macro_v) * macro_v
    orientation = "T1" if s + 1e-12 < t else "T0"
    return f"BF-J{row:02d}-I{col:02d}-{orientation}"


def _flat_to_uv(flat: np.ndarray, mapping: dict[str, Any]) -> np.ndarray:
    x = (float(flat[0]) - float(mapping["flat_x_min_mm"])) / (
        float(mapping["flat_x_max_mm"]) - float(mapping["flat_x_min_mm"])
    )
    y = (float(flat[1]) - float(mapping["flat_y_min_mm"])) / (
        float(mapping["flat_y_max_mm"]) - float(mapping["flat_y_min_mm"])
    )
    return np.array([x, y], dtype=np.float64)


def _bilinear(grid: np.ndarray, x: np.ndarray, y: np.ndarray, x_axis: np.ndarray, y_axis: np.ndarray) -> np.ndarray:
    x_clip = np.clip(x, x_axis[0], x_axis[-1])
    y_clip = np.clip(y, y_axis[0], y_axis[-1])
    fi = (x_clip - x_axis[0]) / (x_axis[1] - x_axis[0])
    fj = (y_clip - y_axis[0]) / (y_axis[1] - y_axis[0])
    i0 = np.clip(np.floor(fi).astype(int), 0, len(x_axis) - 2)
    j0 = np.clip(np.floor(fj).astype(int), 0, len(y_axis) - 2)
    tx = fi - i0
    ty = fj - j0
    return (
        grid[j0, i0] * (1.0 - tx) * (1.0 - ty)
        + grid[j0, i0 + 1] * tx * (1.0 - ty)
        + grid[j0 + 1, i0] * (1.0 - tx) * ty
        + grid[j0 + 1, i0 + 1] * tx * ty
    )


def _make_patterns(config: dict[str, Any]) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    grid_cfg = config["pattern_grid"]
    nx = int(grid_cfg["flat_x_samples"])
    ny = int(grid_cfg["flat_y_samples"])
    x = np.linspace(float(grid_cfg["flat_x_min_mm"]), float(grid_cfg["flat_x_max_mm"]), nx)
    y = np.linspace(float(grid_cfg["flat_y_min_mm"]), float(grid_cfg["flat_y_max_mm"]), ny)
    xx, yy = np.meshgrid(x, y)
    xn = xx / 70.0
    yn = yy / 45.0
    seed = int(config["seed"])

    common = (
        0.020 * np.sin(2.1 * np.pi * xn + 0.7 * np.pi * yn + 0.31)
        + 0.014 * np.cos(1.3 * np.pi * xn - 2.4 * np.pi * yn - 0.55)
        + 0.007 * np.sin(4.2 * np.pi * xn + 1.7 * np.pi * yn + 1.1)
    )
    layers = config["stack"]["layers"]
    patterns: dict[str, np.ndarray] = {}
    for layer in layers:
        layer_id = str(layer["layer_id"])
        index = int(layer["layer_index"])
        rng = np.random.default_rng(seed + 7919 * (index + 1))
        phase = float(rng.uniform(0.0, 2.0 * np.pi))
        perturb = 0.0045 * np.sin(
            3.7 * np.pi * xn - 2.2 * np.pi * yn + phase
        ) + 0.0025 * np.cos(5.4 * np.pi * xn + 3.1 * np.pi * yn - 0.5 * phase)
        field = common + perturb

        for marker in config.get("damage_markers", []):
            if marker.get("layer_id") == layer_id and marker.get("ground_truth_depression_mm", 0.0):
                center = np.asarray(marker["flat_xy_mm"], dtype=np.float64)
                radius = max(1.0, float(marker.get("influence_radius_mm", 7.0)) * 0.42)
                distance = np.hypot(xx - center[0], yy - center[1])
                field -= float(marker["ground_truth_depression_mm"]) * np.exp(-(distance / radius) ** 2)
        patterns[layer_id] = field

    # Deliberate continuity breaks. Their target amplitudes are the marker truth values.
    jumps = [
        ("D01", "L03", +0.34, 7.5),
        ("D01", "L04", +0.34, 7.5),
        ("D01", "L05", +0.34, 7.5),
        ("D02", "L01", +0.30, 6.8),
        ("D03", "L05", -0.32, 6.5),
        ("D04", "L05", +0.28, 6.0),
    ]
    marker_by_id = {str(item["marker_id"]): item for item in config.get("damage_markers", [])}
    for marker_id, layer_id, amplitude, radius in jumps:
        center = np.asarray(marker_by_id[marker_id]["flat_xy_mm"], dtype=np.float64)
        distance = np.hypot(xx - center[0], yy - center[1])
        side_band = distance <= radius
        side_band &= np.abs(xx - center[0]) >= 0.8
        patterns[layer_id] = patterns[layer_id] + amplitude * side_band
    return patterns, x, y


def _accepted_boundary_seed() -> list[dict[str, Any]]:
    seed_data = load_json(project_root() / "assets" / "boundaries_seed.json")
    return copy.deepcopy(seed_data["accepted"])


def _rejected_boundaries() -> list[dict[str, Any]]:
    t = np.linspace(0.0, 1.0, 25)
    b06 = np.column_stack([0.12 + 0.76 * t, 0.12 + 0.74 * t + 0.04 * np.sin(np.pi * t)])
    b06[0] = [0.12, 0.12]
    b06[-1] = [0.88, 0.86]
    b07 = np.asarray(
        [
            [0.40, 0.40],
            [0.62, 0.62],
            [0.62, 0.40],
            [0.40, 0.62],
            [0.40, 0.40],
        ],
        dtype=np.float64,
    )
    s = np.linspace(0.0, 1.0, 21)
    b08 = np.column_stack([0.56 + 0.30 * s, 0.55 + 0.493 * s**2])
    return [
        {"curve_id": "B06", "layer_id": "L02", "declared_closed": True, "points_uv": b06.tolist()},
        {"curve_id": "B07", "layer_id": "L03", "declared_closed": True, "points_uv": b07.tolist()},
        {"curve_id": "B08", "layer_id": "L04", "declared_closed": False, "points_uv": b08.tolist()},
    ]


def _pattern_at(
    layer_id: str,
    uv: np.ndarray,
    patterns: dict[str, np.ndarray],
    x: np.ndarray,
    y: np.ndarray,
    mapping: dict[str, Any],
) -> float:
    flat_x = float(mapping["flat_x_min_mm"]) + (float(uv[0]) * (
        float(mapping["flat_x_max_mm"]) - float(mapping["flat_x_min_mm"])
    ))
    flat_y = float(mapping["flat_y_min_mm"]) + (float(uv[1]) * (
        float(mapping["flat_y_max_mm"]) - float(mapping["flat_y_min_mm"])
    ))
    return float(_bilinear(patterns[layer_id], flat_x, flat_y, x, y))


def generate_sample(sample_dir: str | Path | None = None, seed_override: int | None = None) -> dict[str, Any]:
    root = project_root()
    target = Path(sample_dir) if sample_dir else root / "samples" / "composite"
    target.mkdir(parents=True, exist_ok=True)
    config = load_json(root / "assets" / "sample_config.json")
    if seed_override is not None:
        config["seed"] = int(seed_override)
    config["damage_markers"] = copy.deepcopy(config.get("damage_markers", []))
    config["flatten_mapping"].setdefault("u_min", 0.0)
    config["flatten_mapping"].setdefault("u_max", 1.0)
    config["flatten_mapping"].setdefault("v_min", 0.0)
    config["flatten_mapping"].setdefault("v_max", 1.0)

    surface = BezierSurface.from_config(config)
    synthetic_truth = regular_sample_grid(config)
    patterns, flat_x, flat_y = _make_patterns(config)
    accepted = _accepted_boundary_seed()
    rejected = _rejected_boundaries()
    boundaries = {
        "schema": "gsb-boundary-input/v1",
        "seed": int(config["seed"]),
        "curves": accepted + rejected,
    }

    damage_markers = []
    for marker in config.get("damage_markers", []):
        item = copy.deepcopy(marker)
        uv = np.asarray(item["uv"], dtype=np.float64)
        item["flat_xy_mm"] = [
            float(config["flatten_mapping"]["flat_x_min_mm"])
            + float(uv[0])
            * (float(config["flatten_mapping"]["flat_x_max_mm"]) - float(config["flatten_mapping"]["flat_x_min_mm"])),
            float(config["flatten_mapping"]["flat_y_min_mm"])
            + float(uv[1])
            * (float(config["flatten_mapping"]["flat_y_max_mm"]) - float(config["flatten_mapping"]["flat_y_min_mm"])),
        ]
        k1, k2, kmax, _mean, _gaussian = surface.curvatures(uv.reshape(1, 2))
        item["ground_truth_principal_1_inv_mm"] = float(k1[0])
        item["ground_truth_principal_2_inv_mm"] = float(k2[0])
        item["ground_truth_curvature_max_inv_mm"] = float(kmax[0])
        item["expected_base_face_id"] = _sample_base_face(uv, config)
        item["expected_layer_id"] = item.get("layer_id")
        item["expected_status"] = "assigned" if item.get("layer_id") else "unassigned_layer"
        layer_id = item.get("layer_id")
        item["ground_truth_pattern_displacement_mm"] = (
            _pattern_at(layer_id, uv, patterns, flat_x, flat_y, config["flatten_mapping"]) if layer_id else 0.0
        )
        damage_markers.append(item)

    marker_payload = {"schema": "gsb-damage-markers/v1", "seed": int(config["seed"]), "markers": damage_markers}
    config["damage_markers"] = damage_markers
    config["ground_truth"] = {
        "seed": int(config["seed"]),
        "surface_truth_file": "surface_truth.npz",
        "pattern_truth_file": "patterns.npz",
        "regular_grid_shape": [
            int(config["sampling_grid"]["v_samples"]),
            int(config["sampling_grid"]["u_samples"]),
        ],
        "damage_markers": [
            {
                "marker_id": item["marker_id"],
                "layer_id": item.get("expected_layer_id"),
                "layer_index": item.get("layer_index"),
                "expected_base_face_id": item["expected_base_face_id"],
                "jump_mm": float(item["ground_truth_jump_mm"]),
                "curvature_max_inv_mm": item["ground_truth_curvature_max_inv_mm"],
                "pattern_displacement_mm": item["ground_truth_pattern_displacement_mm"],
                "status": item["expected_status"],
            }
            for item in damage_markers
        ],
    }

    surface_arrays = {
        "control_grid": np.asarray(config["surface"]["control_grid"], dtype=np.float64),
        "u_grid": synthetic_truth["uv"][:, 0].reshape(
            int(config["sampling_grid"]["v_samples"]), int(config["sampling_grid"]["u_samples"])
        ),
        "v_grid": synthetic_truth["uv"][:, 1].reshape(
            int(config["sampling_grid"]["v_samples"]), int(config["sampling_grid"]["u_samples"])
        ),
        "uv_samples": synthetic_truth["uv"],
        "positions": synthetic_truth["positions"],
        "normals": synthetic_truth["normals"],
        "principal_curvature_1_inv_mm": synthetic_truth["k1"],
        "principal_curvature_2_inv_mm": synthetic_truth["k2"],
        "principal_curvature_max_abs_inv_mm": synthetic_truth["kmax"],
    }
    surface_arrays.update(
        {
            "regular_uv": synthetic_truth["uv"],
            "regular_positions": synthetic_truth["positions"],
            "regular_normals": synthetic_truth["normals"],
            "regular_k1": synthetic_truth["k1"],
            "regular_k2": synthetic_truth["k2"],
            "regular_kmax": synthetic_truth["kmax"],
            "surface_positions": synthetic_truth["positions"],
            "surface_normals": synthetic_truth["normals"],
            "uv": synthetic_truth["uv"],
            "k1": synthetic_truth["k1"],
            "k2": synthetic_truth["k2"],
            "kmax": synthetic_truth["kmax"],
            "principal_curvature_1": synthetic_truth["k1"],
            "principal_curvature_2": synthetic_truth["k2"],
            "principal_curvature_max_abs": synthetic_truth["kmax"],
        }
    )
    pattern_arrays = {
        "flat_x_mm": flat_x,
        "flat_y_mm": flat_y,
        "pattern_grids": np.stack([patterns[layer["layer_id"]] for layer in config["stack"]["layers"]]),
    }
    for layer in config["stack"]["layers"]:
        layer_id = str(layer["layer_id"])
        pattern_arrays[layer_id] = patterns[layer_id]
        pattern_arrays[f"pattern_{layer_id}"] = patterns[layer_id]
        pattern_arrays[f"grid_{layer_id}"] = patterns[layer_id]
    pattern_arrays["flat_x"] = flat_x
    pattern_arrays["flat_y"] = flat_y
    pattern_arrays["layer_ids"] = np.asarray([str(layer["layer_id"]) for layer in config["stack"]["layers"]])

    write_json(target / "config.json", config)
    write_json(target / "boundaries.json", boundaries)
    write_json(target / "damage_markers.json", marker_payload)
    save_npz_deterministic(target / "surface_truth.npz", surface_arrays)
    save_npz_deterministic(target / "patterns.npz", pattern_arrays)

    edits_dir = root / "samples" / "edits"
    edits_dir.mkdir(parents=True, exist_ok=True)
    edits = [
        {
            "edit_id": "EDIT-BND-B03-01",
            "kind": "boundary_curve_shift",
            "curve_id": "B03",
            "delta_uv": [-0.2, 0.12],
            "description": "整体移动 B03 铺层边界，使 C-J04-I01 附近参数距离等级变化并验证级别牵动集合",
        },
        {
            "edit_id": "EDIT-DMG-D01-01",
            "kind": "damage_marker",
            "marker_id": "D01",
            "updates": {
                "influence_radius_mm": 8.5,
                "position_world_delta_mm": [1.2, -0.8, 0.0],
                "uv_delta": [0.012, -0.008],
            },
            "description": "扩大 D01 影响半径并轻微移动扫描标记，核对损伤清单局部重算",
        },
        {
            "edit_id": "EDIT-PAT-L03-01",
            "kind": "pattern_patch",
            "layer_id": "L03",
            "center_flat_mm": [22.4, -3.6],
            "radius_mm": 5.0,
            "delta_mm": 0.08,
            "description": "局部抬高 L03 裂纹图样 0.08 mm，触发受影响面片与下游跳变重算",
        },
    ]
    for edit in edits:
        write_json(edits_dir / f"{edit['edit_id']}.json", edit)

    files = sorted(
        path for path in target.rglob("*") if path.is_file() and path.name != "manifest.json"
    )
    file_hashes = {
        path.relative_to(target).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in files
    }
    manifest = {
        "schema": "gsb-composite-sample-manifest/v1",
        "seed": int(config["seed"]),
        "files": file_hashes,
        "sha256": file_hashes,
        "file_sha256": file_hashes,
        "entries": [
            {
                "path": relative,
                "sha256": digest,
                "size": (target / relative).stat().st_size,
            }
            for relative, digest in file_hashes.items()
        ],
        "file_count": len(file_hashes),
        "input_sha256": directory_fingerprint(target),
    }
    write_json(target / "manifest.json", manifest)
    return {
        "sample_dir": str(target.resolve()),
        "seed": int(config["seed"]),
        "input_sha256": manifest["input_sha256"],
        "files": list(manifest["files"]),
        "layer_ids": [str(layer["layer_id"]) for layer in config["stack"]["layers"]],
        "flat_grid_shape": [int(len(flat_y)), int(len(flat_x))],
    }
