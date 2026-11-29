"""Deterministic sample-project generator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .config import LAYERS, SEED
from .geometry import build_layout, build_revision_spec, rasterize_polygon, transform_points
from .util import array_sha256, ensure_dir, write_json


def palette_map(layer: dict[str, Any]) -> dict[str, int]:
    return {entry["name"]: index for index, entry in enumerate(layer["palette"])}


def rasterize_layout(layout: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    width = int(layout["width"])
    height = int(layout["height"])
    n_frames = len(layout["frames"])
    n_layers = len(layout["layers"])
    masks = np.zeros((n_frames, n_layers, height, width), dtype=bool)
    labels = np.full((n_frames, n_layers, height, width), 255, dtype=np.uint8)

    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        camera = frame["camera"]
        for layer_index, layer in enumerate(layout["layers"]):
            material_index = palette_map(layer)
            for polygon in layer["polygons"]:
                window = polygon.get("visible_window")
                if window is not None and not (
                    int(window[0]) <= frame_index <= int(window[1])
                ):
                    continue
                screen_points = transform_points(polygon["points"], camera)
                poly_mask = rasterize_polygon(screen_points, width, height)
                label = material_index[polygon["material"]]
                labels[frame_index, layer_index][poly_mask] = label
                masks[frame_index, layer_index] |= poly_mask
    return masks, labels


def render_layer_targets(
    layout: dict[str, Any],
    labels: np.ndarray,
    palette_versions: dict[int, int] | None = None,
    palette_overrides: dict[int, list[dict[str, Any]]] | None = None,
) -> np.ndarray:
    n_frames, n_layers, height, width = labels.shape
    targets = np.zeros((n_frames, n_layers, height, width, 3), dtype=np.uint8)
    if palette_versions is None:
        palette_versions = {layer["layer_id"]: 1 for layer in layout["layers"]}
    if palette_overrides is None:
        palette_overrides = {}
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        if layer_id in palette_overrides:
            palette = palette_overrides[layer_id]
        else:
            palette = layer["palette"]
        colors = np.asarray([entry["rgb"] for entry in palette], dtype=np.uint8)
        valid = labels[:, layer_index] < len(colors)
        layer_target = np.zeros((n_frames, height, width, 3), dtype=np.uint8)
        layer_target[valid] = colors[labels[:, layer_index][valid]]
        targets[:, layer_index] = layer_target
    return targets


def blend_alpha(layout: dict[str, Any], layer_id: int, shot_id: int) -> float:
    for weight in layout["blend_table"]["weights"]:
        if weight["layer_id"] == layer_id and weight["shot_id"] == shot_id:
            return float(weight["alpha"])
    raise KeyError((layer_id, shot_id))


def compose_frames(
    layout: dict[str, Any],
    masks: np.ndarray,
    layer_targets: np.ndarray,
) -> np.ndarray:
    n_frames, n_layers, height, width = masks.shape
    background = np.asarray(layout["blend_table"]["background_rgb"], dtype=np.float64)
    frames = np.zeros((n_frames, height, width, 3), dtype=np.uint8)
    for frame in layout["frames"]:
        frame_index = int(frame["frame_index"])
        shot_id = int(frame["shot_id"])
        image = np.broadcast_to(background, (height, width, 3)).copy()
        for layer_index, layer in enumerate(layout["layers"]):
            layer_id = int(layer["layer_id"])
            alpha = blend_alpha(layout, layer_id, shot_id)
            mask = masks[frame_index, layer_index]
            alpha_map = mask.astype(np.float64) * alpha
            alpha_rgb = alpha_map[..., None]
            image = image * (1.0 - alpha_rgb) + layer_targets[
                frame_index, layer_index
            ].astype(np.float64) * alpha_rgb
        frames[frame_index] = np.clip(np.rint(image), 0, 255).astype(np.uint8)
    return frames


def generate_project(root: str | Path) -> dict[str, Any]:
    project_dir = ensure_dir(Path(root))
    truth_dir = ensure_dir(project_dir / "ground_truth")
    layout = build_layout()
    masks, labels = rasterize_layout(layout)
    targets = render_layer_targets(layout, labels)
    frames = compose_frames(layout, masks, targets)

    np.save(project_dir / "frames.npy", frames, allow_pickle=False)
    np.save(project_dir / "layer_targets.npy", targets, allow_pickle=False)
    np.save(truth_dir / "masks.npy", masks, allow_pickle=False)
    np.save(truth_dir / "labels.npy", labels, allow_pickle=False)
    write_json(project_dir / "layout.json", layout)
    write_json(project_dir / "revision.json", build_revision_spec())
    write_json(
        project_dir / "generator_manifest.json",
        {
            "seed": SEED,
            "frame_count": int(frames.shape[0]),
            "resolution": [int(frames.shape[2]), int(frames.shape[1])],
            "dtype": str(frames.dtype),
            "frames_sha256": array_sha256(frames),
            "layer_targets_sha256": array_sha256(targets),
            "masks_sha256": array_sha256(masks),
            "labels_sha256": array_sha256(labels),
            "layer_ids": [layer.layer_id for layer in LAYERS],
        },
    )
    return {
        "layout": layout,
        "frames": frames,
        "targets": targets,
        "masks": masks,
        "labels": labels,
    }
