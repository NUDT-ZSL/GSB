"""Independent row-at-a-time reference implementation.

This module intentionally does not import the partitioned operator. It
re-reads the manifest and embedding table and performs one Gather plus one
sequential Scatter-Add per source entry so it cannot reuse block results.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np


class ReferenceInputError(ValueError):
    pass


def _load(manifest_path: str | Path) -> tuple[dict[str, Any], np.ndarray, str, str]:
    path = Path(manifest_path).resolve()
    with path.open("r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    descriptor = manifest.get("embedding_table")
    if not isinstance(descriptor, dict):
        raise ReferenceInputError("missing embedding_table descriptor")
    table_path = Path(str(descriptor["path"]))
    if not table_path.is_absolute():
        table_path = (path.parent / table_path).resolve()
    table = np.load(table_path, allow_pickle=False)
    rows = int(descriptor["rows"])
    dim = int(descriptor["dim"])
    if table.shape != (rows, dim):
        raise ReferenceInputError("embedding table shape mismatch")
    accumulator_dtype = np.dtype(
        descriptor.get("accumulator_dtype", "float32")
    ).name
    output_dtype = np.dtype(
        descriptor.get("output_dtype", descriptor["storage_dtype"])
    ).name
    return manifest, table, accumulator_dtype, output_dtype


def _quantize(value: np.ndarray, dtype_name: str) -> np.ndarray:
    dtype = np.dtype(dtype_name)
    limit = float(np.finfo(dtype).max)
    rounded = np.clip(
        np.asarray(value, dtype=np.float64), -limit, limit
    ).astype(dtype)
    return rounded


def _new_state(dim: int, dtype_name: str) -> dict[str, Any]:
    return {
        "sum": np.zeros(dim, dtype=np.dtype(dtype_name)),
        "compensation": np.zeros(dim, dtype=np.float64),
        "count": 0,
    }


def _sequential_add(state: dict[str, Any], contribution: np.ndarray) -> None:
    value = np.asarray(contribution, dtype=state["sum"].dtype)
    old = state["sum"].astype(np.float64)
    candidate = old + value.astype(np.float64)
    use_old = np.abs(old) >= np.abs(value.astype(np.float64))
    state["compensation"] += np.where(
        use_old,
        (old - candidate) + value.astype(np.float64),
        (value.astype(np.float64) - candidate) + old,
    )
    state["sum"] = candidate.astype(state["sum"].dtype)
    state["count"] += 1


def run_reference(
    manifest_path: str | Path,
) -> dict[str, Any]:
    manifest, table, accumulator_dtype, output_dtype = _load(manifest_path)
    rows, dim = table.shape
    key_states: dict[tuple[int, int], dict[str, Any]] = {}
    frame_states: dict[int, dict[str, Any]] = {}
    frame_counts: dict[int, Counter[int]] = defaultdict(Counter)
    rejections: list[dict[str, Any]] = []

    for frame_position, frame in enumerate(manifest["frames"]):
        frame_id = int(frame["frame_id"])
        entries = frame.get("entries", [])
        if not entries:
            rejections.append(
                {
                    "code": "EMPTY_FRAME",
                    "frame_id": frame_id,
                    "frame_position": frame_position,
                }
            )
        for entry_position, entry in enumerate(entries):
            index = entry.get("index")
            weight = entry.get("weight")
            reason = None
            if isinstance(index, bool) or not isinstance(index, int):
                reason = "INDEX_NOT_INTEGER"
            elif not 0 <= index < rows:
                reason = "INDEX_OUT_OF_RANGE"
            elif (
                isinstance(weight, bool)
                or not isinstance(weight, (int, float))
                or not math.isfinite(float(weight))
            ):
                reason = "INVALID_WEIGHT"
            if reason is not None:
                rejections.append(
                    {
                        "code": reason,
                        "frame_id": frame_id,
                        "frame_position": frame_position,
                        "entry_position": entry_position,
                        "index": index,
                        "weight": weight,
                    }
                )
                continue

            weight_f32 = np.float32(weight)
            gathered = np.asarray(table[index], dtype=accumulator_dtype)
            contribution = np.asarray(
                gathered * weight_f32, dtype=accumulator_dtype
            )
            key = (frame_id, index)
            if key not in key_states:
                key_states[key] = _new_state(dim, accumulator_dtype)
            if frame_id not in frame_states:
                frame_states[frame_id] = _new_state(dim, accumulator_dtype)
            _sequential_add(key_states[key], contribution)
            _sequential_add(frame_states[frame_id], contribution)
            frame_counts[frame_id][index] += 1

    key_records: dict[str, Any] = {}
    for (frame_id, index), state in sorted(key_states.items()):
        reported = _quantize(
            state["sum"].astype(np.float64) + state["compensation"],
            output_dtype,
        )
        key_records[f"{frame_id}:{index}"] = {
            "frame_id": frame_id,
            "index": index,
            "count": state["count"],
            "vector": [float(value) for value in reported.tolist()],
        }

    frame_records: list[dict[str, Any]] = []
    for frame_id, state in sorted(frame_states.items()):
        reported = _quantize(
            state["sum"].astype(np.float64) + state["compensation"],
            output_dtype,
        )
        frame_records.append(
            {
                "frame_id": frame_id,
                "vector": [float(value) for value in reported.tolist()],
                "index_counts": {
                    str(index): count
                    for index, count in sorted(frame_counts[frame_id].items())
                },
                "count": int(sum(frame_counts[frame_id].values())),
            }
        )
    return {
        "implementation": "independent row-at-a-time Gather and sequential Scatter-Add",
        "accumulator_dtype": accumulator_dtype,
        "output_dtype": output_dtype,
        "frames": frame_records,
        "keys": key_records,
        "rejections": rejections,
    }


def compare_with_reference(
    analysis: Any, reference: dict[str, Any]
) -> dict[str, Any]:
    main_frames = {
        int(frame["frame_id"]): frame
        for frame in analysis.frame_aggregates["frames"]
    }
    ref_frames = {
        int(frame["frame_id"]): frame for frame in reference["frames"]
    }
    main_keys = {
        (int(frame["frame_id"]), int(key["index"])): key
        for frame in analysis.error_partition["frames"]
        for key in frame["keys"]
    }
    ref_keys = {
        (int(record["frame_id"]), int(record["index"])): record
        for record in reference["keys"].values()
    }

    frame_mismatches: list[dict[str, Any]] = []
    key_mismatches: list[dict[str, Any]] = []
    max_error = 0.0
    max_location: dict[str, Any] | None = None
    compared_elements = 0

    all_frame_ids = sorted(set(main_frames) | set(ref_frames))
    for frame_id in all_frame_ids:
        if frame_id not in main_frames or frame_id not in ref_frames:
            frame_mismatches.append(
                {
                    "frame_id": frame_id,
                    "reason": "missing_frame",
                    "main_present": frame_id in main_frames,
                    "reference_present": frame_id in ref_frames,
                }
            )
            continue
        main = np.asarray(main_frames[frame_id]["vector"])
        ref = np.asarray(ref_frames[frame_id]["vector"])
        if main.shape != ref.shape:
            frame_mismatches.append(
                {
                    "frame_id": frame_id,
                    "reason": "shape_mismatch",
                    "main_shape": list(main.shape),
                    "reference_shape": list(ref.shape),
                }
            )
            continue
        for dimension in range(main.shape[0]):
            compared_elements += 1
            difference = abs(float(main[dimension]) - float(ref[dimension]))
            if difference > max_error:
                max_error = difference
                max_location = {
                    "scope": "frame_vector",
                    "frame_id": frame_id,
                    "dimension": dimension,
                    "main": float(main[dimension]),
                    "reference": float(ref[dimension]),
                }
            if float(main[dimension]) != float(ref[dimension]):
                frame_mismatches.append(
                    {
                        "frame_id": frame_id,
                        "dimension": dimension,
                        "main": float(main[dimension]),
                        "reference": float(ref[dimension]),
                        "abs_error": difference,
                    }
                )
        main_counts = {
            str(index): int(count)
            for index, count in main_frames[frame_id]["index_counts"].items()
        }
        ref_counts = {
            str(index): int(count)
            for index, count in ref_frames[frame_id]["index_counts"].items()
        }
        if main_counts != ref_counts:
            frame_mismatches.append(
                {
                    "frame_id": frame_id,
                    "reason": "index_count_mismatch",
                    "main": main_counts,
                    "reference": ref_counts,
                }
            )

    for key in sorted(set(main_keys) | set(ref_keys)):
        if key not in main_keys or key not in ref_keys:
            key_mismatches.append(
                {
                    "frame_id": key[0],
                    "index": key[1],
                    "reason": "missing_key_result",
                    "main_present": key in main_keys,
                    "reference_present": key in ref_keys,
                }
            )
            continue
        main_count = int(main_keys[key]["count"])
        ref_count = int(ref_keys[key]["count"])
        main = np.asarray(main_keys[key]["reported_vector"])
        ref = np.asarray(ref_keys[key]["vector"])
        if main_count != ref_count:
            key_mismatches.append(
                {
                    "frame_id": key[0],
                    "index": key[1],
                    "reason": "count_mismatch",
                    "main": main_count,
                    "reference": ref_count,
                }
            )
        for dimension in range(min(main.shape[0], ref.shape[0])):
            if float(main[dimension]) != float(ref[dimension]):
                difference = abs(
                    float(main[dimension]) - float(ref[dimension])
                )
                key_mismatches.append(
                    {
                        "frame_id": key[0],
                        "index": key[1],
                        "dimension": dimension,
                        "main": float(main[dimension]),
                        "reference": float(ref[dimension]),
                        "abs_error": difference,
                    }
                )

    return {
        "status": (
            "PASS"
            if not frame_mismatches and not key_mismatches
            else "FAIL"
        ),
        "comparison": "exact element equality; no tolerance",
        "reference_implementation": reference["implementation"],
        "reference_reused_main_intermediates": False,
        "compared_frame_elements": compared_elements,
        "compared_frames": len(set(main_frames) | set(ref_frames)),
        "compared_key_results": len(set(main_keys) | set(ref_keys)),
        "frame_mismatches": frame_mismatches,
        "key_mismatches": key_mismatches,
        "mismatched_index_list": [
            {
                "frame_id": mismatch.get("frame_id"),
                "index": mismatch.get("index"),
            }
            for mismatch in key_mismatches
            if "index" in mismatch
        ],
        "max_error_location": max_location,
        "max_abs_error": max_error,
        "reference_rejection_count": len(reference["rejections"]),
        "main_rejection_count": len(analysis.parsed.rejections),
    }
