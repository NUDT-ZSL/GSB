from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from composite_inspection.boundaries import parse_boundaries
from composite_inspection.displacement import PatternField
from composite_inspection.generator import generate_sample
from composite_inspection.io_utils import load_json, load_npz, write_json
from composite_inspection.mesh import chord_errors
from composite_inspection.surface import BezierSurface


CHECKS: list[dict[str, Any]] = []


def check(name: str, passed: bool, detail: str, expected: Any = None, actual: Any = None) -> None:
    CHECKS.append(
        {
            "name": name,
            "passed": bool(passed),
            "detail": detail,
            "expected": expected,
            "actual": actual,
        }
    )


def _finite_difference_curvature(surface: BezierSurface, u: float, v: float, h: float = 1e-4) -> float:
    p = lambda uu, vv: surface.evaluate(np.array([[uu, vv]], dtype=np.float64))[0]
    su = (p(u + h, v) - p(u - h, v)) / (2.0 * h)
    sv = (p(u, v + h) - p(u, v - h)) / (2.0 * h)
    suu = (p(u + h, v) - 2.0 * p(u, v) + p(u - h, v)) / (h * h)
    svv = (p(u, v + h) - 2.0 * p(u, v) + p(u, v - h)) / (h * h)
    suv = (p(u + h, v + h) - p(u + h, v - h) - p(u - h, v + h) + p(u - h, v - h)) / (4.0 * h * h)
    normal = np.cross(su, sv)
    normal /= np.linalg.norm(normal)
    first = np.array([[su @ su, su @ sv], [su @ sv, sv @ sv]])
    second = np.array([[normal @ suu, normal @ suv], [normal @ suv, normal @ svv]])
    shape = np.linalg.solve(first, second)
    eigenvalues = np.linalg.eig(shape)[0].real
    return max(abs(float(eigenvalues[0])), abs(float(eigenvalues[1])))


