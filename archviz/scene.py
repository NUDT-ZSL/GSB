"""Scene model, flexible loader, and stable validation."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    E_CAMERA_SEQUENCE_EMPTY,
    E_CAMERA_VALUE_INVALID,
    E_LIGHT_INTENSITY_NEGATIVE,
    E_LIGHT_VALUE_INVALID,
    E_MATERIAL_DIFFUSE_RANGE,
    E_MATERIAL_VALUE_RANGE,
    E_MESH_ARRAY_INVALID,
    E_PROBE_SPACING_INVALID,
    E_SCENE_FORMAT,
    fail,
)
from .io import load_array, read_json


def _vec3(value: Any, field: str) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        fail(E_SCENE_FORMAT, field, "Expected a numeric 3-vector", value)
    if array.shape != (3,) or not np.all(np.isfinite(array)):
        fail(E_SCENE_FORMAT, field, "Expected a finite numeric 3-vector", value)
    return array


def _finite(value: Any, field: str, default: float | None = None) -> float:
    if value is None and default is not None:
        return float(default)
    try:
        result = float(value)
    except (TypeError, ValueError):
        fail(E_SCENE_FORMAT, field, "Expected a finite number", value)
    if not math.isfinite(result):
        fail(E_SCENE_FORMAT, field, "Expected a finite number", value)
    return result


@dataclass
class Material:
    id: str
    diffuse: np.ndarray
    metallic: float = 0.0
    roughness: float = 0.8
    ior: float = 1.5


@dataclass
class Mesh:
    id: str
    kind: str
    material_id: str
    vertices: np.ndarray
    indices: np.ndarray
    normals: np.ndarray
    name: str = ""

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        return self.vertices.min(axis=0), self.vertices.max(axis=0)


@dataclass
class AreaLight:
    id: str
    position: np.ndarray
    size: np.ndarray
    normal: np.ndarray
    intensity: float
    color_temperature: float
    rgb: np.ndarray = field(default_factory=lambda: np.ones(3))


@dataclass
class Camera:
    id: str
    position: np.ndarray
    target: np.ndarray
    up: np.ndarray
    fov_degrees: float
    reference: str | None = None


@dataclass
class Scene:
    scene_id: str
    seed: int
    resolution: tuple[int, int]
    background: np.ndarray
    materials: dict[str, Material]
    meshes: list[Mesh]
    lights: list[AreaLight]
    cameras: list[Camera]
    probe_spacing: float
    cache_radius: float
    cache_normal_degrees: float
    cache_stride: int
    cache_directions: int
    probe_directions: int
    probe_cells: int
    indirect_samples: int
    reference_directions: int
    light_samples_preview: int
    light_samples_reference: int
    environment_radiance: np.ndarray
    indirect_max_distance: float
    settings: dict[str, Any] = field(default_factory=dict)
    source_path: Path | None = None

    @property
    def height(self) -> int:
        return self.resolution[0]

    @property
    def width(self) -> int:
        return self.resolution[1]

    def bounds(self) -> tuple[np.ndarray, np.ndarray]:
        mins = np.array([np.inf, np.inf, np.inf], dtype=np.float64)
        maxs = np.array([-np.inf, -np.inf, -np.inf], dtype=np.float64)
        for mesh in self.meshes:
            lo, hi = mesh.bounds()
            mins = np.minimum(mins, lo)
            maxs = np.maximum(maxs, hi)
        return mins, maxs

    def triangle_data(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        vertices = []
        mesh_indices = []
        material_indices = []
        material_ids = list(self.materials)
        material_lookup = {material_id: i for i, material_id in enumerate(material_ids)}
        for mesh_index, mesh in enumerate(self.meshes):
            vertices.append(mesh.vertices[mesh.indices])
            mesh_indices.append(np.full(len(mesh.indices), mesh_index, dtype=np.int32))
            material_indices.append(
                np.full(
                    len(mesh.indices),
                    material_lookup[mesh.material_id],
                    dtype=np.int32,
                )
            )
        if not vertices:
            return (
                np.empty((0, 3, 3), dtype=np.float64),
                np.empty(0, dtype=np.int32),
                np.empty(0, dtype=np.int32),
                np.empty((0, 3), dtype=np.float64),
            )
        triangles = np.concatenate(vertices, axis=0).astype(np.float64)
        mesh_index = np.concatenate(mesh_indices, axis=0)
        material_index = np.concatenate(material_indices, axis=0)
        edge1 = triangles[:, 1] - triangles[:, 0]
        edge2 = triangles[:, 2] - triangles[:, 0]
        normals = np.cross(edge1, edge2)
        lengths = np.linalg.norm(normals, axis=1)
        lengths[lengths < 1e-15] = 1.0
        normals /= lengths[:, None]
        return triangles, mesh_index, material_index, normals

    def clone(self) -> "Scene":
        return copy.deepcopy(self)


def _parse_material(material_id: str, raw: Any, field: str) -> Material:
    if not isinstance(raw, dict):
        fail(E_SCENE_FORMAT, field, "Material must be an object")
    diffuse = _vec3(raw.get("diffuse", raw.get("albedo")), f"{field}.diffuse")
    if np.any(diffuse < 0.0) or np.any(diffuse > 1.0):
        fail(
            E_MATERIAL_DIFFUSE_RANGE,
            f"{field}.diffuse",
            "Material diffuse reflectance must be in [0, 1]",
            diffuse.tolist(),
        )
    metallic = _finite(raw.get("metallic", 0.0), f"{field}.metallic")
    roughness = _finite(raw.get("roughness", 0.8), f"{field}.roughness")
    ior = _finite(raw.get("ior", 1.5), f"{field}.ior")
    if not 0.0 <= metallic <= 1.0:
        fail(E_MATERIAL_VALUE_RANGE, f"{field}.metallic", "Metallic must be in [0, 1]")
    if not 0.0 <= roughness <= 1.0:
        fail(E_MATERIAL_VALUE_RANGE, f"{field}.roughness", "Roughness must be in [0, 1]")
    if not 1.0 <= ior <= 3.0:
        fail(E_MATERIAL_VALUE_RANGE, f"{field}.ior", "IOR must be in [1, 3]")
    return Material(
        id=material_id,
        diffuse=diffuse,
        metallic=metallic,
        roughness=roughness,
        ior=ior,
    )


def _parse_mesh(raw: Any, index: int, base_dir: Path, materials: dict[str, Material]) -> Mesh:
    field = f"$.meshes[{index}]"
    if not isinstance(raw, dict):
        fail(E_SCENE_FORMAT, field, "Mesh must be an object")
    mesh_id = raw.get("id", f"mesh_{index:03d}")
    if not isinstance(mesh_id, str) or not mesh_id:
        fail(E_SCENE_FORMAT, f"{field}.id", "Mesh id must be a non-empty string")
    material_id = raw.get("material", raw.get("material_id"))
    if material_id not in materials:
        fail(
            E_SCENE_FORMAT,
            f"{field}.material",
            f"Unknown material id: {material_id!r}",
            material_id,
        )
    vertex_spec = raw.get("vertices", raw.get("positions"))
    index_spec = raw.get("indices", raw.get("triangles"))
    if vertex_spec is None or index_spec is None:
        fail(E_SCENE_FORMAT, field, "Mesh requires vertices and triangle indices")
    vertices = np.asarray(load_array(vertex_spec, base_dir, f"{field}.vertices"), dtype=np.float64)
    indices = np.asarray(load_array(index_spec, base_dir, f"{field}.indices"), dtype=np.int64)
    if vertices.ndim != 2 or vertices.shape[1] != 3 or len(vertices) < 3:
        fail(E_MESH_ARRAY_INVALID, f"{field}.vertices", "Vertices must have shape [N, 3]")
    if indices.ndim != 2 or indices.shape[1] != 3 or len(indices) == 0:
        fail(E_MESH_ARRAY_INVALID, f"{field}.indices", "Indices must have shape [T, 3]")
    if np.any(indices < 0) or np.any(indices >= len(vertices)):
        fail(E_MESH_ARRAY_INVALID, f"{field}.indices", "Triangle index is out of range")
    if not np.all(np.isfinite(vertices)):
        fail(E_MESH_ARRAY_INVALID, f"{field}.vertices", "Vertices contain non-finite values")
    normal_spec = raw.get("normals")
    if normal_spec is None:
        normals = np.zeros_like(vertices)
        accum = np.zeros_like(vertices)
        tri = vertices[indices]
        face_normals = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
        for corner in range(3):
            np.add.at(accum, indices[:, corner], face_normals)
        lengths = np.linalg.norm(accum, axis=1)
        lengths[lengths < 1e-15] = 1.0
        normals = accum / lengths[:, None]
    else:
        normals = np.asarray(
            load_array(normal_spec, base_dir, f"{field}.normals"), dtype=np.float64
        )
        if normals.shape != vertices.shape:
            fail(E_MESH_ARRAY_INVALID, f"{field}.normals", "Normals must match [N, 3]")
        lengths = np.linalg.norm(normals, axis=1)
        if np.any(lengths < 1e-12):
            fail(E_MESH_ARRAY_INVALID, f"{field}.normals", "Normals must be non-zero")
        normals = normals / lengths[:, None]
    return Mesh(
        id=mesh_id,
        name=str(raw.get("name", mesh_id)),
        kind=str(raw.get("kind", "generic")),
        material_id=material_id,
        vertices=vertices,
        indices=indices,
        normals=normals,
    )


def color_temperature_rgb(kelvin: float) -> np.ndarray:
    """Tanner Helland's deterministic black-body approximation."""

    temperature = float(np.clip(kelvin, 1000.0, 40000.0)) / 100.0
    if temperature <= 66.0:
        red = 255.0
        green = 99.4708025861 * math.log(temperature) - 161.1195681661
        blue = 0.0 if temperature <= 19.0 else (
            138.5177312231 * math.log(temperature - 10.0) - 305.0447927307
        )
    else:
        red = 329.698727446 * math.pow(temperature - 60.0, -0.1332047592)
        green = 288.1221695283 * math.pow(temperature - 60.0, -0.0755148492)
        blue = 255.0
    rgb = np.clip(np.array([red, green, blue]) / 255.0, 0.0, 1.0)
    maximum = float(rgb.max())
    return rgb / maximum if maximum > 0 else np.ones(3)


