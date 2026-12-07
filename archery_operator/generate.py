"""Seed-stable input generation for the pose reduction operator."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from .common import ROUNDING_MODE, json_write


DEFAULT_SEED = 20261208
DEFAULT_ROWS = 24
DEFAULT_DIM = 12
DEFAULT_FRAME_COUNT = 12


def _frame_lengths(frame_count: int) -> list[int]:
    plan = [12, 7, 0, 15, 9, 3, 11, 6, 13, 8, 4, 10]
    return [plan[position % len(plan)] for position in range(frame_count)]


def _frame_stats(frames: list[dict[str, Any]]) -> dict[str, Any]:
    seen_frames: dict[int, set[int]] = {}
    per_frame: list[dict[str, Any]] = []
    all_seen: set[int] = set()
    total_entries = 0
    within_duplicate_entries = 0
    cross_duplicate_entries = 0
    pair_total = 0
    pair_unique = 0
    invalid_entries = 0

    for frame in frames:
        entries = frame["entries"]
        indices = [int(entry["index"]) for entry in entries]
        total_entries += len(indices)
        pair_total += len(indices)
        unique = set(indices)
        pair_unique += len(unique)
        duplicates = len(indices) - len(unique)
        within_duplicate_entries += duplicates

        cross_entries = sum(1 for index in indices if index in all_seen)
        cross_duplicate_entries += cross_entries
        repeated_keys = {
            index: count for index, count in Counter(indices).items() if count > 1
        }
        prior_keys = sorted(all_seen.intersection(unique))
        seen_frames[int(frame["frame_id"])] = unique
        all_seen.update(unique)
        invalid_entries += sum(
            1
            for index in indices
            if index < 0 or index >= frame["_rows"]
        )

        per_frame.append(
            {
                "frame_id": int(frame["frame_id"]),
                "length": len(indices),
                "unique_keypoint_count": len(unique),
                "within_frame_duplicate_entries": duplicates,
                "within_frame_duplicate_ratio": (
                    duplicates / len(indices) if indices else 0.0
                ),
                "repeated_keys": {
                    str(index): count for index, count in sorted(repeated_keys.items())
                },
                "keys_repeated_from_prior_frames": prior_keys,
                "cross_frame_repeated_entries": cross_entries,
            }
        )

    frame_count = len(frames)
    nonempty_frames = sum(1 for frame in frames if frame["entries"])
    cross_frame_key_count = 0
    appearances: Counter[int] = Counter()
    for frame in frames:
        appearances.update(set(int(entry["index"]) for entry in frame["entries"]))
    cross_frame_key_count = sum(1 for count in appearances.values() if count > 1)

    return {
        "frame_count": frame_count,
        "nonempty_frame_count": nonempty_frames,
        "empty_frame_count": frame_count - nonempty_frames,
        "empty_frame_ids": [
            int(frame["frame_id"]) for frame in frames if not frame["entries"]
        ],
        "total_index_entries": total_entries,
        "average_frame_length": total_entries / frame_count if frame_count else 0.0,
        "min_frame_length": min((len(frame["entries"]) for frame in frames), default=0),
        "max_frame_length": max((len(frame["entries"]) for frame in frames), default=0),
        "within_frame_duplicate_entries": within_duplicate_entries,
        "cross_frame_duplicate_entries": cross_duplicate_entries,
        "frame_keypoint_pair_duplicate_entries": pair_total - pair_unique,
        "duplicate_entry_ratio": (
            (pair_total - pair_unique) / pair_total if pair_total else 0.0
        ),
        "cross_frame_repeated_keypoint_count": cross_frame_key_count,
        "invalid_generated_index_entries": invalid_entries,
        "frames": per_frame,
    }


def generate_dataset(
    out_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    rows: int = DEFAULT_ROWS,
    dim: int = DEFAULT_DIM,
    frame_count: int = DEFAULT_FRAME_COUNT,
) -> dict[str, Any]:
    """Create a reproducible manifest, float16 table, and generation ledger."""

    if rows <= 0 or dim <= 0 or frame_count <= 0:
        raise ValueError("rows, dim, and frame_count must be positive")

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    table_rng = np.random.default_rng(seed + 1009)
    table_f32 = table_rng.normal(0.0, 0.42, size=(rows, dim)).astype(np.float32)
    table_f16 = table_f32.astype(np.float16)
    table_path = out_path / "embedding_table.npy"
    np.save(table_path, table_f16, allow_pickle=False)

    sequence_rng = np.random.default_rng(seed)
    lengths = _frame_lengths(frame_count)
    shared_keys = sequence_rng.choice(rows, size=min(4, rows), replace=False).tolist()
    frames: list[dict[str, Any]] = []

    for frame_id, length in enumerate(lengths):
        indices: list[int] = []
        weights: list[float] = []
        if length:
            shared_count = min(len(shared_keys), max(1, length // 4))
            indices.extend(int(value) for value in shared_keys[:shared_count])
            if length > len(indices):
                indices.extend(
                    int(value)
                    for value in sequence_rng.integers(
                        0, rows, size=length - len(indices)
                    )
                )

            if length >= 4:
                source_position = max(0, length // 2 - 2)
                duplicate_position = min(length - 1, length // 2)
                indices[duplicate_position] = indices[source_position]
            if length >= 7:
                indices[length - 2] = indices[length - 4]

            weights = np.round(
                sequence_rng.uniform(0.35, 1.55, size=length), 6
            ).tolist()

            entries: list[dict[str, Any]] = [
                {"index": index, "weight": float(weight)}
                for index, weight in zip(indices, weights, strict=True)
            ]
            if frame_id == 4 and entries:
                entries[min(2, len(entries) - 1)] = {
                    "index": rows + 5,
                    "weight": 0.75,
                }
        else:
            entries = []

        frames.append(
            {
                "frame_id": frame_id,
                "frame_len": len(entries),
                "entries": entries,
                "_rows": rows,
            }
        )

    stats = _frame_stats(frames)
    for frame in frames:
        frame.pop("_rows", None)

    manifest = {
        "schema_version": 1,
        "seed": seed,
        "embedding_table": {
            "path": table_path.name,
            "rows": rows,
            "dim": dim,
            "storage_dtype": "float16",
            "accumulator_dtype": "float32",
            "output_dtype": "float16",
            "rounding": ROUNDING_MODE,
        },
        "frames": frames,
    }
    manifest_path = out_path / "input_manifest.json"
    json_write(manifest_path, manifest)

    stats["seed"] = seed
    stats["embedding_table"] = {
        "rows": rows,
        "dim": dim,
        "storage_dtype": "float16",
        "accumulator_dtype": "float32",
        "output_dtype": "float16",
        "rounding": ROUNDING_MODE,
    }
    json_write(out_path / "generation_stats.json", stats)
    return {
        "manifest_path": manifest_path,
        "table_path": table_path,
        "stats_path": out_path / "generation_stats.json",
        "stats": stats,
        "manifest": manifest,
    }
