from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .boundaries import BoundarySet, boundary_curve_report, parse_boundaries
from .damage import assign_damage, write_damage_outputs
from .displacement import PatternField, build_layer_fields, write_layer_tables
from .incremental import InspectionState, run_incremental_scenarios
from .io_utils import load_json, write_csv, write_json, save_npz_deterministic, sha256_file
from .mesh import chord_errors, compute_adaptive_levels, level_aggregate
from .render import render_camera_views, render_parameter_bands
from .storage import save_checkpoint
from .surface import BezierSurface, regular_sample_grid


def _write_regular_grid(out_dir: str, config: dict[str, Any], surface: BezierSurface) -> dict[str, np.ndarray]:
    data = regular_sample_grid(config)
    rows = []
    for index, (uv, position, normal, k1, k2, kmax) in enumerate(
        zip(data["uv"], data["positions"], data["normals"], data["k1"], data["k2"], data["kmax"])
    ):
        rows.append(
            {
                "sample_index": index,
                "u": float(uv[0]),
                "v": float(uv[1]),
                "x_mm": float(position[0]),
                "y_mm": float(position[1]),
                "z_mm": float(position[2]),
                "normal_x": float(normal[0]),
                "normal_y": float(normal[1]),
                "normal_z": float(normal[2]),
                "principal_curvature_1_inv_mm": float(k1),
                "principal_curvature_2_inv_mm": float(k2),
                "principal_curvature_max_abs_inv_mm": float(kmax),
            }
        )
    write_csv(
        f"{out_dir}/regular_sampling_grid.csv",
        [
            "sample_index",
            "u",
            "v",
            "x_mm",
            "y_mm",
            "z_mm",
            "normal_x",
            "normal_y",
            "normal_z",
            "principal_curvature_1_inv_mm",
            "principal_curvature_2_inv_mm",
            "principal_curvature_max_abs_inv_mm",
        ],
        rows,
    )
    return data


def _write_obj(
    path: str | Path,
    vertex_uv: np.ndarray | None,
    positions: np.ndarray,
    normals: np.ndarray,
    faces: np.ndarray,
    comment: str,
) -> None:
    lines = [f"# {comment}", "o composite_surface"]
    for index, (position, normal) in enumerate(zip(positions, normals)):
        if vertex_uv is None:
            lines.append(
                f"v {position[0]:.12g} {position[1]:.12g} {position[2]:.12g}"
            )
        else:
            lines.append(
                f"v {position[0]:.12g} {position[1]:.12g} {position[2]:.12g} "
                f"{vertex_uv[index, 0]:.12g} {vertex_uv[index, 1]:.12g}"
            )
    for normal in normals:
        lines.append(f"vn {normal[0]:.12g} {normal[1]:.12g} {normal[2]:.12g}")
    for face in faces:
        a, b, c = (int(face[0]) + 1, int(face[1]) + 1, int(face[2]) + 1)
        lines.append(f"f {a}//{a} {b}//{b} {c}//{c}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_uniform_base_obj(
    path: str | Path,
    surface: BezierSurface,
    u_resolution: int = 129,
    v_resolution: int = 81,
) -> int:
    u = np.linspace(0.0, 1.0, u_resolution)
    v = np.linspace(0.0, 1.0, v_resolution)
    vv, uu = np.meshgrid(v, u, indexing="ij")
    uv = np.column_stack([uu.ravel(), vv.ravel()])
    positions = surface.evaluate(uv)
    normals = surface.normals(uv)
    faces = []
    for j in range(v_resolution - 1):
        for i in range(u_resolution - 1):
            a = j * u_resolution + i
            b = a + 1
            c = a + u_resolution
            d = c + 1
            faces.append([a, b, d])
            faces.append([a, d, c])
    _write_obj(path, uv, positions, normals, np.asarray(faces, dtype=np.int64), "base Bezier surface")
    return len(faces)