def _parse_light(raw: Any, index: int) -> AreaLight:
    field = f"$.lights[{index}]"
    if not isinstance(raw, dict):
        fail(E_SCENE_FORMAT, field, "Light must be an object")
    light_id = raw.get("id", f"light_{index:03d}")
    if not isinstance(light_id, str) or not light_id:
        fail(E_SCENE_FORMAT, f"{field}.id", "Light id must be a non-empty string")
    position = _vec3(raw.get("position"), f"{field}.position")
    size_raw = raw.get("size", [1.0, 1.0])
    size = np.asarray(size_raw, dtype=np.float64)
    if size.shape != (2,) or not np.all(np.isfinite(size)) or np.any(size < 0):
        fail(E_LIGHT_VALUE_INVALID, f"{field}.size", "Light size must be a finite [w, h]")
    normal = _vec3(raw.get("normal", [0.0, -1.0, 0.0]), f"{field}.normal")
    normal_length = float(np.linalg.norm(normal))
    if normal_length < 1e-12:
        fail(E_LIGHT_VALUE_INVALID, f"{field}.normal", "Light normal must be non-zero")
    normal /= normal_length
    intensity = _finite(raw.get("intensity"), f"{field}.intensity")
    if intensity < 0.0:
        fail(
            E_LIGHT_INTENSITY_NEGATIVE,
            f"{field}.intensity",
            "Light intensity must not be negative",
            intensity,
        )
    color_temperature = _finite(
        raw.get("color_temperature", raw.get("temperature", 5000.0)),
        f"{field}.color_temperature",
    )
    if color_temperature <= 0.0:
        fail(
            E_LIGHT_VALUE_INVALID,
            f"{field}.color_temperature",
            "Color temperature must be positive",
        )
    rgb = color_temperature_rgb(color_temperature)
    explicit_color = raw.get("color")
    if explicit_color is not None:
        candidate = _vec3(explicit_color, f"{field}.color")
        if np.any(candidate < 0.0):
            fail(E_LIGHT_VALUE_INVALID, f"{field}.color", "Light color must be non-negative")
        rgb = candidate / max(float(candidate.max()), 1e-12)
    return AreaLight(
        id=light_id,
        position=position,
        size=size,
        normal=normal,
        intensity=intensity,
        color_temperature=color_temperature,
        rgb=rgb,
    )


