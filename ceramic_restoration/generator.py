from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .config import DEFAULT_CONFIG, clone_config
from .io import write_displacement_map, write_mesh_binary
from .mesh import (
    Mesh,
    extract_boundary_loops,
    polygon_area_and_normal,
    triangle_areas,
)
from .util import (
    ensure_dir,
    reflection_matrix,
    sha256_file,
    stable_hash,
    unit_vector,
    write_json,
)


def radius_profile(z: np.ndarray) -> np.ndarray:
    z = np.asarray(z, dtype=np.float64)
    body = 0.205 + 0.185 * np.exp(-((z - 0.37) / 0.235) ** 2)
    shoulder = 0.048 * np.exp(-((z - 0.76) / 0.11) ** 2)
    neck = -0.043 * np.exp(-((z - 0.94) / 0.085) ** 2)
    lip = 0.026 * np.exp(-((z - 1.025) / 0.026) ** 2)
    foot = 0.025 * np.exp(-((z - 0.075) / 0.045) ** 2)
    return body + shoulder + neck + lip + foot


def _build_parametric_vessel(n_theta: int, n_z: int, z_min: float, z_max: float) -> Mesh:
    theta = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False, dtype=np.float64)
    z_values = np.linspace(z_min, z_max, n_z, dtype=np.float64)
    tt, zz = np.meshgrid(theta, z_values, indexing="xy")
    rr = radius_profile(zz)
    ring_vertices = np.column_stack(
        [
            (rr * np.cos(tt)).reshape(-1),
            (rr * np.sin(tt)).reshape(-1),
            zz.reshape(-1),
        ]
    )
    top_center = np.array([[0.0, 0.0, z_max]], dtype=np.float64)
    bottom_center = np.array([[0.0, 0.0, z_min]], dtype=np.float64)
    vertices = np.concatenate([ring_vertices, bottom_center, top_center], axis=0)
    bottom_center_index = len(vertices) - 2
    top_center_index = len(vertices) - 1

    faces: list[tuple[int, int, int]] = []
    for j in range(n_z - 1):
        row0 = j * n_theta
        row1 = (j + 1) * n_theta
        for i in range(n_theta):
            ni = (i + 1) % n_theta
            a = row0 + i
            b = row0 + ni
            c = row1 + i
            d = row1 + ni
            faces.append((a, b, c))
            faces.append((b, d, c))

    bottom_ring = np.arange(n_theta, dtype=np.int64)
    top_ring = (n_z - 1) * n_theta + np.arange(n_theta, dtype=np.int64)
    for i in range(n_theta):
        ni = (i + 1) % n_theta
        faces.append((bottom_center_index, int(bottom_ring[ni]), int(bottom_ring[i])))
        faces.append((top_center_index, int(top_ring[i]), int(top_ring[ni])))

    return Mesh(vertices, np.asarray(faces, dtype=np.int64), name="complete_vessel")


def _angular_distance(theta: np.ndarray, center: float) -> np.ndarray:
    return np.abs((theta - center + math.pi) % (2.0 * math.pi) - math.pi)


