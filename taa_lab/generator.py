"""Deterministic analytic museum scene generator."""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import canonical_json, default_config, validate_config
from .errors import TaaError
from .imaging import connected_components
from .math3d import (
    intrinsics_from_projection,
    look_at,
    motion_vectors_for_points,
    perspective,
    rotate_x,
    rotate_y,
    translate,
    unproject_depth,
)


@dataclass(frozen=True)
class ObjectSpec:
    name: str
    half_width: float
    half_height: float
    kind: str


OBJECTS: tuple[ObjectSpec, ...] = (
    ObjectSpec("gallery_wall", 8.0, 4.5, "wall"),
    ObjectSpec("gallery_floor", 12.0, 12.0, "floor"),
    ObjectSpec("feature_wall", 2.2, 1.15, "feature_wall"),
    ObjectSpec("artifact", 0.48, 0.58, "artifact"),
    ObjectSpec("pedestal", 0.82, 0.56, "pedestal"),
    ObjectSpec("showcase_back", 1.12, 0.92, "showcase_back"),
    ObjectSpec("showcase_door", 0.48, 0.72, "showcase_door"),
    ObjectSpec("plaque", 0.36, 0.19, "plaque"),
    ObjectSpec("ceiling_light", 1.15, 0.32, "ceiling_light"),
)


def _object_model(index: int, config: dict[str, Any], frame: int) -> np.ndarray:
    open_value = float(config["showcase"]["open"][frame])
    slide = float(config["showcase"]["slide_x"][frame])
    if index == 0:
        return translate([0.0, 0.3, -2.8])
    if index == 1:
        return translate([0.0, -1.12, 1.5]) @ rotate_x(-90.0)
    if index == 2:
        return translate([0.0, 0.25, -0.68])
    if index == 3:
        return translate([0.0, 0.08, -0.08])
    if index == 4:
        return translate([0.0, -0.79, 0.05])
    if index == 5:
        return translate([0.0, 0.0, 0.36])
    if index == 6:
        return (
            translate([0.58 + slide + 0.92 * open_value, 0.0, 0.55])
            @ rotate_y(-7.0 * open_value)
        )
    if index == 7:
        return translate([1.17 + 0.25 * slide, 0.52, 0.31])
    if index == 8:
        return translate([0.0, 1.55, 0.2]) @ rotate_x(90.0)
    raise IndexError(index)


def _models_for_frame(config: dict[str, Any], frame: int) -> np.ndarray:
    return np.stack([_object_model(index, config, frame) for index in range(len(OBJECTS))], axis=0)


