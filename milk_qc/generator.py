"""Deterministic generation of milk detection curves and validity masks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .pipeline import write_json


def _masked_normal(
    rng: np.random.Generator,
    length: int,
    *,
    mean: float,
    spread: float,
    invalid_rate: float,
) -> tuple[list[float], list[bool]]:
    values = rng.normal(mean, spread, size=length).clip(0.0, None)
    mask = rng.random(length) >= invalid_rate
    return values.astype(float).tolist(), mask.tolist()


def _all_masked(
    rng: np.random.Generator,
    length: int,
    *,
    mean: float,
    spread: float,
) -> tuple[list[float], list[bool]]:
    values = rng.normal(mean, spread, size=length).clip(0.0, None)
    return values.astype(float).tolist(), [False] * length


def generate_sample_batch(
    seed: int,
    output_path: str | Path,
    *,
    long_segment_length: int = 16384,
    invalid_rate: float = 0.02,
) -> dict[str, Any]:
    if long_segment_length <= 0:
        raise ValueError("long_segment_length must be positive")
    if not 0.0 <= invalid_rate <= 1.0:
        raise ValueError("invalid_rate must be between zero and one")

    rng = np.random.default_rng(seed)
    segments: list[dict[str, Any]] = []

    def add(
        segment_id: str,
        case: str,
        values: list[float],
        valid_mask: list[bool],
    ) -> None:
        if len(values) != len(valid_mask):
            raise AssertionError("generated values and mask lengths differ")
        segments.append(
            {
                "id": segment_id,
                "case": case,
                "values": values,
                "valid_mask": valid_mask,
            }
        )

    values, mask = _masked_normal(
        rng, 96, mean=3.15, spread=0.025, invalid_rate=invalid_rate
    )
    add("seg_001_normal", "normal", values, mask)

    values, mask = _masked_normal(
        rng, 48, mean=0.00012, spread=0.00001, invalid_rate=invalid_rate
    )
    add("seg_002_low_readings", "real_low_readings", values, mask)

    for segment_id in (
        "seg_003_all_masked_a",
        "seg_004_all_masked_b",
        "seg_005_all_masked_c",
    ):
        length = 64 if segment_id.endswith("a") else 32 if segment_id.endswith("b") else 128
        values, mask = _all_masked(rng, length, mean=3.2, spread=0.05)
        add(segment_id, "all_masked_consecutive", values, mask)

    add("seg_006_empty_collection", "empty_collection", [], [])

    add(
        "seg_007_single_valid_low",
        "singleton_real_low_reading",
        [0.000123],
        [True],
    )
    add(
        "seg_008_single_masked",
        "singleton_all_masked",
        [0.000456],
        [False],
    )

    mixed_values = rng.normal(3.05, 0.03, size=80).clip(0.0, None).astype(float).tolist()
    mixed_mask = [(index % 3 == 0) for index in range(80)]
    add("seg_009_alternating_mask", "mixed_mask", mixed_values, mixed_mask)

    half = long_segment_length // 2
    remainder = long_segment_length - half
    large_values = (1.0e9 + rng.uniform(-1.0e6, 1.0e6, size=half)).astype(float).tolist()
    minute_values = rng.uniform(1.0e-6, 1.0e-3, size=remainder).astype(float).tolist()
    add(
        "seg_010_high_dynamic_long",
        "high_dynamic_range_long_curve",
        [*large_values, *minute_values],
        [True] * long_segment_length,
    )

    spike_values = rng.normal(3.05, 0.02, size=128).clip(0.0, None).astype(float).tolist()
    spike_values[97] = 14.5
    add(
        "seg_011_max_reading_anomaly",
        "anomaly_max_reading",
        spike_values,
        [True] * len(spike_values),
    )

    values, mask = _masked_normal(
        rng, 64, mean=3.2, spread=0.04, invalid_rate=invalid_rate
    )
    add("seg_012_normal_boundary_adjacent", "normal", values, mask)

    add("seg_013_single_valid_high", "singleton_under_threshold", [9.75], [True])

    values, mask = _all_masked(rng, 16, mean=3.4, spread=0.02)
    add("seg_014_all_masked_d", "all_masked", values, mask)

    values, mask = _masked_normal(
        rng, 256, mean=3.18, spread=0.03, invalid_rate=invalid_rate
    )
    add("seg_015_normal_tail", "normal", values, mask)

    payload = {
        "schema_version": "1.0",
        "batch_id": f"MILK-DETECTION-{seed}",
        "seed": seed,
        "generator": {
            "name": "milk_qc.generator",
            "invalid_rate": invalid_rate,
            "long_segment_length": long_segment_length,
        },
        "segments": segments,
    }
    write_json(output_path, payload)

    return {
        "output_path": str(Path(output_path).expanduser().resolve()),
        "seed": seed,
        "batch_id": payload["batch_id"],
        "segment_count": len(segments),
        "all_masked_segment_count": sum(
            segment["case"] in ("all_masked", "all_masked_consecutive", "singleton_all_masked")
            for segment in segments
        ),
        "empty_segment_count": sum(
            segment["case"] == "empty_collection" for segment in segments
        ),
        "single_element_segment_count": sum(
            len(segment["values"]) == 1 for segment in segments
        ),
        "long_segment_length": long_segment_length,
    }


__all__ = ["generate_sample_batch"]