def _hole_masks(
    vertices: np.ndarray,
    faces: np.ndarray,
    hole_specs: list[dict],
) -> tuple[dict[str, np.ndarray], list[dict]]:
    centroids = vertices[faces].mean(axis=1)
    theta = np.arctan2(centroids[:, 1], centroids[:, 0])
    z = centroids[:, 2]
    radius = np.hypot(centroids[:, 0], centroids[:, 1])
    masks: dict[str, np.ndarray] = {}
    metadata: list[dict] = []
    for spec in hole_specs:
        hole_id = spec["id"]
        if spec["kind"] == "rim_notch":
            wobble = spec.get("boundary_wobble", 0.0)
            dtheta = _angular_distance(theta, spec["theta_center"]) / spec["theta_half_span"]
            dz = (z - spec["z_center"]) / spec["z_half_span"]
            radial = dtheta**2 + dz**2
            perturb = (
                1.0
                + wobble * np.sin(7.0 * theta + spec["phase"])
                + 0.45 * wobble * np.sin(13.0 * theta - 0.7 * spec["phase"])
            )
            mask = (
                (radial < perturb)
                & (z < float(spec.get("z_max", 1.035)))
                & (radius > 0.06)
            )
        elif spec["kind"] == "belly_spall":
            dtheta = _angular_distance(theta, spec["theta_center"]) / spec["theta_half_span"]
            dz = (z - spec["z_center"]) / spec["z_half_span"]
            wobble = spec.get("boundary_wobble", 0.0)
            radial = dtheta**2 + dz**2
            perturb = 1.0 + wobble * np.sin(9.0 * theta + spec["phase"]) * np.cos(
                17.0 * z + 0.3 * spec["phase"]
            )
            mask = radial < perturb
        else:
            dist = np.sqrt(
                (_angular_distance(theta, spec["theta_center"]) / spec["theta_half_span"]) ** 2
                + ((z - spec["z_center"]) / spec["z_half_span"]) ** 2
            )
            mask = dist < 1.0 + 0.08 * np.sin(15.0 * theta + spec["phase"])

        # Keep caps only where the mask is intentionally local.  A rim notch
        # is the only defect allowed to touch the top fan.
        if spec["kind"] != "rim_notch":
            mask &= radius > 1.0e-5
        masks[hole_id] = mask
        face_ids = np.flatnonzero(mask)
        metadata.append(
            {
                "hole_id": hole_id,
                "kind": spec["kind"],
                "removed_face_count": int(len(face_ids)),
                "removed_face_indices": face_ids.tolist(),
                "removed_surface_area": float(triangle_areas(vertices, faces[face_ids]).sum())
                if len(face_ids)
                else 0.0,
                "spec": {key: value for key, value in spec.items() if key != "phase"},
            }
        )
    return masks, metadata


def _assign_loops_to_holes(
    loops: list[list[int]],
    hole_meta: list[dict],
    vertices: np.ndarray,
) -> list[dict]:
    loop_records: list[dict] = []
    for loop_id, loop in enumerate(loops):
        points = vertices[np.asarray(loop, dtype=np.int64)]
        area, center, normal = polygon_area_and_normal(points)
        perimeter = float(np.linalg.norm(points - np.roll(points, -1, axis=0), axis=1).sum())
        loop_records.append(
            {
                "loop_id": loop_id,
                "vertex_indices": [int(value) for value in loop],
                "points": points.tolist(),
                "center": center.tolist(),
                "normal": normal.tolist(),
                "polygon_area": area,
                "perimeter": perimeter,
            }
        )

    for record in loop_records:
        loop_set = set(record["vertex_indices"])
        best_hole = None
        best_overlap = -1
        for hole in hole_meta:
            removed_triangles = hole["removed_face_indices"]
            if not removed_triangles:
                continue
            # A defect loop encloses the removed region.  Its vertices are a
            # subset of the one-ring around those removed faces.
            overlap = len(loop_set.intersection(set(_faces_vertices_for_hole(removed_triangles))))
            if overlap > best_overlap:
                best_overlap = overlap
                best_hole = hole["hole_id"]
        record["hole_id"] = best_hole
        record["hole_vertex_overlap"] = int(best_overlap)
    return loop_records


_FACE_VERTEX_CACHE: dict[tuple[int, ...], set[int]] = {}


def _faces_vertices_for_hole(face_ids: list[int]) -> set[int]:
    key = tuple(int(value) for value in face_ids)
    return _FACE_VERTEX_CACHE.get(key, set())


def _populate_hole_vertex_cache(faces: np.ndarray, hole_meta: list[dict]) -> None:
    for hole in hole_meta:
        face_ids = hole["removed_face_indices"]
        _FACE_VERTEX_CACHE[tuple(face_ids)] = set(int(value) for value in faces[face_ids].reshape(-1))


def displacement_field(u: np.ndarray, v: np.ndarray, rng_phases: dict) -> np.ndarray:
    """A deterministic, non-separable ceramic grain + stamped-motif field."""

    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    p1 = rng_phases["p1"]
    p2 = rng_phases["p2"]
    p3 = rng_phases["p3"]
    motif = (
        0.34 * np.sin(2.0 * math.pi * (8.0 * u + 0.17 * np.sin(2.0 * math.pi * v) + p1))
        * np.cos(2.0 * math.pi * (3.0 * v + 0.05 * np.sin(6.0 * math.pi * u) + p2))
        + 0.21 * np.sin(2.0 * math.pi * (19.0 * u - 4.0 * v + p3))
        + 0.13 * np.cos(2.0 * math.pi * (34.0 * u + 11.0 * v))
    )
    grain = (
        0.19 * np.sin(2.0 * math.pi * (71.0 * u + 23.0 * v + p2))
        * np.sin(2.0 * math.pi * (31.0 * u - 47.0 * v + p1))
        + 0.11 * np.cos(2.0 * math.pi * (97.0 * u + 59.0 * v + p3))
        + 0.07 * np.sin(2.0 * math.pi * (137.0 * u - 83.0 * v))
    )
    ridges = 0.12 * np.exp(-((np.mod(5.0 * u + 2.0 * v, 1.0) - 0.5) / 0.075) ** 2)
    field = motif + grain - ridges
    return np.clip(field, -1.0, 1.0)