def _color_wall(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    panel = np.mod(np.floor((x + 8.0) / 1.42), 2.0)
    base = np.where(panel[:, None] < 1.0, [0.255, 0.292, 0.325], [0.305, 0.335, 0.360])
    groove = 1.0 - np.clip(np.minimum(np.mod(x + 8.0, 1.42), 1.42 - np.mod(x + 8.0, 1.42)) / 0.025, 0.0, 1.0)
    groove_y = 1.0 - np.clip(
        np.minimum(np.mod(y + 4.5, 1.08), 1.08 - np.mod(y + 4.5, 1.08)) / 0.022,
        0.0,
        1.0,
    )
    texture = 0.025 * np.sin(x * 4.3) * np.cos(y * 3.1)
    result = base + texture[..., None]
    result = result * (1.0 - 0.22 * np.maximum(groove, groove_y)[..., None])
    return result


def _color_floor(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    tile = np.mod(np.floor(x * 2.0) + np.floor(y * 2.0), 2.0)
    base = np.where(tile[:, None] < 1.0, [0.16, 0.18, 0.20], [0.205, 0.215, 0.225])
    gx = np.abs(np.mod(x * 2.0, 1.0) - 0.5)
    gy = np.abs(np.mod(y * 2.0, 1.0) - 0.5)
    grout = (gx > 0.475) | (gy > 0.475)
    base = np.where(grout[..., None], [0.07, 0.075, 0.08], base)
    sheen = 0.018 * np.sin((x + y) * 5.0)
    return base + sheen[..., None]


def _color_feature_wall(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 2.2
    ny = y / 1.15
    base = np.stack(
        [
            0.095 + 0.03 * nx,
            0.20 + 0.07 * (ny + 1.0) * 0.5,
            0.22 + 0.06 * (1.0 - ny) * 0.5,
        ],
        axis=-1,
    )
    frame_x = np.abs(np.abs(nx) - 0.82) < 0.035
    frame_y = np.abs(np.abs(ny) - 0.72) < 0.045
    frame = frame_x | frame_y
    base = np.where(frame[..., None], [0.55, 0.46, 0.25], base)
    bars = (np.mod(x * 7.0, 1.0) < 0.12) & (np.abs(nx) < 0.62) & (np.abs(ny) < 0.45)
    base = np.where(bars[..., None], [0.38, 0.31, 0.19], base)
    return base


def _color_artifact(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 0.48
    ny = y / 0.58
    radius = np.sqrt(nx * nx + ny * ny)
    angle = np.arctan2(ny, nx)
    base = np.stack(
        [
            0.58 + 0.16 * np.cos(radius * 17.0),
            0.42 + 0.12 * np.cos(radius * 17.0 + 1.1),
            0.15 + 0.08 * np.cos(angle * 6.0),
        ],
        axis=-1,
    )
    ring = np.abs(radius - 0.55) < 0.045
    base = np.where(ring[..., None], [0.94, 0.76, 0.28], base)
    jewel = radius < 0.24
    jewel_color = np.stack(
        [
            0.06 + 0.08 * (nx + 1.0) * 0.5,
            0.32 + 0.20 * (ny + 1.0) * 0.5,
            0.42 + 0.22 * (1.0 - radius),
        ],
        axis=-1,
    )
    base = np.where(jewel[..., None], jewel_color, base)
    border = (
        (np.abs(nx) > 0.94)
        | (np.abs(ny) > 0.94)
        | ((np.abs(nx) - 0.74) ** 2 + (np.abs(ny) - 0.76) ** 2 < 0.004)
    )
    base = np.where(border[..., None], [0.30, 0.19, 0.08], base)
    return np.clip(base, 0.0, 1.0)


def _color_pedestal(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    grain = 0.02 * np.sin(x * 38.0 + np.sin(y * 11.0))
    base = np.stack(
        [
            0.19 + grain,
            0.13 + 0.8 * grain,
            0.085 + 0.5 * grain,
        ],
        axis=-1,
    )
    top = y > 0.30
    base = np.where(top[..., None], [0.31, 0.23, 0.15], base)
    edge = np.minimum(0.82 - np.abs(x), 0.56 - np.abs(y))
    base = np.where((edge < 0.025)[..., None], [0.42, 0.31, 0.18], base)
    return base


def _color_showcase_back(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 1.12
    ny = y / 0.92
    base = np.stack(
        [
            0.045 + 0.025 * (nx + 1.0) * 0.5,
            0.075 + 0.045 * (1.0 - ny) * 0.5,
            0.085 + 0.055 * (nx + 1.0) * 0.5,
        ],
        axis=-1,
    )
    reflection = np.abs(nx + 0.18) < 0.055
    base = np.where(reflection[..., None], [0.20, 0.26, 0.29], base)
    shelf = np.abs(np.abs(ny) - 0.38) < 0.035
    base = np.where(shelf[..., None], [0.28, 0.24, 0.18], base)
    frame = np.abs(np.abs(nx) - 0.93) < 0.035
    base = np.where(frame[..., None], [0.38, 0.31, 0.22], base)
    return base


def _color_showcase_door(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 0.48
    ny = y / 0.72
    base = np.stack(
        [
            0.10 + 0.07 * (ny + 1.0) * 0.5,
            0.26 + 0.12 * (nx + 1.0) * 0.5,
            0.28 + 0.14 * (1.0 - ny) * 0.5,
        ],
        axis=-1,
    )
    iris = np.sqrt((nx + 0.04) ** 2 + (ny - 0.04) ** 2) < 0.28
    iris_color = np.stack(
        [
            0.16 + 0.08 * (nx + 1.0) * 0.5,
            0.55 + 0.22 * (ny + 1.0) * 0.5,
            0.58 + 0.18 * (1.0 - ny) * 0.5,
        ],
        axis=-1,
    )
    base = np.where(iris[..., None], iris_color, base)
    border = (np.abs(nx) > 0.90) | (np.abs(ny) > 0.92)
    base = np.where(border[..., None], [0.70, 0.54, 0.23], base)
    rails = (np.mod(x * 8.0, 1.0) < 0.08) & (np.abs(nx) < 0.88)
    base = np.where(rails[..., None], [0.74, 0.66, 0.45], base)
    return np.clip(base, 0.0, 1.0)


def _color_plaque(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 0.36
    ny = y / 0.19
    base = np.broadcast_to(np.array([0.74, 0.72, 0.65], dtype=np.float64), x.shape + (3,)).copy()
    border = (np.abs(nx) > 0.91) | (np.abs(ny) > 0.82)
    base = np.where(border[..., None], [0.22, 0.18, 0.12], base)
    bars = (
        ((np.mod(y * 32.0, 1.0) < 0.23) & (np.abs(nx) < 0.70))
        | ((np.abs(ny + 0.26) < 0.055) & (np.abs(nx) < 0.68))
        | ((np.abs(ny - 0.28) < 0.045) & (np.abs(nx - 0.20) < 0.48))
    )
    base = np.where(bars[..., None], [0.13, 0.12, 0.10], base)
    return base


def _color_ceiling_light(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    nx = x / 1.15
    edge = np.abs(np.abs(nx) - 0.91) < 0.045
    base = np.broadcast_to(np.array([1.0, 0.91, 0.70], dtype=np.float64), x.shape + (3,)).copy()
    base = base * (0.75 + 0.20 * np.cos(y * 12.0))[..., None]
    base = np.where(edge[..., None], [0.42, 0.37, 0.28], base)
    return np.clip(base, 0.0, 1.0)


def _shade(
    object_ids: np.ndarray,
    local_x: np.ndarray,
    local_y: np.ndarray,
    lighting: float,
    texture_phase: float,
) -> np.ndarray:
    flat_ids = object_ids.reshape(-1)
    flat_x = local_x.reshape(-1) + 0.19 * texture_phase
    flat_y = local_y.reshape(-1) + 0.13 * texture_phase
    output = np.zeros((flat_ids.size, 3), dtype=np.float64)
    shade_functions = {
        "wall": _color_wall,
        "floor": _color_floor,
        "feature_wall": _color_feature_wall,
        "artifact": _color_artifact,
        "pedestal": _color_pedestal,
        "showcase_back": _color_showcase_back,
        "showcase_door": _color_showcase_door,
        "plaque": _color_plaque,
        "ceiling_light": _color_ceiling_light,
    }
    for index, spec in enumerate(OBJECTS):
        mask = flat_ids == index
        if not np.any(mask):
            continue
        output[mask] = shade_functions[spec.kind](flat_x[mask], flat_y[mask])
    tint = np.array([1.0, 0.988, 0.965], dtype=np.float64)
    output *= float(lighting) * tint[None, :]
    return np.clip(output, 0.0, 1.0).reshape(object_ids.shape + (3,))


def _render_samples(
    sample_u: np.ndarray,
    sample_v: np.ndarray,
    view: np.ndarray,
    projection: np.ndarray,
    models: np.ndarray,
    lighting: float,
    texture_phase: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    height, width = sample_u.shape
    fx, fy = intrinsics_from_projection(width, height, projection)
    cx = 0.5 * (width - 1)
    cy = 0.5 * (height - 1)
    direction_camera = np.stack(
        [
            (sample_u - cx) / fx,
            -(sample_v - cy) / fy,
            -np.ones_like(sample_u, dtype=np.float64),
        ],
        axis=-1,
    )
    direction_camera /= np.linalg.norm(direction_camera, axis=-1, keepdims=True)
    inv_view = np.linalg.inv(view)
    eye = inv_view[:3, 3]
    direction_world = direction_camera @ inv_view[:3, :3].T

    best_t = np.full((height, width), np.inf, dtype=np.float64)
    object_ids = np.full((height, width), -1, dtype=np.int16)
    local_x = np.zeros((height, width), dtype=np.float64)
    local_y = np.zeros((height, width), dtype=np.float64)

    for index, spec in enumerate(OBJECTS):
        model = models[index]
        inv_model = np.linalg.inv(model)
        origin_local = inv_model[:3, :3] @ eye + inv_model[:3, 3]
        direction_local = direction_world @ model[:3, :3]
        dz = direction_local[..., 2]
        parallel = np.abs(dz) < 1e-12
        safe_dz = np.where(parallel, 1.0, dz)
        t = -origin_local[2] / safe_dz
        hit_x = origin_local[0] + t * direction_local[..., 0]
        hit_y = origin_local[1] + t * direction_local[..., 1]
        hit = (
            ~parallel
            & (t > 0.0)
            & (np.abs(hit_x) <= spec.half_width + 1e-12)
            & (np.abs(hit_y) <= spec.half_height + 1e-12)
            & (t < best_t)
        )
        if np.any(hit):
            best_t[hit] = t[hit]
            object_ids[hit] = index
            local_x[hit] = hit_x[hit]
            local_y[hit] = hit_y[hit]

    color = _shade(object_ids, local_x, local_y, lighting, texture_phase)
    normals = np.zeros((height, width, 3), dtype=np.float64)
    for index in range(len(OBJECTS)):
        mask = object_ids == index
        if not np.any(mask):
            continue
        normal_world = models[index, :3, :3] @ np.array([0.0, 0.0, 1.0])
        normals[mask] = normal_world / np.linalg.norm(normal_world)
    camera_z = (
        direction_world[..., 0] * best_t * view[2, 0]
        + direction_world[..., 1] * best_t * view[2, 1]
        + direction_world[..., 2] * best_t * view[2, 2]
        + view[2, 3]
    )
    depth = np.where(np.isfinite(best_t), -camera_z, 0.0)
    return color, depth, normals, object_ids, best_t


def _camera_matrices(config: dict[str, Any], frame: int) -> tuple[np.ndarray, np.ndarray]:
    row = config["camera"]["path"][frame]
    view = look_at(row["eye"], row["target"], row.get("up", [0.0, 1.0, 0.0]))
    projection = perspective(
        int(config["width"]),
        int(config["height"]),
        float(config["camera"]["fov_y_deg"]),
        float(config["camera"]["near"]),
        float(config["camera"]["far"]),
    )
    return view, projection


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def generate_scene(config: dict[str, Any] | None, output_dir: str | Path, *, overwrite: bool = True) -> Path:
    """Generate the full deterministic museum frame sequence."""

    cfg = default_config() if config is None else config
    validate_config(cfg)
    out = Path(output_dir)
    if out.exists():
        if not overwrite:
            raise TaaError("E_CONFIG", "output scene directory already exists", path=str(out))
        if any(out.iterdir()):
            shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    width = int(cfg["width"])
    height = int(cfg["height"])
    frame_count = int(cfg["frame_count"])
    supersample = int(cfg["supersample"])
    threshold = float(cfg["taa"]["fast_motion_threshold_px"])
    texture_phase = float(int(cfg.get("seed", 0)) % 1000) / 1000.0
    grid_u, grid_v = np.meshgrid(
        np.arange(width, dtype=np.float64),
        np.arange(height, dtype=np.float64),
    )

    scene_meta = {
        "format_version": 1,
        "config": cfg,
        "object_names": [spec.name for spec in OBJECTS],
        "motion_convention": "current_pixel_to_previous_pixel_displacement_in_pixels",
        "depth_convention": "positive_linear_view_distance",
        "color_convention": "linear_float32_rgb_zero_to_one",
        "reference_convention": f"{supersample}x{supersample}_box_supersampled_color",
        "history_convention": "previous_source_frame_single_sample_color",
    }
    (out / "scene.json").write_text(
        json.dumps(scene_meta, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    previous_color: np.ndarray | None = None
    previous_depth: np.ndarray | None = None
    previous_normals: np.ndarray | None = None
    previous_models: np.ndarray | None = None
    previous_view: np.ndarray | None = None
    previous_projection: np.ndarray | None = None

    for frame in range(frame_count):
        frame_dir = frames_dir / f"{frame:06d}"
        frame_dir.mkdir(parents=True, exist_ok=True)
        view, projection = _camera_matrices(cfg, frame)
        models = _models_for_frame(cfg, frame)
        lighting = float(cfg["lighting"][frame])

        color, depth, normals, object_ids, _ = _render_samples(
            grid_u, grid_v, view, projection, models, lighting, texture_phase
        )
        color = color.astype(np.float32)
        depth = np.maximum(depth, 0.0).astype(np.float32)
        normals = normals.astype(np.float32)
        object_ids = object_ids.astype(np.int16)

        reference_sum = np.zeros((height, width, 3), dtype=np.float64)
        for sy in range(supersample):
            for sx in range(supersample):
                offset_u = grid_u + (sx + 0.5) / supersample - 0.5
                offset_v = grid_v + (sy + 0.5) / supersample - 0.5
                sample_color, _, _, _, _ = _render_samples(
                    offset_u,
                    offset_v,
                    view,
                    projection,
                    models,
                    lighting,
                    texture_phase,
                )
                reference_sum += sample_color
        reference = np.clip(reference_sum / float(supersample * supersample), 0.0, 1.0).astype(np.float32)

        if previous_color is None:
            history_color = color.copy()
            history_depth = depth.copy()
            history_normals = normals.copy()
            previous_models = models.copy()
            previous_view = view.copy()
            previous_projection = projection.copy()
        else:
            history_color = previous_color.copy()
            history_depth = previous_depth.copy()
            history_normals = previous_normals.copy()

        current_world = unproject_depth(depth, view, projection)
        motion, inside = motion_vectors_for_points(
            current_world,
            models,
            previous_models,
            previous_view,
            previous_projection,
            width,
            height,
            object_ids,
        )
        motion = motion.astype(np.float32)
        confidence = inside.astype(np.float32)
        fast_labels = (np.linalg.norm(motion.astype(np.float64), axis=-1) > threshold).astype(np.uint8)

        np.save(frame_dir / "view.npy", view.astype(np.float64))
        np.save(frame_dir / "projection.npy", projection.astype(np.float64))
        np.savez_compressed(
            frame_dir / "models.npz",
            **{f"model_{index}": model for index, model in enumerate(models)},
        )
        np.save(frame_dir / "depth.npy", depth)
        np.save(frame_dir / "normals.npy", normals)
        np.save(frame_dir / "color.npy", color)
        np.save(frame_dir / "history_color.npy", history_color.astype(np.float32))
        np.save(frame_dir / "history_depth.npy", history_depth.astype(np.float32))
        np.save(frame_dir / "history_normals.npy", history_normals.astype(np.float32))
        np.save(frame_dir / "reference.npy", reference)
        np.save(frame_dir / "object_id.npy", object_ids)
        np.save(frame_dir / "motion_truth.npy", motion)
        np.save(frame_dir / "motion_confidence_truth.npy", confidence)
        np.save(frame_dir / "fast_motion_labels.npy", fast_labels)

        components = connected_components(fast_labels)
        annotations = {
            "frame": frame,
            "fast_motion_threshold_px": threshold,
            "fast_motion_pixel_count": int(np.count_nonzero(fast_labels)),
            "regions": components,
            "source": "analytic ground-truth motion magnitude annotation",
        }
        (frame_dir / "annotations.json").write_text(
            json.dumps(annotations, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (frame_dir / "frame.json").write_text(
            json.dumps(
                {
                    "frame": frame,
                    "camera": cfg["camera"]["path"][frame],
                    "lighting": lighting,
                    "object_names": [spec.name for spec in OBJECTS],
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

        previous_color = color
        previous_depth = depth
        previous_normals = normals
        previous_models = models
        previous_view = view
        previous_projection = projection

    scene_json_sha = _file_sha256(out / "scene.json")
    frame_manifest: list[dict[str, Any]] = []
    hash_names = (
        "view.npy",
        "projection.npy",
        "models.npz",
        "depth.npy",
        "normals.npy",
        "color.npy",
        "history_color.npy",
        "history_depth.npy",
        "history_normals.npy",
        "reference.npy",
        "object_id.npy",
        "motion_truth.npy",
        "motion_confidence_truth.npy",
        "fast_motion_labels.npy",
    )
    for frame in range(frame_count):
        frame_dir = frames_dir / f"{frame:06d}"
        frame_manifest.append(
            {
                "frame": frame,
                "files": {name: _file_sha256(frame_dir / name) for name in hash_names},
            }
        )
    signature_payload = {
        "format_version": 1,
        "scene_json_sha256": scene_json_sha,
        "config_sha256": hashlib.sha256(canonical_json(cfg).encode("utf-8")).hexdigest(),
        "frames": frame_manifest,
    }
    manifest = {
        **signature_payload,
        "scene_signature": hashlib.sha256(canonical_json(signature_payload).encode("utf-8")).hexdigest(),
    }
    (out / "scene_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return out
