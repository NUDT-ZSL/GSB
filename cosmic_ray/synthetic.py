from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np


def _mask_string(bits: np.ndarray) -> str:
    return "".join(str(int(value)) for value in bits)


def generate_records(
    output_path: str | Path,
    unique_segments: int = 16384,
    seed: int = 20261211,
) -> dict[str, Any]:
    if unique_segments < 64:
        raise ValueError("unique_segments must be at least 64")
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    count = unique_segments
    ids = np.arange(count, dtype=np.int64)
    exposure = np.exp(rng.normal(loc=5.0, scale=0.65, size=count)).clip(8.0, 2400.0)
    mask_length = rng.integers(8, 65, size=count)
    mask_fraction = rng.beta(4.0, 1.6, size=count).clip(0.02, 1.0)
    heavy = rng.random(count) < 0.09
    mask_fraction[heavy] = rng.uniform(0.03, 0.49, size=int(heavy.sum()))
    masks: list[np.ndarray] = []
    for length, fraction in zip(mask_length, mask_fraction, strict=True):
        bits = (rng.random(int(length)) < fraction).astype(np.uint8)
        if bits.mean() == 0.0:
            bits[int(rng.integers(0, len(bits)))] = 1
        masks.append(bits)

    invalid_zero_mask = rng.choice(count, size=max(1, count // 180), replace=False)
    for index in invalid_zero_mask:
        masks[int(index)][:] = 0
    invalid_exp = rng.random(count) < 0.004

    time = np.linspace(0.0, 4.0 * np.pi, count, endpoint=False)
    intensity = (
        0.012
        * (1.0 + 0.28 * np.sin(time) + 0.11 * np.cos(2.3 * time))
        * (0.8 + 0.4 * mask_fraction)
    )
    effective_exposure = exposure * mask_fraction
    events = rng.poisson(np.maximum(0.05, intensity * effective_exposure)).astype(
        np.int64
    )
    single_event = rng.choice(count, size=max(1, count // 70), replace=False)
    events[single_event] = 1
    events[invalid_zero_mask] = 0
    duplicate_flag = rng.random(count) < 0.018

    rows: list[dict[str, Any]] = []
    for index in range(count):
        segment_id = f"SEG-{int(ids[index]):08d}"
        row = {
            "segment_id": segment_id,
            "event_count": int(events[index]),
            "exposure_seconds": float(exposure[index]),
            "mask": _mask_string(masks[index]),
            "duplicate_flag": int(duplicate_flag[index]),
        }
        if invalid_exp[index]:
            row["exposure_seconds"] = 0.0
        rows.append(row)

    duplicate_count = max(1, int(round(count * 0.035)))
    duplicate_indices = rng.choice(count, size=duplicate_count, replace=False)
    return_rows: list[dict[str, Any]] = []
    for position, raw_index in enumerate(duplicate_indices):
        original = dict(rows[int(raw_index)])
        original["duplicate_flag"] = 1
        if position < max(1, duplicate_count // 14):
            original["event_count"] = int(original["event_count"]) + 1
        return_rows.append(original)

    all_rows = rows + return_rows
    order = rng.permutation(len(all_rows))
    all_rows = [all_rows[int(index)] for index in order]
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(all_rows)

    metadata = {
        "seed": seed,
        "unique_segments": unique_segments,
        "input_rows": len(all_rows),
        "duplicate_return_rows": duplicate_count,
        "forced_single_event_segments": int(single_event.size),
        "forced_zero_mask_segments": int(invalid_zero_mask.size),
        "forced_zero_exposure_segments": int(invalid_exp.sum()),
        "output": str(output_path.resolve()),
        "sha256": hashlib.sha256(output_path.read_bytes()).hexdigest(),
    }
    metadata_path = output_path.with_suffix(output_path.suffix + ".metadata.json")
    metadata_path.write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return metadata