def _parse_camera(raw: Any, index: int, default_fov: float) -> Camera:
    field = f"$.cameras[{index}]"
    if not isinstance(raw, dict):
        fail(E_SCENE_FORMAT, field, "Camera must be an object")
    camera_id = raw.get("id", f"view_{index:03d}")
    if not isinstance(camera_id, str) or not camera_id:
        fail(E_SCENE_FORMAT, f"{field}.id", "Camera id must be a non-empty string")
    position = _vec3(raw.get("position"), f"{field}.position")
    target = _vec3(raw.get("target", raw.get("look_at")), f"{field}.target")
    if np.linalg.norm(target - position) < 1e-9:
        fail(E_CAMERA_VALUE_INVALID, f"{field}.target", "Camera target equals camera position")
    up = _vec3(raw.get("up", [0.0, 1.0, 0.0]), f"{field}.up")
    if np.linalg.norm(up) < 1e-12:
        fail(E_CAMERA_VALUE_INVALID, f"{field}.up", "Camera up vector must be non-zero")
    fov = _finite(
        raw.get("fov_degrees", raw.get("fov", default_fov)),
        f"{field}.fov_degrees",
    )
    if not 0.0 < fov < 180.0:
        fail(E_CAMERA_VALUE_INVALID, f"{field}.fov_degrees", "FOV must be in (0, 180)")
    reference = raw.get("reference")
    if reference is not None and not isinstance(reference, str):
        fail(E_SCENE_FORMAT, f"{field}.reference", "Reference image path must be a string")
    return Camera(camera_id, position, target, up, fov, reference)


