"""Deterministic synthetic inspection-photo generation.

The generated frames contain a fused RGB image, known depth-layer masks, analytic
Gaussian defocus radii, camera identity and the focus candidates embedded in the
frame. Everything is driven by NumPy ``Generator`` instances seeded by integers.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from . import SCHEMA_VERSION
from .canonical import array_hash, camera_fingerprint, canonical_json, focus_signature
from .imageops import gaussian_filter
from .io_utils import atomic_save_npz, write_json


DEFAULT_LAYER_NAMES = ("foreground", "glazed_subject", "background")
DEFAULT_LAYER_DEPTHS = (0.18, 0.52, 0.86)
DEFAULT_FOCUS_CANDIDATES = (
    {"id": "focus_foreground", "depth": 0.18, "target_layer": 0, "label": "前景"},
    {"id": "focus_subject", "depth": 0.52, "target_layer": 1, "label": "釉面主体"},
    {"id": "focus_background", "depth": 0.86, "target_layer": 2, "label": "背景"},
)


def build_camera(
    width: int,
    height: int,
    *,
    camera_id: str = "gallery-inspection-01",
) -> dict[str, Any]:
    focal = 1.28 * max(width, height)
    return {
        "schema_version": SCHEMA_VERSION,
        "camera_id": camera_id,
        "width": int(width),
        "height": int(height),
        "fx": float(focal),
        "fy": float(focal),
        "cx": float((width - 1) / 2.0),
        "cy": float((height - 1) / 2.0),
        "k1": 0.0,
        "k2": 0.0,
        "p1": 0.0,
        "p2": 0.0,
    }


def build_focus_config(layer_depths: Iterable[float], layer_names: Iterable[str]) -> dict[str, Any]:
    depths = list(float(value) for value in layer_depths)
    names = list(str(value) for value in layer_names)
    candidates = []
    for index, depth in enumerate(depths):
        candidates.append(
            {
                "id": f"focus_{names[index]}",
                "depth": depth,
                "target_layer": index,
                "label": names[index],
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "layer_depths": depths,
        "layer_names": names,
        "candidates": candidates,
    }


def _smooth_noise(rng: np.random.Generator, shape: tuple[int, int], sigma: float) -> np.ndarray:
    noise = rng.normal(size=shape)
    noise = gaussian_filter(noise, sigma)
    standard = float(noise.std())
    if standard < 1e-9:
        return np.zeros(shape, dtype=np.float64)
    return (noise - noise.mean()) / standard


def _ellipse(
    yy: np.ndarray,
    xx: np.ndarray,
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
    angle: float = 0.0,
) -> np.ndarray:
    cosine = np.cos(angle)
    sine = np.sin(angle)
    dx = xx - center_x
    dy = yy - center_y
    xr = cosine * dx + sine * dy
    yr = -sine * dx + cosine * dy
    return (xr / radius_x) ** 2 + (yr / radius_y) ** 2 <= 1.0


def make_depth_masks(height: int, width: int) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    subject = _ellipse(
        yy,
        xx,
        center_x=0.51 * width,
        center_y=0.48 * height,
        radius_x=0.29 * width,
        radius_y=0.41 * height,
        angle=-0.06,
    )
    subject |= (
        (np.abs(xx - 0.51 * width) < 0.12 * width)
        & (yy > 0.12 * height)
        & (yy < 0.78 * height)
    )

    left_boundary = 0.14 * width + 0.025 * width * np.sin(yy / max(9.0, height / 16.0))
    foreground = xx < left_boundary
    bottom_boundary = 0.86 * height + 0.035 * height * np.sin(xx / max(8.0, width / 22.0))
    foreground |= yy > bottom_boundary
    for center_x, center_y, radius_x, radius_y, angle in (
        (0.13, 0.20, 0.10, 0.055, 0.55),
        (0.09, 0.34, 0.085, 0.045, -0.40),
        (0.20, 0.47, 0.11, 0.05, 0.20),
        (0.12, 0.66, 0.095, 0.052, -0.60),
    ):
        foreground |= _ellipse(
            yy,
            xx,
            center_x * width,
            center_y * height,
            radius_x * width,
            radius_y * height,
            angle=angle,
        )
    foreground &= ~subject

    masks = np.stack(
        [
            foreground.astype(np.float64),
            subject.astype(np.float64),
            (~foreground & ~subject).astype(np.float64),
        ],
        axis=2,
    )
    soft = np.stack(
        [gaussian_filter(masks[:, :, index], 0.9) for index in range(masks.shape[2])],
        axis=2,
    )
    soft /= np.maximum(soft.sum(axis=2, keepdims=True), 1e-9)
    return soft.astype(np.float32)


def make_layer_textures(
    height: int,
    width: int,
    rng: np.random.Generator,
    names: tuple[str, ...] = DEFAULT_LAYER_NAMES,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    textures: list[np.ndarray] = []
    for index, name in enumerate(names):
        fine = _smooth_noise(rng, (height, width), 0.38)
        detail = _smooth_noise(rng, (height, width), 1.15)
        broad = _smooth_noise(rng, (height, width), 4.6)
        phase = rng.uniform(0.0, 2.0 * np.pi)
        if "foreground" in name or index == 0:
            base = np.array([0.18, 0.22, 0.16])
            field = (
                0.075 * fine
                + 0.085 * detail
                + 0.045 * broad
                + 0.035 * np.sin(xx / 2.4 + phase)
            )
            channel = np.stack(
                [
                    base[0] + field,
                    base[1] + 1.05 * field + 0.025 * np.sin(yy / 3.1),
                    base[2] + 0.8 * field,
                ],
                axis=2,
            )
        elif "background" in name or index == len(names) - 1:
            base = np.array([0.52, 0.47, 0.40])
            field = (
                0.055 * fine
                + 0.04 * detail
                + 0.035 * broad
                + 0.08 * (xx / width - 0.5)
                + 0.05 * (yy / height - 0.5)
            )
            channel = np.stack(
                [
                    base[0] + field + 0.015 * np.sin(xx / 7.5 + phase),
                    base[1] + 0.95 * field,
                    base[2] + 0.8 * field + 0.02 * np.sin(yy / 9.0),
                ],
                axis=2,
            )
        else:
            base = np.array([0.42, 0.47, 0.52])
            radial = np.sqrt((xx - 0.52 * width) ** 2 + (yy - 0.44 * height) ** 2)
            glaze_bands = 0.09 * np.sin(radial / 2.8 + phase) + 0.055 * np.sin(
                (xx + 0.55 * yy) / 2.1
            )
            field = 0.06 * fine + 0.075 * detail + 0.035 * broad + glaze_bands
            channel = np.stack(
                [
                    base[0] + field + 0.035 * np.sin(xx / 5.0),
                    base[1] + field + 0.025 * np.sin(yy / 4.2 + 0.4),
                    base[2] + 1.15 * field,
                ],
                axis=2,
            )
        textures.append(np.clip(channel, 0.015, 0.985))
    return np.stack(textures, axis=2).astype(np.float32)


def focus_path(frame_count: int, seed: int) -> np.ndarray:
    if frame_count <= 1:
        return np.array([0.50], dtype=np.float64)
    rng = np.random.Generator(np.random.PCG64(seed + 7919))
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    base = np.linspace(0.0, 3.0 * np.pi, frame_count, endpoint=False) + phase
    sweep = 0.50 + 0.42 * np.sin(base) + 0.055 * np.sin(2.2 * base + 0.7)
    sweep = np.clip(sweep, 0.06, 0.94)
    sweep += 0.012 * rng.normal(size=frame_count)
    return np.clip(sweep, 0.04, 0.96)


def generate_sequence(
    output_root: str | Path,
    *,
    seed: int = 20261206,
    frame_count: int = 24,
    width: int = 320,
    height: int = 240,
    inject_mismatch: str | Iterable[int] | None = None,
    layer_names: tuple[str, ...] = DEFAULT_LAYER_NAMES,
    layer_depths: tuple[float, ...] = DEFAULT_LAYER_DEPTHS,
) -> dict[str, Any]:
    if frame_count <= 0:
        raise ValueError("frame_count must be positive")
    if width < 48 or height < 48:
        raise ValueError("image dimensions must be at least 48 pixels")
    if len(layer_names) != len(layer_depths):
        raise ValueError("layer names and depths must have equal length")
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    sequence_dir = root / "sequence"
    sequence_dir.mkdir(parents=True, exist_ok=True)

    camera = build_camera(width, height)
    focus_config = build_focus_config(layer_depths, layer_names)
    camera_hash = camera_fingerprint(camera)
    candidate_signature = focus_signature(focus_config["candidates"])
    embedded_candidates = canonical_json(focus_config["candidates"])

    write_json(root / "camera.json", camera)
    write_json(root / "focus_candidates.json", focus_config)

    mismatch_frames = _parse_frames(inject_mismatch)
    rng_master = np.random.Generator(np.random.PCG64(seed))
    texture_rng = np.random.Generator(np.random.PCG64(seed + 101))
    noise_rng = np.random.Generator(np.random.PCG64(seed + 211))
    textures = make_layer_textures(height, width, texture_rng, layer_names)
    masks = make_depth_masks(height, width)
    depths = np.asarray(layer_depths, dtype=np.float64)
    focus_depths = focus_path(frame_count, seed)
    min_radius = 0.32
    aperture = 5.8
    margin = max(5, int(round(min(width, height) * 0.025)))
    valid_base = np.zeros((height, width), dtype=bool)
    valid_base[margin:-margin, margin:-margin] = True
    valid_base &= masks.sum(axis=2) >= 0.995

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "seed": int(seed),
        "frame_count": int(frame_count),
        "camera_fingerprint": camera_hash,
        "focus_signature": candidate_signature,
        "generation": {
            "width": int(width),
            "height": int(height),
            "layer_names": list(layer_names),
            "layer_depths": [float(value) for value in depths],
            "min_radius": min_radius,
            "aperture": aperture,
            "truth_kernel": "gaussian",
            "refocus_kernel": "disk",
        },
        "frames": [],
    }

    for frame_id in range(frame_count):
        frame_rng = np.random.Generator(np.random.PCG64(seed + 1000 + frame_id * 13))
        focus_depth = float(focus_depths[frame_id])
        truth = min_radius + aperture * np.abs(depths - focus_depth)
        applied = truth.copy()
        if frame_id in mismatch_frames:
            offset_selector = frame_rng.integers(0, len(applied))
            applied[int(offset_selector)] += float(frame_rng.uniform(1.4, 2.2))
        blurred = np.stack(
            [
                gaussian_filter(textures[:, :, layer, :], float(applied[layer]))
                for layer in range(textures.shape[2])
            ],
            axis=2,
        )
        fused = np.sum(blurred * masks[:, :, :, None], axis=2)
        fused += noise_rng.normal(scale=0.0008, size=fused.shape)
        image = np.clip(fused, 0.0, 1.0).astype(np.float32)
        mask_version = array_hash(masks)
        filename = f"frame_{frame_id:04d}.npz"
        atomic_save_npz(
            sequence_dir / filename,
            frame_id=np.asarray(frame_id, dtype=np.int32),
            image=image,
            depth_masks=masks.astype(np.float32),
            layer_depths=depths.astype(np.float32),
            layer_names=np.asarray(layer_names, dtype="U24"),
            radius_truth=truth.astype(np.float32),
            radius_applied=applied.astype(np.float32),
            focus_depth=np.asarray(focus_depth, dtype=np.float32),
            focus_candidates_json=np.asarray(embedded_candidates),
            focus_signature=np.asarray(candidate_signature),
            camera_fingerprint=np.asarray(camera_hash),
            mask_version=np.asarray(mask_version),
            valid_mask=np.asarray(valid_base, dtype=bool),
            injected_mismatch=np.asarray(frame_id in mismatch_frames, dtype=bool),
        )
        manifest["frames"].append(
            {"frame_id": int(frame_id), "file": filename}
        )

    manifest["injected_mismatch_frames"] = sorted(mismatch_frames)
    write_json(sequence_dir / "manifest.json", manifest)
    return manifest


def _parse_frames(value: str | Iterable[int] | None) -> set[int]:
    if value is None or value == "":
        return set()
    if isinstance(value, str):
        result = set()
        for token in value.split(","):
            token = token.strip()
            if token:
                result.add(int(token))
        return result
    return {int(item) for item in value}


def describe_generation(manifest: dict[str, Any]) -> str:
    generation = manifest.get("generation", {})
    return (
        "seed={seed}, frames={frame_count}, size={width}x{height}, "
        "layers={layers}, truth_kernel={truth}, refocus_kernel={refocus}"
    ).format(
        seed=manifest.get("seed"),
        frame_count=manifest.get("frame_count"),
        width=generation.get("width"),
        height=generation.get("height"),
        layers=",".join(generation.get("layer_names", [])),
        truth=generation.get("truth_kernel"),
        refocus=generation.get("refocus_kernel"),
    )


def regenerate_from_manifest(root: str | Path) -> dict[str, Any]:
    """Regenerate a sequence from its persisted generation metadata."""

    root = Path(root)
    manifest = json.loads((root / "sequence" / "manifest.json").read_text(encoding="utf-8"))
    generation = manifest["generation"]
    return generate_sequence(
        root,
        seed=int(manifest["seed"]),
        frame_count=int(manifest["frame_count"]),
        width=int(generation["width"]),
        height=int(generation["height"]),
        layer_names=tuple(generation["layer_names"]),
        layer_depths=tuple(generation["layer_depths"]),
        inject_mismatch=manifest.get("injected_mismatch_frames", []),
    )

