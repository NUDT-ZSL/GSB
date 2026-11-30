"""Fixed-seed synthetic sign-language intermediate tensors."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .serialization import (
    canonical_json_bytes,
    sha256_arrays,
    write_bytes_atomic,
    write_json_atomic,
)


GENERATOR_VERSION = "1.0.0"
PRECISION_MODES = ("fp16", "bf16")

LAYER_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "layer_00_temporal_ln_gelu",
        "shape": (4, 64, 64),
        "norm_type": "layernorm",
        "activation": "gelu",
        "chunk_size": 8,
        "eps": 1.0e-6,
        "rms_divisor_floor": 1.0e-4,
        "near_zero_variance": 1.0e-8,
    },
    {
        "name": "layer_01_temporal_rms_sigmoid",
        "shape": (3, 96, 96),
        "norm_type": "rmsnorm",
        "activation": "sigmoid",
        "chunk_size": 12,
        "eps": 1.0e-6,
        "rms_divisor_floor": 1.0e-4,
        "near_zero_variance": 1.0e-8,
    },
    {
        "name": "layer_02_temporal_ln_sigmoid",
        "shape": (2, 80, 128),
        "norm_type": "layernorm",
        "activation": "sigmoid",
        "chunk_size": 16,
        "eps": 1.0e-6,
        "rms_divisor_floor": 1.0e-4,
        "near_zero_variance": 1.0e-8,
    },
    {
        "name": "layer_03_temporal_rms_gelu",
        "shape": (4, 72, 64),
        "norm_type": "rmsnorm",
        "activation": "gelu",
        "chunk_size": 10,
        "eps": 1.0e-6,
        "rms_divisor_floor": 1.0e-4,
        "near_zero_variance": 1.0e-8,
    },
)


def _layer_input(
    rng: np.random.Generator,
    shape: tuple[int, int, int],
    layer_index: int,
) -> np.ndarray:
    batch_size, frames, channels = shape
    normal = rng.standard_normal(shape, dtype=np.float32)
    laplace = rng.laplace(0.0, 0.8, shape).astype(np.float32)
    values = normal

    laplace_start = int(channels * 0.58)
    laplace_stop = max(laplace_start + 1, int(channels * 0.82))
    values[:, :, laplace_start:laplace_stop] = laplace[:, :, laplace_start:laplace_stop]

    channel_scale = np.linspace(0.55, 2.25, channels, dtype=np.float32)
    channel_scale += rng.normal(0.0, 0.08, channels).astype(np.float32)
    values *= channel_scale[None, None, :]

    outlier_count = max(8, int(values.size * 0.0015))
    outlier_flat = rng.choice(values.size, size=outlier_count, replace=False)
    outlier_magnitudes = rng.uniform(30.0, 90.0, outlier_count).astype(np.float32)
    outlier_signs = np.where(rng.random(outlier_count) < 0.5, -1.0, 1.0).astype(
        np.float32
    )
    values.reshape(-1)[outlier_flat] = outlier_magnitudes * outlier_signs

    near_zero_rows = max(2, batch_size // 2)
    for row_offset in range(near_zero_rows):
        flat_row = (row_offset * frames + (frames // 3 + row_offset * 7)) % (
            batch_size * frames
        )
        center = np.float32(rng.uniform(-0.5, 0.5))
        noise = rng.normal(0.0, 1.0e-5, channels).astype(np.float32)
        values.reshape(-1, channels)[flat_row] = center + noise

    if layer_index == 0:
        values[0, frames // 2, :] = np.float32(0.0)

    return values.astype(np.float32, copy=False)


def generate_samples(
    output_dir: str | Path,
    *,
    seed: int = 20261130,
    force: bool = False,
) -> dict[str, Any]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / "manifest.json"
    if manifest_path.exists() and not force:
        existing = manifest_path.read_bytes()
        try:
            import json

            manifest = json.loads(existing.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            manifest = None
        if (
            manifest
            and manifest.get("seed") == seed
            and manifest.get("generator_version") == GENERATOR_VERSION
        ):
            return manifest

    layer_entries: list[dict[str, Any]] = []
    for layer_index, spec in enumerate(LAYER_SPECS):
        rng = np.random.default_rng(seed + layer_index * 1009)
        shape = tuple(int(v) for v in spec["shape"])
        batch_size, _, channels = shape
        values = _layer_input(rng, shape, layer_index)
        gamma = (
            np.float32(1.0)
            + rng.normal(0.0, 0.08, channels).astype(np.float32)
        )
        beta = rng.normal(0.0, 0.03, channels).astype(np.float32)

        class_count = 8
        weight = (
            rng.normal(0.0, 1.0 / np.sqrt(channels), (channels, class_count))
            .astype(np.float32)
            * np.float32(0.85)
        )
        bias = rng.normal(0.0, 0.02, class_count).astype(np.float32)
        labels = rng.integers(0, class_count, size=batch_size, dtype=np.int64)

        filename = f"{spec['name']}.npz"
        input_digest = sha256_arrays(
            {"x": values, "gamma": gamma, "beta": beta}
        )
        artifact_digest = sha256_arrays(
            {
                "x": values,
                "gamma": gamma,
                "beta": beta,
                "head_weight": weight,
                "head_bias": bias,
                "labels": labels,
            }
        )
        np.savez(
            destination / filename,
            x=values,
            gamma=gamma,
            beta=beta,
            head_weight=weight,
            head_bias=bias,
            labels=labels,
        )
        layer_entries.append(
            {
                "activation": spec["activation"],
                "artifact_sha256": artifact_digest,
                "chunk_size": int(spec["chunk_size"]),
                "eps": float(spec["eps"]),
                "file": filename,
                "input_sha256": input_digest,
                "name": spec["name"],
                "near_zero_variance": float(spec["near_zero_variance"]),
                "norm_type": spec["norm_type"],
                "rms_divisor_floor": float(spec["rms_divisor_floor"]),
                "shape": list(shape),
            }
        )

    manifest = {
        "generator_version": GENERATOR_VERSION,
        "layers": layer_entries,
        "precision_modes": list(PRECISION_MODES),
        "schema_version": "1.0",
        "seed": int(seed),
    }
    write_bytes_atomic(manifest_path, canonical_json_bytes(manifest))
    return manifest


def load_manifest(data_dir: str | Path) -> dict[str, Any]:
    import json

    path = Path(data_dir) / "manifest.json"
    if not path.exists():
        raise FileNotFoundError(
            f"sample manifest not found at {path}; run generate_samples.py first"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def load_layer(data_dir: str | Path, entry: dict[str, Any]) -> dict[str, np.ndarray]:
    path = Path(data_dir) / str(entry["file"])
    if not path.exists():
        raise FileNotFoundError(f"layer sample not found: {path}")
    with np.load(path) as loaded:
        arrays = {name: np.asarray(loaded[name]) for name in loaded.files}
    expected_digest = str(entry["artifact_sha256"])
    actual_digest = sha256_arrays(
        {
            name: arrays[name]
            for name in (
                "x",
                "gamma",
                "beta",
                "head_weight",
                "head_bias",
                "labels",
            )
        }
    )
    if actual_digest != expected_digest:
        raise ValueError(
            f"sample digest mismatch for {path}: expected {expected_digest}, got {actual_digest}"
        )
    return arrays


def write_example_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    write_json_atomic(path, manifest)