def run_pipeline(
    sample_dir: str | Path,
    out_dir: str | Path,
    render: bool = True,
    incremental: bool = True,
) -> dict[str, Any]:
    sample_path = Path(sample_dir)
    output_path = Path(out_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    config = load_json(sample_path / "config.json")
    seed = int(config["seed"])
    manifest = load_json(sample_path / "manifest.json")
    input_sha256 = str(manifest.get("input_sha256", ""))
    surface = BezierSurface.from_config(config)
    layer_ids = [str(layer["layer_id"]) for layer in config["stack"]["layers"]]

    regular = _write_regular_grid(str(output_path), config, surface)
    boundary_payload = load_json(sample_path / "boundaries.json")
    parsed_boundaries, rejected_details = parse_boundaries(boundary_payload, config["tolerances"])
    accepted = [curve for curve in parsed_boundaries if curve.valid]
    boundaries = BoundarySet(accepted)
    boundary_json, boundary_rows = boundary_curve_report(accepted, surface, 161)
    boundary_json["rejected_curves"] = rejected_details
    write_json(output_path / "boundary_curves.json", boundary_json)
    write_csv(
        output_path / "boundary_curve_samples.csv",
        [
            "curve_id",
            "layer_id",
            "sample_index",
            "parameter_t",
            "u",
            "v",
            "base_x_mm",
            "base_y_mm",
            "base_z_mm",
            "normal_x",
            "normal_y",
            "normal_z",
        ],
        boundary_rows,
    )

    level_result = compute_adaptive_levels(config, surface, boundaries)
    mesh = level_result.mesh
    face_level_rows = []
    for row in level_result.rows:
        face_level_rows.append(
            {
                **row,
                "passing_curve_ids": json.dumps(row["passing_curve_ids"]),
                "u_range": json.dumps(row["u_range"]),
                "v_range": json.dumps(row["v_range"]),
                "triangle_uv": json.dumps(row["triangle_uv"]),
            }
        )
    write_csv(
        output_path / "face_levels.csv",
        [
            "base_face_id",
            "cell_id",
            "cell_row",
            "cell_col",
            "orientation",
            "level",
            "curvature_max",
            "boundary_distance_sample_min",
            "boundary_distance_used",
            "curve_passes",
            "passing_curve_ids",
            "curvature_level",
            "boundary_level",
            "adjacency_boost",
            "chord_refinement_boost",
            "final_trigger",
            "u_range",
            "v_range",
            "triangle_uv",
        ],
        face_level_rows,
    )
    save_npz_deterministic(
        output_path / "subdivided_mesh.npz",
        {
            "vertex_uv": mesh.vertex_uv,
            "base_positions": mesh.base_positions,
            "base_normals": mesh.base_normals,
            "faces": mesh.faces,
            "face_levels": mesh.face_levels,
        },
    )

    base_faces = _write_uniform_base_obj(output_path / "base_surface_mesh.obj", surface)
    patterns = PatternField(str(sample_path / "patterns.npz"), layer_ids, config["flatten_mapping"])
    layers = build_layer_fields(config, surface, mesh, patterns)
    for layer_id in layer_ids:
        _write_obj(
            output_path / f"deformed_{layer_id}_mesh.obj",
            mesh.vertex_uv,
            layers.positions[layer_id],
            layers.normals[layer_id],
            mesh.faces,
            f"deformed ply {layer_id}",
        )
    write_layer_tables(str(output_path), mesh, layers)
    write_json(output_path / "layer_displacement_summary.json", layers.layer_summary)

    chords = chord_errors(surface, mesh, subdivisions=10)
    tolerance = float(config["tolerances"]["chord_error_mm"])
    face_chord_rows = []
    for index, value in enumerate(chords):
        face_chord_rows.append(
            {
                "face_index": index,
                "face_id": f"F{index:07d}",
                "base_face_id": mesh.face_base_ids[index],
                "cell_id": mesh.face_cell_ids[index],
                "level": int(mesh.face_levels[index]),
                "chord_error_mm": float(value),
                "exceeds_tolerance": bool(value > tolerance),
            }
        )
    write_csv(
        output_path / "face_chord_errors.csv",
        [
            "face_index",
            "face_id",
            "base_face_id",
            "cell_id",
            "level",
            "chord_error_mm",
            "exceeds_tolerance",
        ],
        face_chord_rows,
    )
    chord_report = {
        "chord_tolerance_mm": tolerance,
        "sample_count_per_face_barycentric_subdivisions": 10,
        "face_count": len(mesh.faces),
        "max_chord_error_mm": float(np.max(chords)),
        "mean_chord_error_mm": float(np.mean(chords)),
        "violation_face_count": int(np.sum(chords > tolerance)),
        "by_level": level_aggregate(mesh.face_levels, chords),
        "chord_refinement_log": level_result.chord_refinement_log,
        "violations": [
            {
                "face_index": int(index),
                "face_id": f"F{int(index):07d}",
                "chord_error_mm": float(chords[index]),
            }
            for index in np.flatnonzero(chords > tolerance)
        ],
    }
    write_json(output_path / "chord_error_report.json", chord_report)

    marker_payload = load_json(sample_path / "damage_markers.json")
    markers = marker_payload["markers"]
    damage_findings, unassigned = assign_damage(config, surface, mesh, layers, patterns, markers)
    write_damage_outputs(str(output_path), damage_findings, unassigned)

    checkpoint = save_checkpoint(
        output_path / "composite_checkpoint.db",
        seed,
        str(sample_path.resolve()),
        input_sha256,
        config,
        mesh,
        level_result,
        chords,
        layers,
        damage_findings,
        {
            "regular_sampling_grid": {"sample_count": len(regular["uv"])},
            "face_levels": {"base_face_count": len(level_result.rows)},
            "chord_error_report": chord_report,
            "layer_displacement_summary": layers.layer_summary,
            "damage_findings": {"damage_findings": damage_findings},
        },
    )
    write_json(output_path / "checkpoint_report.json", checkpoint["checkpoint_report"])
    write_json(output_path / "checkpoint_restore_report.json", checkpoint["restore"])

    baseline = InspectionState(
        mesh=mesh,
        levels=level_result,
        layers=layers,
        damage=damage_findings,
        unassigned=unassigned,
        chords=chords,
    )
    incremental_report = None
    if incremental:
        incremental_report = run_incremental_scenarios(
            sample_path,
            sample_path.parent / "edits",
            output_path / "incremental",
            config,
            surface,
            baseline,
            patterns,
            markers,
        )

    render_files: list[dict[str, Any]] = []
    if render:
        render_files = render_camera_views(
            output_path, config, surface, patterns, layers, accepted, damage_findings
        )
        render_files.append(render_parameter_bands(output_path, config, patterns, accepted))

    damage_summary = []
    for finding in damage_findings:
        damage_summary.append(
            {
                "marker_id": finding["marker_id"],
                "status": finding["status"],
                "layer_id": finding["layer_assignment"]["assigned_layer_id"],
                "base_face_id": finding["projection"]["base_face_id"],
                "face_id": finding["projection"]["face_id"],
                "jump_value_mm": finding["jump_value_mm"],
                "local_curvature_max_inv_mm": finding["local_curvature_max_inv_mm"],
            }
        )
    output_files = {
        "regular_grid_csv": str(output_path / "regular_sampling_grid.csv"),
        "boundary_json": str(output_path / "boundary_curves.json"),
        "boundary_csv": str(output_path / "boundary_curve_samples.csv"),
        "face_levels_csv": str(output_path / "face_levels.csv"),
        "mesh_npz": str(output_path / "subdivided_mesh.npz"),
        "base_obj": str(output_path / "base_surface_mesh.obj"),
        "layer_obj": str(output_path / "deformed_L03_mesh.obj"),
        "chord_csv": str(output_path / "face_chord_errors.csv"),
        "chord_json": str(output_path / "chord_error_report.json"),
        "layer_csv": str(output_path / "layer_displacements.csv"),
        "layer_summary_json": str(output_path / "layer_displacement_summary.json"),
        "jump_csv": str(output_path / "jump_points.csv"),
        "damage_json": str(output_path / "damage_findings.json"),
        "damage_csv": str(output_path / "damage_findings.csv"),
        "unassigned_json": str(output_path / "unassigned_damage_markers.json"),
    }
    summary = {
        "schema": "gsb-composite-inspection-run/v1",
        "sample_dir": str(sample_path.resolve()),
        "out_dir": str(output_path),
        "seed": seed,
        "input_sha256": input_sha256,
        "counts": {
            "regular_samples": int(len(regular["uv"])),
            "accepted_boundaries": len(accepted),
            "rejected_boundaries": len(rejected_details),
            "base_level_rows": len(level_result.rows),
            "mesh_vertices": int(len(mesh.vertex_uv)),
            "mesh_faces": int(len(mesh.faces)),
            "layers": len(layer_ids),
            "jump_points": len(layers.jumps),
            "damage_markers": len(damage_findings),
            "assigned_damage": sum(1 for item in damage_findings if item["status"] == "assigned"),
            "unassigned_damage": len(unassigned),
            "chord_violations": int(np.sum(chords > tolerance)),
        },
        "chord": {
            "tolerance_mm": tolerance,
            "max_error_mm": float(np.max(chords)),
            "mean_error_mm": float(np.mean(chords)),
            "by_level": chord_report["by_level"],
            "refinement_actions": len(level_result.chord_refinement_log),
        },
        "boundary_rejections": rejected_details,
        "damage_summary": damage_summary,
        "output_files": output_files,
        "render_files": [item["file"] for item in render_files],
        "checkpoint": {
            "db_path": str(output_path / "composite_checkpoint.db"),
            "version_id": checkpoint["version_id"],
            "atomicity_ok": not checkpoint["restore"]["uncommitted_versions_visible"],
        },
        "incremental": (
            {
                "report": str(output_path / "incremental" / "incremental_report.json"),
                "all_consistent": incremental_report["all_consistent"],
                "scenario_count": incremental_report["scenario_count"],
            }
            if incremental_report is not None
            else None
        ),
        "base_obj_face_count": base_faces,
    }
    write_json(output_path / "pipeline_summary.json", summary)
    return summary