def _generate_displacement_maps(
    directory: Path,
    resolutions: list[int],
    seed: int,
) -> dict:
    rng = np.random.default_rng(seed)
    phases = {
        "p1": float(rng.uniform(0.0, 2.0 * math.pi)),
        "p2": float(rng.uniform(0.0, 2.0 * math.pi)),
        "p3": float(rng.uniform(0.0, 2.0 * math.pi)),
    }
    ensure_dir(directory)
    descriptors: dict[str, dict] = {}
    for resolution in sorted(set(int(value) for value in resolutions)):
        axis = (np.arange(resolution, dtype=np.float64) + 0.5) / resolution
        uu, vv = np.meshgrid(axis, axis, indexing="xy")
        values = displacement_field(uu, vv, phases)
        descriptors[str(resolution)] = write_displacement_map(directory, resolution, values)
    manifest = {
        "format": "raw little-endian float32 square height fields",
        "maps": descriptors,
        "resolutions": sorted(int(key) for key in descriptors),
        "u_axis": "normalized azimuth around vertical axis; periodic",
        "v_axis": "normalized vessel height",
        "value_range": [-1.0, 1.0],
        "field_phases": phases,
        "sampling": "pixel centers at (i+0.5)/resolution; bilinear, periodic in u",
        "sha256_manifest": stable_hash(descriptors),
    }
    write_json(directory / "displacement_manifest.json", manifest)
    return manifest


def _symmetry_matrix(config: dict) -> np.ndarray:
    symmetry = config["symmetry"]
    angle = math.radians(float(symmetry.get("mirror_angle_deg", 0.0)))
    normal = np.asarray(symmetry["mirror_plane_normal"], dtype=np.float64)
    c = math.cos(angle)
    s = math.sin(angle)
    rotated_normal = np.array([c * normal[0] - s * normal[1], s * normal[0] + c * normal[1], normal[2]])
    point = np.asarray(symmetry.get("axis_point", [0.0, 0.0, 0.0]), dtype=np.float64)
    matrix = reflection_matrix(rotated_normal, point)
    return matrix