def _parse_resolution(raw: Any, settings: dict[str, Any]) -> tuple[int, int]:
    value = raw if raw is not None else settings.get("resolution", [72, 96])
    if isinstance(value, dict):
        height = value.get("height", value.get("h"))
        width = value.get("width", value.get("w"))
    else:
        try:
            height, width = int(value[0]), int(value[1])
        except (TypeError, ValueError, IndexError):
            fail(E_SCENE_FORMAT, "$.resolution", "Resolution must be [height, width]")
    if height <= 0 or width <= 0 or height > 4096 or width > 4096:
        fail(E_SCENE_FORMAT, "$.resolution", "Resolution must be within 1..4096")
    return int(height), int(width)


def scene_from_dict(raw: dict[str, Any], source_path: Path | None = None) -> Scene:
    if not isinstance(raw, dict):
        fail(E_SCENE_FORMAT, "$", "Scene JSON root must be an object")
    base_dir = source_path.parent if source_path is not None else Path.cwd()
    settings = raw.get("settings", {})
    if not isinstance(settings, dict):
        fail(E_SCENE_FORMAT, "$.settings", "Settings must be an object")

    materials_raw = raw.get("materials")
    if not isinstance(materials_raw, dict) or not materials_raw:
        fail(E_SCENE_FORMAT, "$.materials", "Scene requires a non-empty materials object")
    materials: dict[str, Material] = {}
    for material_id in sorted(materials_raw):
        materials[material_id] = _parse_material(
            material_id, materials_raw[material_id], f"$.materials.{material_id}"
        )

    meshes_raw = raw.get("meshes")
    if not isinstance(meshes_raw, list) or not meshes_raw:
        fail(E_SCENE_FORMAT, "$.meshes", "Scene requires a non-empty mesh list")
    meshes = [
        _parse_mesh(item, index, base_dir, materials)
        for index, item in enumerate(meshes_raw)
    ]

    lights_raw = raw.get("lights", [])
    if not isinstance(lights_raw, list):
        fail(E_SCENE_FORMAT, "$.lights", "Lights must be a list")
    lights = [_parse_light(item, index) for index, item in enumerate(lights_raw)]

    cameras_raw = raw.get("cameras") or raw.get("views")
    if not isinstance(cameras_raw, list) or len(cameras_raw) == 0:
        fail(E_CAMERA_SEQUENCE_EMPTY, "$.cameras", "Camera sequence must not be empty")
    default_fov = _finite(settings.get("fov_degrees", 58.0), "$.settings.fov_degrees")
    cameras = [
        _parse_camera(item, index, default_fov)
        for index, item in enumerate(cameras_raw)
    ]
    references_raw = raw.get("references", raw.get("reference_images"))
    if isinstance(references_raw, dict):
        for camera in cameras:
            if camera.id in references_raw and isinstance(references_raw[camera.id], str):
                camera.reference = references_raw[camera.id]
    camera_ids = [camera.id for camera in cameras]
    if len(set(camera_ids)) != len(camera_ids):
        fail(E_SCENE_FORMAT, "$.cameras", "Camera ids must be unique")

    probe_spacing = _finite(
        raw.get("probe_spacing", settings.get("probe_spacing", 0.8)),
        "$.probe_spacing",
    )
    if probe_spacing <= 0.0:
        fail(
            E_PROBE_SPACING_INVALID,
            "$.probe_spacing",
            "Probe spacing must be greater than zero",
            probe_spacing,
        )

    background = _vec3(
        raw.get("background", settings.get("background", [0.012, 0.016, 0.024])),
        "$.background",
    )
    environment = _vec3(
        raw.get(
            "environment_radiance",
            settings.get("environment_radiance", [0.035, 0.045, 0.065]),
        ),
        "$.environment_radiance",
    )
    if np.any(environment < 0.0):
        fail(E_SCENE_FORMAT, "$.environment_radiance", "Environment must be non-negative")

    cache_radius = _finite(settings.get("cache_radius", 0.28), "$.settings.cache_radius")
    cache_normal_degrees = _finite(
        settings.get("cache_normal_degrees", 22.0),
        "$.settings.cache_normal_degrees",
    )
    cache_stride = int(settings.get("cache_stride", 2))
    cache_directions = int(settings.get("cache_directions", 16))
    probe_directions = int(settings.get("probe_directions", 12))
    probe_cells = int(settings.get("probe_cells", 8))
    indirect_samples = int(settings.get("indirect_samples", 16))
    reference_directions = int(settings.get("reference_directions", 36))
    light_samples_preview = int(settings.get("light_samples_preview", 4))
    light_samples_reference = int(settings.get("light_samples_reference", 9))
    indirect_max_distance = _finite(
        settings.get("indirect_max_distance", 6.0),
        "$.settings.indirect_max_distance",
    )
    if cache_radius <= 0 or cache_normal_degrees <= 0 or cache_stride <= 0:
        fail(E_SCENE_FORMAT, "$.settings", "Cache radius/angle/stride must be positive")
    if cache_directions <= 0 or probe_directions <= 0 or indirect_samples <= 0:
        fail(E_SCENE_FORMAT, "$.settings", "Sampling counts must be positive")
    if probe_cells <= 0 or light_samples_preview <= 0 or light_samples_reference <= 0:
        fail(E_SCENE_FORMAT, "$.settings", "Sampling counts must be positive")
    if indirect_max_distance <= 0.0:
        fail(E_SCENE_FORMAT, "$.settings.indirect_max_distance", "Must be positive")

    scene = Scene(
        scene_id=str(raw.get("scene_id", raw.get("id", "scene"))),
        seed=int(raw.get("seed", 0)),
        resolution=_parse_resolution(raw.get("resolution"), settings),
        background=background,
        materials=materials,
        meshes=meshes,
        lights=lights,
        cameras=cameras,
        probe_spacing=probe_spacing,
        cache_radius=cache_radius,
        cache_normal_degrees=cache_normal_degrees,
        cache_stride=cache_stride,
        cache_directions=cache_directions,
        probe_directions=probe_directions,
        probe_cells=probe_cells,
        indirect_samples=indirect_samples,
        reference_directions=reference_directions,
        light_samples_preview=light_samples_preview,
        light_samples_reference=light_samples_reference,
        environment_radiance=environment,
        indirect_max_distance=indirect_max_distance,
        settings=settings,
        source_path=source_path,
    )
    validate_scene(scene)
    return scene


