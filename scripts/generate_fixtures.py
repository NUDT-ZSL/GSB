"""Generate deterministic sample and configuration fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

SEED = 20261202
ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "samples.json"
CONFIG_PATH = ROOT / "config" / "run_config.json"


def generated_sample(
    rng: np.random.Generator,
    sample_id: str,
    length: int,
    *,
    valid_ratio: float = 0.84,
    fractional_eighths: bool = False,
    all_invalid: bool = False,
) -> dict[str, object]:
    integers = rng.integers(0, 15, size=length, dtype=np.int64)
    if fractional_eighths:
        counts = integers.astype(np.float64) + rng.integers(
            0, 8, size=length, dtype=np.int64
        ) / 8.0
        counts_list = [float(value) for value in counts]
    else:
        counts_list = [int(value) for value in integers]

    if all_invalid:
        mask = np.zeros(length, dtype=np.bool_)
    else:
        mask = rng.random(length) < valid_ratio
    return {
        "sample_id": sample_id,
        "length": length,
        "counts": counts_list,
        "valid_mask": [bool(value) for value in mask],
    }


def main() -> None:
    rng = np.random.default_rng(SEED)
    samples = [
        generated_sample(rng, "core_short_37", 37, valid_ratio=0.78),
        generated_sample(rng, "core_short_211", 211, valid_ratio=0.81),
        generated_sample(rng, "core_mid_1200", 1200, valid_ratio=0.87),
        generated_sample(
            rng,
            "core_fractional_4096",
            4096,
            valid_ratio=0.83,
            fractional_eighths=True,
        ),
        generated_sample(rng, "core_long_9000", 9000, valid_ratio=0.85),
        generated_sample(rng, "core_long_30000", 30000, valid_ratio=0.86),
        generated_sample(rng, "core_long_90000", 90000, valid_ratio=0.84),
        generated_sample(rng, "core_zero_valid_500", 500, all_invalid=True),
    ]

    # The following samples are intentionally malformed so the CLI can
    # demonstrate structured per-sample rejection while valid samples continue.
    bad_length = generated_sample(rng, "invalid_length_302", 302, valid_ratio=0.8)
    bad_length["length"] = 301
    bad_mask = generated_sample(rng, "invalid_mask_121", 121, valid_ratio=0.8)
    bad_mask["valid_mask"].pop()
    bad_negative = generated_sample(rng, "invalid_negative_80", 80, valid_ratio=0.8)
    bad_negative["counts"][17] = -3
    samples.extend([bad_length, bad_mask, bad_negative])

    sample_document = {
        "seed": SEED,
        "generator": "scripts/generate_fixtures.py",
        "description": (
            "Variable-length pollen field counts with validity masks; invalid "
            "samples are included to exercise structured error reporting."
        ),
        "samples": samples,
    }
    config_document = {
        "description": (
            "Chunk candidates, fixed-width segment size, and per-sample "
            "memory budgets used by the acceptance run."
        ),
        "chunk_sizes": [
            64,
            128,
            256,
            512,
            1024,
            2048,
            4096,
            8192,
            16384,
            32768,
            65536,
        ],
        "memory_budgets_bytes": [
            8 * 1024 * 1024,
            4 * 1024 * 1024,
            2 * 1024 * 1024,
            1792 * 1024,
            1536 * 1024,
        ],
        "segment_width": 217,
        "fixed_overhead_bytes": 65536,
    }

    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with DATA_PATH.open("w", encoding="utf-8") as handle:
        json.dump(sample_document, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with CONFIG_PATH.open("w", encoding="utf-8") as handle:
        json.dump(config_document, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"wrote {DATA_PATH}")
    print(f"wrote {CONFIG_PATH}")


if __name__ == "__main__":
    main()