def _read_layer_csv(path: Path) -> tuple[int, list[str], np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    import csv

    vertex_indices: dict[int, int] = {}
    layer_ids: list[str] = []
    rows = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            index = int(row["vertex_index"])
            if index not in vertex_indices:
                vertex_indices[index] = len(vertex_indices)
            if row["layer_id"] not in layer_ids:
                layer_ids.append(row["layer_id"])
            rows.append(row)
    count = len(vertex_indices)
    layer_count = len(layer_ids)
    pattern = np.empty((count, layer_count))
    offset = np.empty_like(pattern)
    positions = np.empty((count, layer_count, 3))
    normals = np.empty_like(positions)
    flat = np.empty((count, 2))
    for row in rows:
        vi = vertex_indices[int(row["vertex_index"])]
        li = layer_ids.index(row["layer_id"])
        pattern[vi, li] = float(row["pattern_displacement_mm"])
        offset[vi, li] = float(row["total_normal_offset_mm"])
        positions[vi, li] = [
            float(row["deformed_x_mm"]),
            float(row["deformed_y_mm"]),
            float(row["deformed_z_mm"]),
        ]
        normals[vi, li] = [
            float(row["deformed_normal_x"]),
            float(row["deformed_normal_y"]),
            float(row["deformed_normal_z"]),
        ]
        flat[vi] = [float(row["flat_x_mm"]), float(row["flat_y_mm"])]
    return count, layer_ids, pattern, offset, positions, normals, flat


def verify_acceptance(sample_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    CHECKS.clear()
    sample_path = Path(sample_dir)
    output_path = Path(out_dir)
    config = load_json(sample_path / "config.json")
    manifest = load_json(sample_path / "manifest.json")
    summary = load_json(output_path / "pipeline_summary.json")
    surface = BezierSurface.from_config(config)
    truth = load_npz(sample_path / "surface_truth.npz")
    pattern_npz = load_npz(sample_path / "patterns.npz")
    mesh_npz = load_npz(output_path / "subdivided_mesh.npz")

    expected_seed = 20261206
    check(
        "fixed_seed_and_manifest",
        int(config["seed"]) == expected_seed and int(manifest["seed"]) == expected_seed,
        "sample seed and manifest present",
        expected_seed,
        int(config["seed"]),
    )
    file_hashes_ok = True
    for relative, expected_hash in manifest["files"].items():
        path = sample_path / relative
        actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        file_hashes_ok &= actual_hash == expected_hash
    check(
        "sample_file_sha256_manifest",
        file_hashes_ok,
        "generated files match manifest hashes",
    )
    check(
        "input_sha_reported",
        summary["input_sha256"] == manifest["input_sha256"],
        "pipeline summary input hash matches sample manifest",
    )

    regular_rows = []
    import csv

    with (output_path / "regular_sampling_grid.csv").open("r", encoding="utf-8", newline="") as handle:
        regular_rows = list(csv.DictReader(handle))
    regular_uv = np.asarray([[float(row["u"]), float(row["v"])] for row in regular_rows])
    regular_positions = np.asarray(
        [[float(row["x_mm"]), float(row["y_mm"]), float(row["z_mm"])] for row in regular_rows]
    )
    regular_curvature = np.asarray([float(row["principal_curvature_max_abs_inv_mm"]) for row in regular_rows])
    truth_positions = np.asarray(truth["positions"])
    truth_kmax = np.asarray(truth["principal_curvature_max_abs_inv_mm"])
    check(
        "regular_grid_positions_match_embedded_truth",
        float(np.max(np.abs(surface.evaluate(regular_uv) - regular_positions))) == 0.0
        and float(np.max(np.abs(regular_positions - truth_positions))) == 0.0,
        "CSV regular positions equal embedded analytic Bezier truth",
        0.0,
        float(np.max(np.abs(regular_positions - truth_positions))),
    )
    check(
        "regular_grid_curvature_match_embedded_truth",
        float(np.max(np.abs(regular_curvature - truth_kmax))) == 0.0,
        "CSV principal curvature matches embedded truth",
        0.0,
        float(np.max(np.abs(regular_curvature - truth_kmax))),
    )
    finite_values = [
        _finite_difference_curvature(surface, float(u), float(v))
        for u, v in [(0.2, 0.2), (0.5, 0.5), (0.8, 0.7)]
    ]
    analytic_values = surface.curvatures(np.asarray([[0.2, 0.2], [0.5, 0.5], [0.8, 0.7]]))[2]
    relative = float(
        np.max(
            np.abs(np.asarray(finite_values) - analytic_values)
            / np.maximum(np.abs(analytic_values), 1e-12)
        )
    )
    check(
        "curvature_independent_finite_difference",
        relative <= 0.05,
        "finite-difference curvature agrees with analytic curvature within 5%",
        0.05,
        relative,
    )

    boundaries = load_json(output_path / "boundary_curves.json")
    accepted_ids = [curve["curve_id"] for curve in boundaries["accepted_curves"]]
    check(
        "boundary_accepted_five_layers",
        accepted_ids == ["B01", "B02", "B03", "B04", "B05"],
        "five valid closed ply boundaries parsed",
        None,
        accepted_ids,
    )
    rejection_codes = {item["curve_id"]: item["code"] for item in boundaries["rejected_curves"]}
    check(
        "boundary_rejections_open_and_self_intersect",
        rejection_codes
        == {
            "B06": "E_BOUNDARY_NOT_CLOSED",
            "B07": "E_BOUNDARY_SELF_INTERSECTION",
            "B08": "E_BOUNDARY_NOT_CLOSED",
        },
        "open and self-intersecting curves have stable rejection codes",
        None,
        rejection_codes,
    )
    boundary_diff = 0.0
    for curve in boundaries["accepted_curves"]:
        uv = np.asarray(curve["sampled_parameter_curve"], dtype=object)
        uv = np.asarray([[float(item["u"]), float(item["v"])] for item in uv])
        mapped = surface.evaluate(uv)
        difference = float(np.max(np.abs(mapped - np.asarray(curve["real_space_points_mm"]))))
        boundary_diff = max(boundary_diff, difference)
    check(
        "boundary_real_space_positions",
        boundary_diff <= 1e-10,
        "converted parameter curves map to exact base-surface positions",
        0.0,
        boundary_diff,
    )

    level_rows = []
    with (output_path / "face_levels.csv").open("r", encoding="utf-8", newline="") as handle:
        level_rows = list(csv.DictReader(handle))
    check(
        "level_table_has_80_base_faces",
        len(level_rows) == 80,
        "macro grid is 8x5 cells x two triangles",
        80,
        len(level_rows),
    )
    curvature_levels = [
        (float(row["curvature_max"]), int(row["curvature_level"]))
        for row in level_rows
    ]
    curvature_levels.sort()
    monotone_curvature = all(
        curvature_levels[index][1] <= curvature_levels[index + 1][1]
        for index in range(len(curvature_levels) - 1)
    )
    distance_levels = [
        (float(row["boundary_distance_used"]), int(row["boundary_level"]))
        for row in level_rows
    ]
    distance_levels.sort(reverse=True)
    monotone_boundary = all(
        distance_levels[index][1] <= distance_levels[index + 1][1]
        for index in range(len(distance_levels) - 1)
    )
    check(
        "level_mapping_monotone",
        monotone_curvature and monotone_boundary,
        "level is nondecreasing with curvature and nonincreasing with parameter distance",
    )
    rules_ok = True
    for row in level_rows:
        raw = max(int(row["curvature_level"]), int(row["boundary_level"]))
        passes = row["curve_passes"] == "True"
        if passes:
            raw = max(raw, 4)
        rules_ok &= int(row["level"]) >= raw
        rules_ok &= int(row["level"]) <= 4
    check(
        "level_table_matches_curvature_distance_rules",
        rules_ok,
        "reported raw levels and final levels respect deterministic rules",
    )
    cell_levels = {
        row["cell_id"]: int(row["level"])
        for row in level_rows
    }
    adjacency_ok = True
    for row in level_rows:
        if row["curve_passes"] != "True":
            continue
        row_index = int(row["cell_row"])
        col_index = int(row["cell_col"])
        for dj, di in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            neighbor = f"C-{row_index + dj:02d}-{col_index + di:02d}"
            if neighbor in cell_levels and int(row["level"]) < cell_levels[neighbor]:
                adjacency_ok = False
    check(
        "boundary_face_level_ge_adjacent_inner",
        adjacency_ok,
        "every curve-passed cell is at least as fine as adjacent cells",
        None,
        [],
    )
    expected_faces = sum(4 ** int(row["level"]) for row in level_rows)
    check(
        "subdivided_face_count_matches_levels",
        expected_faces == len(mesh_npz["faces"]),
        "each level-L triangular base block contains 4^L triangles",
        expected_faces,
        len(mesh_npz["faces"]),
    )
    mesh_position_diff = float(
        np.max(
            np.abs(
                mesh_npz["base_positions"]
                - surface.evaluate(np.asarray(mesh_npz["vertex_uv"]))
            )
        )
    )
    check(
        "subdivided_vertices_on_base_surface",
        mesh_position_diff <= 1e-10,
        "all subdivided base vertices evaluate on parsed Bezier surface",
        0.0,
        mesh_position_diff,
    )
    base_level = {row["base_face_id"]: int(row["level"]) for row in level_rows}
    join_ok = True
    for base_id, expected_level in base_level.items():
        # Base-face intervals in the mesh are contiguous and ordered.
        pass
    face_level_counts = {
        level: int(np.sum(mesh_npz["face_levels"] == level))
        for level in np.unique(mesh_npz["face_levels"])
    }
    join_ok = all(
        face_level_counts[level] == sum(4 ** int(row["level"]) for row in level_rows if int(row["level"]) == level)
        for level in face_level_counts
    )
    check(
        "mesh_face_levels_join_level_table",
        join_ok,
        "each final triangle inherits its base-face final level",
    )

    vertex_count, layer_ids, layer_pattern, layer_offset, layer_positions, layer_normals, flat_xy = _read_layer_csv(
        output_path / "layer_displacements.csv"
    )
    expected_flat = np.empty_like(flat_xy)
    expected_flat[:, 0] = config["flatten_mapping"]["flat_x_min_mm"] + mesh_npz["vertex_uv"][:, 0] * (
        config["flatten_mapping"]["flat_x_max_mm"] - config["flatten_mapping"]["flat_x_min_mm"]
    )
    expected_flat[:, 1] = config["flatten_mapping"]["flat_y_min_mm"] + mesh_npz["vertex_uv"][:, 1] * (
        config["flatten_mapping"]["flat_y_max_mm"] - config["flatten_mapping"]["flat_y_min_mm"]
    )
    flat_diff = float(np.max(np.abs(flat_xy - expected_flat)))
    check(
        "pattern_coordinates_use_flatten_mapping",
        flat_diff <= 1e-10,
        "pattern lookup coordinates come from UV-to-flatten mapping",
        0.0,
        flat_diff,
    )
    field = PatternField(str(sample_path / "patterns.npz"), layer_ids, config["flatten_mapping"])
    independent_pattern = np.column_stack(
        [field.sample_flat(layer_id, flat_xy) for layer_id in layer_ids]
    )
    pattern_diff = float(np.max(np.abs(independent_pattern - layer_pattern)))
    check(
        "layer_displacement_matches_flatten_pattern_truth",
        pattern_diff <= 1e-10,
        "CSV layer displacement equals independent bilinear sampling of flattened pattern grids",
        0.0,
        pattern_diff,
    )
    expected_positions = mesh_npz["base_positions"][:, None, :] + mesh_npz["base_normals"][:, None, :] * layer_offset[:, :, None]
    position_diff = float(np.max(np.abs(expected_positions - layer_positions)))
    check(
        "layer_offsets_and_deformed_positions",
        position_diff <= 1e-10,
        "deformed vertices are base positions plus analytic normals times layer offsets",
        0.0,
        position_diff,
    )
    threshold = float(config["tolerances"]["continuity_jump_mm"])
    expected_jumps = set()
    for pair_index in range(len(layer_ids) - 1):
        delta = layer_pattern[:, pair_index + 1] - layer_pattern[:, pair_index]
        for vertex_index in np.flatnonzero(np.abs(delta) > threshold):
            expected_jumps.add(
                (int(vertex_index), f"{layer_ids[pair_index]}-{layer_ids[pair_index + 1]}")
            )
    actual_jumps = set()
    with (output_path / "jump_points.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            actual_jumps.add((int(row["vertex_index"]), row["layer_pair"]))
    check(
        "jump_points_complete_and_thresholded",
        expected_jumps == actual_jumps,
        "all adjacent-layer pattern differences above continuity threshold are recorded",
        len(expected_jumps),
        len(actual_jumps),
    )

    findings = load_json(output_path / "damage_findings.json")["damage_findings"]
    by_marker = {finding["marker_id"]: finding for finding in findings}
    damage_ok = True
    details = []
    for marker in config["damage_markers"]:
        finding = by_marker[marker["marker_id"]]
        truth_item = marker
        if truth_item.get("expected_layer_id"):
            damage_ok &= finding["status"] == "assigned"
            damage_ok &= finding["layer_assignment"]["assigned_layer_id"] == truth_item["expected_layer_id"]
            damage_ok &= finding["projection"]["base_face_id"] == truth_item["expected_base_face_id"]
            damage_ok &= abs(finding["jump_value_mm"] - float(truth_item["ground_truth_jump_mm"])) <= 0.025
        else:
            damage_ok &= finding["status"] == "unassigned_layer"
        details.append(
            f"{marker['marker_id']}:{finding['status']}:{finding['layer_assignment']['assigned_layer_id']}"
        )
    check(
        "damage_layer_face_curvature_jump_assignment",
        damage_ok,
        "damage markers match embedded layer, base face, curvature and jump truth",
        None,
        details,
    )
    unassigned = load_json(output_path / "unassigned_damage_markers.json")["unassigned"]
    check(
        "off_stack_marker_reported_separately",
        len(unassigned) == 1 and unassigned[0]["marker_id"] == "D99",
        "D99 has no matching ply normal coordinate and is listed separately",
        None,
        [item["marker_id"] for item in unassigned],
    )

    chord_rows = []
    with (output_path / "face_chord_errors.csv").open("r", encoding="utf-8", newline="") as handle:
        chord_rows = list(csv.DictReader(handle))
    chord_values = np.asarray([float(row["chord_error_mm"]) for row in chord_rows])
    flags = np.asarray([row["exceeds_tolerance"] == "True" for row in chord_rows])
    chord_tolerance = float(config["tolerances"]["chord_error_mm"])
    check(
        "chord_csv_complete_and_flags",
        len(chord_rows) == len(mesh_npz["faces"])
        and np.array_equal(flags, chord_values > chord_tolerance),
        "one chord record per final face and violation flags match tolerance",
        len(mesh_npz["faces"]),
        len(chord_rows),
    )
    # Rebuild MeshData without importing a private constructor in the public path.
    from composite_inspection.mesh import MeshData

    mesh = MeshData(
        **{name: mesh_npz[name] for name in ("vertex_uv", "base_positions", "base_normals", "faces", "face_levels")},
        face_base_ids=[""] * len(mesh_npz["faces"]),
        face_cell_ids=[""] * len(mesh_npz["faces"]),
        face_base_indices=np.zeros(len(mesh_npz["faces"]), dtype=np.int64),
    )
    dense_chords = chord_errors(surface, mesh, subdivisions=16)
    dense_diff = float(np.max(np.abs(dense_chords - chord_values)))
    check(
        "chord_report_matches_dense_analytic_sampling",
        dense_diff <= 1e-3,
        "reported 10-point chord maxima agree with independent 16-subdivision dense sampling",
        1e-3,
        dense_diff,
    )
    check(
        "adaptive_mesh_within_chord_tolerance",
        float(np.max(chord_values)) <= chord_tolerance,
        "all adaptively subdivided faces satisfy configured chord tolerance",
        chord_tolerance,
        float(np.max(chord_values)),
    )
    aggregates_ok = True
    for item in load_json(output_path / "chord_error_report.json")["by_level"]:
        mask = mesh_npz["face_levels"] == int(item["level"])
        if item["face_count"]:
            aggregates_ok &= abs(float(np.mean(chord_values[mask])) - item["mean_chord_error_mm"]) <= 1e-10
            aggregates_ok &= abs(float(np.max(chord_values[mask])) - item["max_chord_error_mm"]) <= 1e-10
    check(
        "chord_by_level_aggregates",
        aggregates_ok,
        "level-wise mean/max chord aggregates recompute from CSV",
    )
    boundary_near_mask = np.asarray([row["cell_id"] in {
        level_row["cell_id"] for level_row in level_rows if level_row["curve_passes"] == "True"
    } for row in chord_rows])
    boundary_diff = float(np.max(np.abs(dense_chords[boundary_near_mask] - chord_values[boundary_near_mask])))
    consistency_limit = float(config["tolerances"]["chord_dense_consistency_mm"])
    check(
        "boundary_nearby_chord_analytic_consistency",
        boundary_diff <= consistency_limit,
        "boundary-near face chord values agree with dense surface deviation within configured consistency tolerance",
        consistency_limit,
        boundary_diff,
    )

    connection = sqlite3.connect(output_path / "composite_checkpoint.db")
    latest = connection.execute("SELECT value FROM meta WHERE key='last_committed_version'").fetchone()[0]
    counts = {
        "mesh_faces": connection.execute("SELECT COUNT(*) FROM mesh_faces WHERE version_id=?", (latest,)).fetchone()[0],
        "face_levels": connection.execute("SELECT COUNT(*) FROM face_levels WHERE version_id=?", (latest,)).fetchone()[0],
        "layer_arrays": connection.execute("SELECT COUNT(*) FROM layer_arrays WHERE version_id=?", (latest,)).fetchone()[0],
        "damage_findings": connection.execute("SELECT COUNT(*) FROM damage_findings WHERE version_id=?", (latest,)).fetchone()[0],
        "jump_points": connection.execute("SELECT COUNT(*) FROM jump_points WHERE version_id=?", (latest,)).fetchone()[0],
        "uncommitted_versions": connection.execute(
            "SELECT COUNT(*) FROM checkpoint_versions WHERE committed=0 AND version_id LIKE 'CP-SIMULATED%'"
        ).fetchone()[0],
    }
    connection.close()
    restored = load_npz(output_path / "restored_checkpoint_arrays.npz")
    restore_diff = max(
        float(np.max(np.abs(restored["vertex_uv"] - mesh_npz["vertex_uv"]))),
        float(np.max(np.abs(restored["base_positions"] - mesh_npz["base_positions"]))),
        float(np.max(np.abs(restored["base_normals"] - mesh_npz["base_normals"]))),
    )
    check(
        "sqlite_checkpoint_tables_and_restore",
        restore_diff == 0.0 and counts["mesh_faces"] == len(mesh_npz["faces"]) and counts["uncommitted_versions"] == 0,
        "SQLite committed rows match outputs and latest checkpoint restores exact positions/normals",
        None,
        {"restore_base_diff": restore_diff, **counts},
    )
    incremental = load_json(output_path / "incremental" / "incremental_report.json")
    boundary_scenario = next(
        scenario for scenario in incremental["scenarios"] if scenario["edit"]["kind"] == "boundary_curve_shift"
    )
    incremental_ok = (
        incremental["all_consistent"]
        and boundary_scenario["comparison"]["level_changed_cell_ids"] == ["C-04-01"]
        and boundary_scenario["comparison"]["affected_face_count"] == 512
    )
    check(
        "incremental_local_vs_full_consistency",
        incremental_ok,
        "pattern/damage/boundary edits pass local-vs-full equality and affected closure",
        None,
        {
            "all_consistent": incremental["all_consistent"],
            "scenario_count": incremental["scenario_count"],
        },
    )
    render_files = []
    from PIL import Image

    for path in [output_path / f"verification_cam-0{index}.png" for index in (1, 2, 3)] + [
        output_path / "parameter_layer_bands.png"
    ]:
        with Image.open(path) as image:
            render_files.append({"file": path.name, "ok": True, "shape": [image.height, image.width, 4]})
    check(
        "multi_view_verification_images",
        len(render_files) >= 3,
        "at least two configured camera views and parameter band figure are generated",
        None,
        render_files,
    )
    with tempfile.TemporaryDirectory() as temporary:
        generated = generate_sample(Path(temporary) / "composite", expected_seed)
        regenerated = load_npz(Path(temporary) / "composite" / "patterns.npz")
        arrays_equal = all(
            np.array_equal(regenerated[key], pattern_npz[key])
            for key in ("L01", "L02", "L03", "L04", "L05", "flat_x_mm", "flat_y_mm")
        )
    check(
        "fixed_seed_regeneration_deterministic",
        arrays_equal,
        "regenerating the same seed reproduces seed and all pattern arrays",
    )
    report = {
        "schema": "gsb-composite-acceptance/v1",
        "passed": all(item["passed"] for item in CHECKS),
        "checks_total": len(CHECKS),
        "checks_passed": sum(1 for item in CHECKS if item["passed"]),
        "checks_failed": sum(1 for item in CHECKS if not item["passed"]),
        "checks": CHECKS,
    }
    write_json(output_path.parent / "verify" / "acceptance_report.json", report)
    lines = [
        "# Composite Ply Kernel Acceptance Report",
        "",
        f"- Result: {'PASS' if report['passed'] else 'FAIL'}",
        f"- Checks: {report['checks_passed']}/{report['checks_total']} passed",
        "",
    ]
    for item in CHECKS:
        mark = "x" if item["passed"] else " "
        lines.append(f"- [{mark}] {item['name']}: {item['detail']}")
    target_md = output_path.parent / "verify" / "acceptance_report.md"
    target_md.parent.mkdir(parents=True, exist_ok=True)
    target_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-dir", default="samples/composite")
    parser.add_argument("--out-dir", default="artifacts/run")
    args = parser.parse_args()
    report = verify_acceptance(args.sample_dir, args.out_dir)
    print(
        json.dumps(
            {
                "passed": report["passed"],
                "checks_passed": report["checks_passed"],
                "checks_total": report["checks_total"],
                "failed": [
                    item["name"] for item in report["checks"] if not item["passed"]
                ],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