def load_scene(path: str | Path) -> Scene:
    scene_path = Path(path).resolve()
    raw = read_json(scene_path)
    return scene_from_dict(raw, scene_path)


def validate_scene(scene: Scene) -> None:
    """Re-run invariant checks on programmatically constructed scenes."""

    if not scene.cameras:
        fail(E_CAMERA_SEQUENCE_EMPTY, "$.cameras", "Camera sequence must not be empty")
    if not scene.meshes:
        fail(E_SCENE_FORMAT, "$.meshes", "Scene requires at least one mesh")
    if not scene.materials:
        fail(E_SCENE_FORMAT, "$.materials", "Scene requires at least one material")
    if scene.probe_spacing <= 0.0:
        fail(E_PROBE_SPACING_INVALID, "$.probe_spacing", "Probe spacing must be positive")
    for index, material in enumerate(scene.materials.values()):
        if (
            material.diffuse.shape != (3,)
            or np.any(material.diffuse < 0.0)
            or np.any(material.diffuse > 1.0)
        ):
            fail(
                E_MATERIAL_DIFFUSE_RANGE,
                f"$.materials.{material.id}.diffuse",
                "Material diffuse reflectance must be in [0, 1]",
            )
        if not 0.0 <= material.metallic <= 1.0:
            fail(
                E_MATERIAL_VALUE_RANGE,
                f"$.materials.{material.id}.metallic",
                "Material metallic must be in [0, 1]",
            )
        if not 0.0 <= material.roughness <= 1.0:
            fail(
                E_MATERIAL_VALUE_RANGE,
                f"$.materials.{material.id}.roughness",
                "Material roughness must be in [0, 1]",
            )
        if not 1.0 <= material.ior <= 3.0:
            fail(
                E_MATERIAL_VALUE_RANGE,
                f"$.materials.{material.id}.ior",
                "Material IOR must be in [1, 3]",
            )
    for index, light in enumerate(scene.lights):
        if light.intensity < 0.0:
            fail(
                E_LIGHT_INTENSITY_NEGATIVE,
                f"$.lights[{index}].intensity",
                "Light intensity must not be negative",
            )
    for index, mesh in enumerate(scene.meshes):
        if mesh.material_id not in scene.materials:
            fail(
                E_SCENE_FORMAT,
                f"$.meshes[{index}].material",
                f"Unknown material id: {mesh.material_id}",
            )


def scene_reference_path(scene: Scene, camera: Camera) -> Path | None:
    if camera.reference is not None:
        base = scene.source_path.parent if scene.source_path is not None else Path.cwd()
        return (base / camera.reference).resolve()
    if scene.source_path is not None:
        candidate = scene.source_path.parent / "reference" / f"{camera.id}.npy"
        if candidate.exists():
            return candidate
    return None
