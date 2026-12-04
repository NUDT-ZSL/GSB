from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from garment_uv.distortion import compute_distortion
from garment_uv.errors import GarmentUVError, MeshIndexError, TopologyError
from garment_uv.generate import SAMPLE_NAMES, generate_all
from garment_uv.mesh import UnwrapConstraints, create_mesh
from garment_uv.optimize import optimize_seams
from garment_uv.parametric import unwrap_mesh
from garment_uv.storage import RecordStore
from garment_uv.texture import Texture, seam_texture_report
from garment_uv.topology import analyze_mesh


@pytest.fixture(scope="module")
def samples():
    return generate_all(seed=20261205)


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_cylinder_and_plates_have_analytic_zero_angle_distortion(samples):
    for name in ("cylinder", "plates"):
        mesh = samples[name].mesh
        unwrap = unwrap_mesh(mesh)
        distortion = compute_distortion(mesh, unwrap)
        assert distortion.weighted_angle_error < 1e-6
        assert distortion.max_angle_error < 1e-6
        assert distortion.weighted_area_error < 1e-5
        assert not any(
            component.negative_face_count > 0 for component in unwrap.components
        )


def test_sphere_unwrap_is_orientable_but_not_zero_distortion(samples):
    mesh = samples["sphere"].mesh
    unwrap = unwrap_mesh(mesh)
    distortion = compute_distortion(mesh, unwrap)
    assert all(component.positive_face_count > 0 for component in unwrap.components)
    assert all(component.negative_face_count == 0 for component in unwrap.components)
    assert distortion.weighted_angle_error > 0.001
    assert distortion.exceeded_face_count > 0


def test_seam_optimization_target_is_monotonic_and_reduces_length(samples):
    mesh = samples["cylinder"].mesh
    optimization = optimize_seams(mesh)
    feasible_targets = [
        row["target"]
        for row in optimization.rounds
        if row.get("target") is not None
    ]
    differences = np.diff(np.asarray(feasible_targets, dtype=np.float64))
    assert np.all(differences <= 1e-12)
    assert optimization.seam_length < optimization.initial_evaluation.seam_length
    assert len(optimization.final_cuts) < len(optimization.initial_evaluation.cuts)
    assert optimization.final_distortion.weighted_angle_error < 1e-6


def test_final_cylinder_uv_duplicates_self_seam_wedges(samples):
    optimization = optimize_seams(samples["cylinder"].mesh)
    assert len(optimization.final_unwrap.components) == 1
    assert len(optimization.final_unwrap.uv_vertices) > samples["cylinder"].mesh.n_vertices
    assert np.all(np.isfinite(optimization.final_unwrap.face_uv))
    analysis = analyze_mesh(
        samples["cylinder"].mesh, optimization.final_unwrap.cut_edges
    )
    assert analysis["all_disk"]


def test_seam_texture_report_reports_bounds_and_flip_causes(samples):
    mesh = samples["cylinder"].mesh
    optimization = optimize_seams(mesh)
    texture = Texture.from_array(samples["cylinder"].texture, wrap="clamp")
    report = seam_texture_report(
        mesh, optimization.final_unwrap, texture
    )
    assert report["seam_edge_count"] == len(optimization.final_cuts)
    assert report["compared_edge_count"] == report["seam_edge_count"]
    assert report["uv_flip_edge_count"] == 0
    assert report["out_of_bounds_edge_count"] == 0
    assert report["max_pixel_difference"] > 0
    for edge in report["exceeded_edges"]:
        assert edge["causes"]
        assert "uv_flip" not in edge["causes"]
        assert "sample_out_of_bounds" not in edge["causes"]


def test_texture_report_separates_uv_flip_and_out_of_bounds():
    mesh = create_mesh(
        [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]],
        [[0, 1, 2], [0, 2, 3]],
        seams=[[0, 2]],
    )
    texture = Texture.from_array(
        np.random.default_rng(7).integers(0, 256, (32, 32, 3), dtype=np.uint8)
    )
    constraints = UnwrapConstraints(
        texture_difference_threshold=1.0,
        texture_samples_per_seam=5,
    )

    flipped = unwrap_mesh(mesh, constraints=constraints)
    flipped.face_uv[0] = flipped.face_uv[0][[0, 2, 1]]
    flipped_report = seam_texture_report(mesh, flipped, texture, constraints)
    assert flipped_report["exceeded_edge_count"] == 1
    assert flipped_report["exceeded_edges"][0]["causes"] == ["uv_flip"]

    out_of_bounds = unwrap_mesh(mesh, constraints=constraints)
    out_of_bounds.face_uv[1] += 2.0
    bounds_report = seam_texture_report(
        mesh, out_of_bounds, texture, constraints
    )
    assert bounds_report["exceeded_edge_count"] == 1
    assert bounds_report["exceeded_edges"][0]["causes"] == [
        "sample_out_of_bounds"
    ]


