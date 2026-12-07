from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from .schema import LATENT_DIM


def guidance_matrix(condition_dim: int, latent_dim: int = LATENT_DIM) -> np.ndarray:
    """Fixed condition-to-latent projection used by every run."""
    rng = np.random.default_rng(0x4C414E54)
    matrix = rng.normal(loc=0.0, scale=1.0 / np.sqrt(max(1, condition_dim)), size=(latent_dim, condition_dim))
    return matrix.astype(np.float64)


def derived_noise(seed: int, step: int, block_index: int, latent_dim: int = LATENT_DIM) -> np.ndarray:
    """Derive one block/step noise vector from seed, step and stable block ID."""
    seed = int(seed)
    entropy = [
        seed & 0xFFFFFFFF,
        (seed >> 32) & 0xFFFFFFFF,
        int(step) & 0xFFFFFFFF,
        int(block_index) & 0xFFFFFFFF,
        int(latent_dim),
    ]
    rng = np.random.default_rng(np.random.SeedSequence(entropy))
    return rng.normal(loc=0.0, scale=1.0, size=latent_dim).astype(np.float64)


def generate_latents(
    condition_set: dict[str, Any],
    seed: int,
    steps: int,
    block_indices: list[int] | np.ndarray | None = None,
    latent_dim: int = LATENT_DIM,
    color_fn: Callable[[np.ndarray, dict[str, Any]], np.ndarray] | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]], np.ndarray]:
    vectors = np.asarray(condition_set["vectors"], dtype=np.float64)
    block_count = vectors.shape[0]
    if block_indices is None:
        indices = np.arange(block_count, dtype=np.int64)
    else:
        indices = np.asarray([int(value) for value in block_indices], dtype=np.int64)
    if len(indices) == 0:
        raise ValueError("block_indices must contain at least one block")
    if np.any(indices < 0) or np.any(indices >= block_count):
        raise IndexError("block_indices contains an out-of-range block")

    projection = guidance_matrix(vectors.shape[1], latent_dim)
    latents = np.zeros((block_count, latent_dim), dtype=np.float64)
    step_summaries: list[dict[str, Any]] = []
    records = condition_set["records"]

    for step in range(int(steps)):
        for block_index in indices:
            index = int(block_index)
            noise = derived_noise(int(seed), step, index, latent_dim)
            guidance = projection @ vectors[index]
            current = latents[index]
            updated = current + 0.35 * (guidance - current) + 0.18 * noise
            latents[index] = np.tanh(updated)

        selected = latents[indices]
        dim_means = selected.mean(axis=0)
        summary: dict[str, Any] = {
            "step": step + 1,
            "generated_blocks": int(len(indices)),
            "latent_mean": float(selected.mean()),
            "latent_std": float(selected.std()),
            "latent_min": float(selected.min()),
            "latent_max": float(selected.max()),
            "latent_dim_means": [float(value) for value in dim_means],
        }
        if color_fn is not None:
            colors = np.asarray(
                [color_fn(latents[int(index)], records[int(index)]) for index in indices],
                dtype=np.float64,
            )
            color_mean = colors.mean(axis=0)
            summary["color_mean_rgb"] = [float(value) for value in color_mean]
            rounded = np.clip(np.rint(color_mean), 0, 255).astype(np.uint8)
            summary["color_mean_hex"] = "#" + "".join(f"{value:02x}" for value in rounded)
        step_summaries.append(summary)

    return latents, step_summaries, projection
