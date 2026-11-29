"""Deterministic architectural demo scene generator."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .geometry import Geometry
from .io import atomic_output_dir, write_json, write_npy
from .reference import render_references
from .scene import load_scene


def _box_geometry(
    center: np.ndarray,
    size: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    center = np.asarray(center, dtype=np.float64)
    half = np.asarray(size, dtype=np.float64) * 0.5
    vertices: list[list[float]] = []
    normals: list[list[float]] = []
    triangles: list[list[int]] = []

    def add_face(axis: int, sign: int) -> None:
        normal = np.zeros(3)
        normal[axis] = float(sign)
        u_axis = (axis + 1) % 3
        v_axis = (axis + 2) % 3
        base = len(vertices)
        for du, dv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            point = center.copy()
            point[axis] += sign * half[axis]
            point[u_axis] += du * half[u_axis]
            point[v_axis] += dv * half[v_axis]
            vertices.append(point.tolist())
            normals.append(normal.tolist())
        triangles.extend(
            [
                [base, base + 1, base + 2],
                [base, base + 2, base + 3],
            ]
        )

    for axis in range(3):
        add_face(axis, -1)
        add_face(axis, 1)
    return (
        np.asarray(vertices, dtype=np.float32),
        np.asarray(triangles, dtype=np.int32),
        np.asarray(normals, dtype=np.float32),
    )


def _quad_geometry(
    corners: list[list[float]],
    normal: list[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    vertices = np.asarray(corners, dtype=np.float32)
    normals = np.tile(np.asarray(normal, dtype=np.float32), (4, 1))
    triangles = np.asarray([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    return vertices, triangles, normals


def _save_mesh(
    out_dir: Path,
    mesh_id: str,
    kind: str,
    material: str,
    vertices: np.ndarray,
    indices: np.ndarray,
    normals: np.ndarray,
    mesh_payloads: list[dict],
) -> None:
    array_dir = out_dir / "arrays"
    vertex_name = f"{mesh_id}.vertices.npy"
    index_name = f"{mesh_id}.indices.npy"
    normal_name = f"{mesh_id}.normals.npy"
    write_npy(array_dir / vertex_name, vertices.astype(np.float32))
    write_npy(array_dir / index_name, indices.astype(np.int32))
    write_npy(array_dir / normal_name, normals.astype(np.float32))
    mesh_payloads.append(
        {
            "id": mesh_id,
            "name": mesh_id.replace("_", " "),
            "kind": kind,
            "material": material,
            "vertices": {"path": f"arrays/{vertex_name}"},
            "indices": {"path": f"arrays/{index_name}"},
            "normals": {"path": f"arrays/{normal_name}"},
        }
    )


def build_scene_payload(seed: int, resolution: tuple[int, int]) -> dict:
    rng = np.random.default_rng(int(seed) & 0x7FFFFFFF)
    wall_tint = 0.03 * rng.uniform(-1.0, 1.0, size=3)
    wall = np.clip(np.array([0.72, 0.64, 0.52]) + wall_tint, 0.05, 0.95)
    return {
        "schema_version": 1,
        "scene_id": f"archviz_seed_{int(seed)}",
        "seed": int(seed),
        "resolution": list(resolution),
        "background": [0.008, 0.011, 0.018],
        "environment_radiance": [0.035, 0.045, 0.067],
        "probe_spacing": 0.72,
        "materials": {
            "mat_wall": {
                "diffuse": [round(float(v), 6) for v in wall],
                "metallic": 0.0,
                "roughness": 0.86,
                "ior": 1.5,
            },
            "mat_floor": {
                "diffuse": [0.56, 0.43, 0.31],
                "metallic": 0.0,
                "roughness": 0.72,
                "ior": 1.5,
            },
            "mat_ceiling": {
                "diffuse": [0.84, 0.83, 0.79],
                "metallic": 0.0,
                "roughness": 0.9,
                "ior": 1.5,
            },
            "mat_wood": {
                "diffuse": [0.43, 0.25, 0.13],
                "metallic": 0.0,
                "roughness": 0.48,
                "ior": 1.5,
            },
            "mat_sofa": {
                "diffuse": [0.18, 0.29, 0.32],
                "metallic": 0.0,
                "roughness": 0.92,
                "ior": 1.5,
            },
            "mat_metal": {
                "diffuse": [0.48, 0.51, 0.55],
                "metallic": 0.78,
                "roughness": 0.3,
                "ior": 2.1,
            },
            "mat_glass": {
                "diffuse": [0.12, 0.21, 0.27],
                "metallic": 0.12,
                "roughness": 0.08,
                "ior": 1.52,
            },
        },
        "lights": [
            {
                "id": "ceiling_softbox",
                "type": "area",
                "position": [0.0, 2.94, 0.0],
                "size": [2.3, 1.7],
                "normal": [0.0, -1.0, 0.0],
                "intensity": 3.6,
                "color_temperature": 5100,
            },
            {
                "id": "window_fill",
                "type": "area",
                "position": [2.2, 1.85, 2.72],
                "size": [1.7, 1.15],
                "normal": [-0.35, -0.15, -1.0],
                "intensity": 2.1,
                "color_temperature": 4100,
            },
        ],
        "cameras": [
            {
                "id": "living_room",
                "position": [0.2, 1.58, -2.45],
                "target": [-0.4, 1.2, 1.6],
                "up": [0.0, 1.0, 0.0],
                "fov_degrees": 61.0,
                "reference": "reference/living_room.npy",
            },
            {
                "id": "sofa_detail",
                "position": [3.15, 1.62, 0.35],
                "target": [0.85, 0.78, -1.25],
                "up": [0.0, 1.0, 0.0],
                "fov_degrees": 56.0,
                "reference": "reference/sofa_detail.npy",
            },
            {
                "id": "window_corner",
                "position": [-2.9, 1.5, -2.4],
                "target": [2.5, 1.15, 2.2],
                "up": [0.0, 1.0, 0.0],
                "fov_degrees": 59.0,
                "reference": "reference/window_corner.npy",
            },
        ],
        "settings": {
            "fov_degrees": 58.0,
            "cache_radius": 0.28,
            "cache_normal_degrees": 22.0,
            "cache_stride": 2,
            "cache_directions": 16,
            "probe_directions": 12,
            "probe_cells": 8,
            "indirect_samples": 16,
            "reference_directions": 36,
            "light_samples_preview": 4,
            "light_samples_reference": 9,
            "indirect_max_distance": 5.5,
        },
    }


def _populate_meshes(out_dir: Path, payload: dict) -> None:
    meshes: list[dict] = []
    _save_mesh(
        out_dir,
        "floor",
        "floor",
        "mat_floor",
        *_box_geometry(np.array([0.0, -0.06, 0.0]), np.array([8.0, 0.12, 6.0])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "ceiling",
        "ceiling",
        "mat_ceiling",
        *_box_geometry(np.array([0.0, 3.06, 0.0]), np.array([8.0, 0.12, 6.0])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "wall_left",
        "wall",
        "mat_wall",
        *_box_geometry(np.array([-4.06, 1.5, 0.0]), np.array([0.12, 3.0, 6.0])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "wall_right",
        "wall",
        "mat_wall",
        *_box_geometry(np.array([4.06, 1.5, 0.0]), np.array([0.12, 3.0, 6.0])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "wall_back",
        "wall",
        "mat_wall",
        *_box_geometry(np.array([0.0, 1.5, -3.06]), np.array([8.0, 3.0, 0.12])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "wall_window",
        "wall",
        "mat_wall",
        *_box_geometry(np.array([0.0, 1.5, 3.06]), np.array([8.0, 3.0, 0.12])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "curtain_glass",
        "glass",
        "mat_glass",
        *_quad_geometry(
            [
                [-3.45, 0.15, 2.965],
                [3.45, 0.15, 2.965],
                [3.45, 2.82, 2.965],
                [-3.45, 2.82, 2.965],
            ],
            [0.0, 0.0, -1.0],
        ),
        meshes,
    )
    _save_mesh(
        out_dir,
        "coffee_table",
        "furniture",
        "mat_wood",
        *_box_geometry(np.array([-0.9, 0.38, 0.25]), np.array([1.85, 0.12, 0.95])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "table_base",
        "furniture",
        "mat_metal",
        *_box_geometry(np.array([-0.9, 0.18, 0.25]), np.array([0.18, 0.36, 0.7])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "sofa",
        "furniture",
        "mat_sofa",
        *_box_geometry(np.array([1.85, 0.48, -1.25]), np.array([2.2, 0.72, 0.92])),
        meshes,
    )
    _save_mesh(
        out_dir,
        "cabinet",
        "furniture",
        "mat_wood",
        *_box_geometry(np.array([2.95, 0.9, 1.55]), np.array([1.15, 1.8, 0.48])),
        meshes,
    )
    payload["meshes"] = meshes


def generate_demo_scene(
    out_dir: str | Path,
    seed: int = 20261130,
    resolution: tuple[int, int] = (72, 96),
) -> Path:
    final = Path(out_dir)
    with atomic_output_dir(final) as staging:
        payload = build_scene_payload(seed, resolution)
        _populate_meshes(staging, payload)
        write_json(staging / "scene.json", payload)
        scene = load_scene(staging / "scene.json")
        geometry = Geometry(scene)
        references = render_references(scene, geometry)
        for camera in scene.cameras:
            render = references[camera.id]
            reference_path = staging / "reference" / f"{camera.id}.npy"
            write_npy(reference_path, render.display.astype(np.float32))
            write_npy(
                staging / "reference" / f"{camera.id}.linear.npy",
                render.linear.astype(np.float32),
            )
        manifest = {
            "scene_id": scene.scene_id,
            "seed": scene.seed,
            "resolution": list(scene.resolution),
            "views": [camera.id for camera in scene.cameras],
            "reference": "higher-sample deterministic one-bounce path tracing",
            "generator": "archviz.generator",
        }
        write_json(staging / "dataset_manifest.json", manifest)
    return final / "scene.json"