def test_fixed_seed_generation_is_byte_identical(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_all(first, seed=987654)
    generate_all(second, seed=987654)
    first_files = sorted(path.name for path in first.iterdir() if path.is_file())
    second_files = sorted(path.name for path in second.iterdir() if path.is_file())
    assert first_files == second_files
    for name in first_files:
        assert _file_digest(first / name) == _file_digest(second / name)
    for sample_name in SAMPLE_NAMES:
        assert _file_digest(first / f"{sample_name}.mesh.json") == _file_digest(
            second / f"{sample_name}.mesh.json"
        )
        assert _file_digest(first / f"{sample_name}.texture.png") == _file_digest(
            second / f"{sample_name}.texture.png"
        )


def test_index_and_manifold_errors_preserve_partial_input():
    vertices = np.asarray(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64
    )
    original = vertices.copy()
    with pytest.raises(MeshIndexError) as index_error:
        create_mesh(vertices, [[0, 1, 99]])
    assert index_error.value.code == "E_INDEX"
    assert np.array_equal(vertices, original)
    assert index_error.value.partial is not None
    assert np.asarray(index_error.value.partial["vertices"]).shape == (3, 3)

    manifold_vertices = np.asarray(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 1.0, 1.0]],
        dtype=np.float64,
    )
    with pytest.raises(GarmentUVError) as manifold_error:
        create_mesh(
            manifold_vertices,
            [[0, 1, 2], [0, 1, 3], [0, 1, 4]],
        )
    assert manifold_error.value.code == "E_MANIFOLD"
    assert manifold_error.value.details["count"] == 1


def test_closed_genus_surface_returns_topology_error(samples):
    sphere = samples["sphere"].mesh
    closed = create_mesh(sphere.vertices, sphere.faces)
    with pytest.raises(TopologyError) as error:
        unwrap_mesh(closed, frozenset())
    assert error.value.code == "E_TOPOLOGY"
    assert error.value.details["failed_components"][0]["component"] == 0
    assert error.value.details["failed_components"][0]["boundary_count"] == 0


def test_unopened_torus_returns_topology_error():
    longitude, latitude = 12, 8
    major_radius, minor_radius = 0.3, 0.1
    vertices = []
    for i in range(longitude):
        u = 2.0 * np.pi * i / longitude
        for j in range(latitude):
            v = 2.0 * np.pi * j / latitude
            vertices.append(
                [
                    (major_radius + minor_radius * np.cos(v)) * np.cos(u),
                    (major_radius + minor_radius * np.cos(v)) * np.sin(u),
                    minor_radius * np.sin(v),
                ]
            )
    faces = []
    for i in range(longitude):
        for j in range(latitude):
            a = i * latitude + j
            b = ((i + 1) % longitude) * latitude + j
            c = ((i + 1) % longitude) * latitude + (j + 1) % latitude
            d = i * latitude + (j + 1) % latitude
            faces.extend([[a, b, c], [a, c, d]])
    torus = create_mesh(vertices, faces)
    analysis = analyze_mesh(torus)
    assert analysis["components"][0]["euler_characteristic"] == 0
    assert not analysis["all_disk"]
    with pytest.raises(TopologyError) as error:
        unwrap_mesh(torus, frozenset())
    assert error.value.code == "E_TOPOLOGY"


def test_version_mismatch_refuses_overwrite_and_keeps_record(tmp_path, samples):
    mesh = samples["plates"].mesh
    optimization = optimize_seams(mesh)
    store = RecordStore(tmp_path)
    store.save("baseline", mesh, optimization)
    record_path = tmp_path / "records" / "baseline.json"

    payload = json.loads(record_path.read_text(encoding="utf-8"))
    payload["record_version"] = 999
    record_path.write_text(json.dumps(payload), encoding="utf-8")
    before = record_path.read_bytes()
    with pytest.raises(GarmentUVError) as error:
        store.save("baseline", mesh, optimization)
    assert error.value.code == "E_VERSION"
    assert record_path.read_bytes() == before

    different = samples["cylinder"].mesh
    with pytest.raises(GarmentUVError) as fingerprint_error:
        store.load("baseline", mesh=different)
    assert fingerprint_error.value.code == "E_VERSION"
    with pytest.raises(GarmentUVError):
        store.save("baseline", different, optimize_seams(different))
    assert record_path.read_bytes() == before


def test_record_comparison_reports_stretch_and_seam_deltas(tmp_path, samples):
    mesh = samples["plates"].mesh
    initial_unwrap = unwrap_mesh(mesh, mesh.seams)
    initial_distortion = compute_distortion(mesh, initial_unwrap)
    optimization = optimize_seams(mesh)
    store = RecordStore(tmp_path)
    store.save_result(
        "initial",
        mesh,
        initial_unwrap,
        initial_distortion,
        seam_length=float(
            sum(
                np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
                for a, b in initial_unwrap.cut_edges
            )
        ),
    )
    store.save("optimized", mesh, optimization)
    comparison = store.compare("initial", "optimized", mesh=mesh)
    assert comparison["seam_length_difference"] < 0
    assert comparison["seam_count_b"] < comparison["seam_count_a"]
    assert comparison["weighted_angle_error_difference"] < 1e-6


def test_cli_returns_business_error_json(tmp_path):
    bad_mesh = tmp_path / "bad.json"
    bad_mesh.write_text(
        json.dumps(
            {
                "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                "faces": [[0, 1, 99]],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "main.py", "analyze", "--mesh", str(bad_mesh)],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    payload = json.loads(result.stdout)
    assert payload["code"] == "E_INDEX"
    assert payload["partial"]["faces"] == [[0, 1, 99]]