def generate_sample(
    out_dir: str | Path = "artifacts/sample",
    config: dict | None = None,
) -> dict:
    config = clone_config(config)
    sample_config = config["sample"]
    out_dir = ensure_dir(out_dir)
    seed = int(config["seed"])
    rng = np.random.default_rng(seed)

    complete = _build_parametric_vessel(
        int(sample_config["n_theta"]),
        int(sample_config["n_z"]),
        float(sample_config["z_min"]),
        float(sample_config["z_max"]),
    )

    hole_specs = [
        {
            "id": "rim_notch",
            "kind": "rim_notch",
            "theta_center": 0.28,
            "theta_half_span": 0.30,
            "z_center": 0.945,
            "z_half_span": 0.064,
            "z_max": 1.008,
            "boundary_wobble": 0.13,
            "phase": float(rng.uniform(0.0, 2.0 * math.pi)),
        },
        {
            "id": "belly_spall",
            "kind": "belly_spall",
            "theta_center": 2.24,
            "theta_half_span": 0.34,
            "z_center": 0.46,
            "z_half_span": 0.115,
            "boundary_wobble": 0.12,
            "phase": float(rng.uniform(0.0, 2.0 * math.pi)),
        },
    ]
    masks, hole_meta = _hole_masks(complete.vertices, complete.faces, hole_specs)
    removed_mask = np.zeros(complete.face_count, dtype=bool)
    for mask in masks.values():
        removed_mask |= mask

    scan_faces = complete.faces[~removed_mask].copy()
    scan = Mesh(complete.vertices.copy(), scan_faces, name="scan_with_defects")
    loops = extract_boundary_loops(scan.faces, scan.vertices)
    _populate_hole_vertex_cache(complete.faces, hole_meta)
    loop_records = _assign_loops_to_holes(loops, hole_meta, scan.vertices)

    symmetry = dict(config["symmetry"])
    symmetry.update(
        {
            "matrix_row_major": _symmetry_matrix(config).tolist(),
            "mapping_name": "reflection_across_vertical_plane_through_axis",
            "description": "竖直对称轴所在平面的镜像变换，用于从完整侧取样补片",
            "axis_unit": unit_vector(np.asarray(symmetry["axis"], dtype=np.float64)).tolist(),
        }
    )

    complete_descriptor = write_mesh_binary(
        out_dir,
        "complete",
        complete.vertices,
        complete.faces,
        extra={"role": "analytic ground-truth undamaged shell"},
    )
    scan_descriptor = write_mesh_binary(
        out_dir,
        "scan",
        scan.vertices,
        scan.faces,
        extra={
            "role": "input scan with missing face regions",
            "hole_count": len(loops),
            "complete_mesh": complete_descriptor["stem"],
        },
    )

    displacement_manifest = _generate_displacement_maps(
        out_dir / "displacement_maps",
        list(sample_config["displacement_resolutions"]),
        seed,
    )

    cameras = {
        "render_size": int(sample_config["render_size"]),
        "supersample": int(config["rendering"].get("supersample", 2)),
        "views": config["rendering"]["views"],
        "lights": config["rendering"]["lights"],
        "ambient": config["rendering"]["ambient"],
        "background": {"top": [0.045, 0.052, 0.058], "bottom": [0.012, 0.014, 0.017]},
    }
    write_json(out_dir / "symmetry.json", symmetry)
    write_json(out_dir / "cameras.json", cameras)

    stats = {
        "vertex_count": scan.vertex_count,
        "face_count": scan.face_count,
        "removed_face_count": int(removed_mask.sum()),
        "boundary_loop_count": len(loops),
        "bounds_min": scan.vertices.min(axis=0).tolist(),
        "bounds_max": scan.vertices.max(axis=0).tolist(),
        "surface_area": float(triangle_areas(scan.vertices, scan.faces).sum()),
    }
    truth = {
        "format": "ceramic-restoration truth v1",
        "seed": seed,
        "generator": "closed parametric vessel of revolution with two missing face regions",
        "mesh_counts": stats,
        "axis": symmetry,
        "holes": hole_meta,
        "boundary_loops": loop_records,
        "displacement_truth": {
            "field_formula": "motif + grain - stamped ridge; see generator.displacement_field",
            "resolutions": displacement_manifest["resolutions"],
            "value_range": displacement_manifest["value_range"],
            "phases": displacement_manifest["field_phases"],
            "samples": [
                {
                    "u": 0.125,
                    "v": 0.25,
                    "values": {
                        str(resolution): float(
                            displacement_field(
                                np.array([0.125]),
                                np.array([0.25]),
                                displacement_manifest["field_phases"],
                            )[0]
                        )
                        for resolution in displacement_manifest["resolutions"]
                    },
                },
                {
                    "u": 0.625,
                    "v": 0.75,
                    "values": {
                        str(resolution): float(
                            displacement_field(
                                np.array([0.625]),
                                np.array([0.75]),
                                displacement_manifest["field_phases"],
                            )[0]
                        )
                        for resolution in displacement_manifest["resolutions"]
                    },
                },
            ],
        },
        "complete_mesh_sha256": complete_descriptor["vertex_sha256"] + complete_descriptor["face_sha256"],
    }
    write_json(out_dir / "truth.json", truth)

    file_manifest = {}
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            file_manifest[str(path.relative_to(out_dir))] = {
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
    manifest = {
        "format": "ceramic-restoration sample v1",
        "seed": seed,
        "mesh": scan_descriptor,
        "complete_mesh": complete_descriptor,
        "symmetry_file": "symmetry.json",
        "cameras_file": "cameras.json",
        "displacement_manifest": "displacement_maps/displacement_manifest.json",
        "truth_file": "truth.json",
        "files": file_manifest,
        "content_sha256": stable_hash(file_manifest),
    }
    write_json(out_dir / "manifest.json", manifest)
    return manifest


def default_generator_config() -> dict:
    return clone_config(DEFAULT_CONFIG)
