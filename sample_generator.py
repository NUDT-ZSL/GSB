"""Deterministic fixed-seed synthetic defect-sequence generator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from rope_spec import RopeConfig, array_fingerprint, layout_description


def generate_defect_tensors(config: RopeConfig) -> tuple[np.ndarray, np.ndarray]:
    """Generate reproducible query/key tensors with localized synthetic defects.

    The random stream is PCG64 with the configured seed. A small number of
    deterministic position stripes are amplified to mimic localized ultrasonic
    or microscopic defect returns. Values are always materialized as FP32
    first, then placed in the requested C or Fortran input order.
    """

    rng = np.random.Generator(np.random.PCG64(config.seed))
    shape = config.shape
    q = rng.standard_normal(shape, dtype=np.float32)
    k = rng.standard_normal(shape, dtype=np.float32)

    position_phase = np.arange(config.sequence_length, dtype=np.float32)[None, None, :, None]
    channel_phase = np.arange(config.head_dim, dtype=np.float32)[None, None, None, :]
    q += np.sin(position_phase * np.float32(0.071) + channel_phase * np.float32(0.193))
    k += np.cos(position_phase * np.float32(0.043) - channel_phase * np.float32(0.137))

    defect_count = max(1, (config.batch_size * config.num_heads) // 3)
    max_width = max(1, min(7, config.sequence_length))
    for _ in range(defect_count):
        batch = int(rng.integers(0, config.batch_size))
        head = int(rng.integers(0, config.num_heads))
        start = int(rng.integers(0, config.sequence_length))
        width = int(rng.integers(1, max_width + 1))
        stop = min(config.sequence_length, start + width)
        q[batch, head, start:stop, :] += np.float32(2.75)
        k[batch, head, start:stop, :] *= np.float32(-1.5)

    if config.input_layout == "F":
        q = np.asfortranarray(q)
        k = np.asfortranarray(k)
    else:
        q = np.ascontiguousarray(q)
        k = np.ascontiguousarray(k)
    return q, k


def sample_report(config: RopeConfig, q: np.ndarray, k: np.ndarray) -> dict[str, Any]:
    return {
        "generator": "numpy.PCG64 + localized synthetic defect stripes",
        "config": config.to_dict(),
        "query": {
            "fingerprint_sha256": array_fingerprint(q),
            "layout": layout_description(q),
        },
        "key": {
            "fingerprint_sha256": array_fingerprint(k),
            "layout": layout_description(k),
        },
    }


def save_sample(config: RopeConfig, q: np.ndarray, k: np.ndarray, directory: str | Path) -> None:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    np.save(target / "main_query.npy", q)
    np.save(target / "main_key.npy", k)
