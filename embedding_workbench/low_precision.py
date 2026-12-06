from __future__ import annotations

import math

import numpy as np

from .reduction import TreeShape, build_tree_shape

FP16_MAX = float(np.finfo(np.float16).max)
FP16_MIN_POS = float(np.finfo(np.float16).tiny)
FP16_EPS = float(np.finfo(np.float16).eps)

ERROR_BAND_NAMES = [
    "exact",
    "le_1ulp_fp16",
    "le_10ulp_fp16",
    "le_1e-3_rel",
    "le_1e-2_rel",
    "gt_1e-2_rel",
]


def fp16_ulp(value: float) -> float:
    if not math.isfinite(value) or value == 0.0:
        return float(np.finfo(np.float16).tiny)
    exponent = math.floor(math.log2(abs(value)))
    return 2.0 ** exponent * FP16_EPS


def fp16_representable_interval(value: float) -> dict:
    if value == 0.0 or not math.isfinite(value):
        ulp = FP16_MIN_POS
    else:
        ulp = fp16_ulp(value)
    return {"center_fp32": float(value), "ulp": ulp, "lower": float(value) - ulp / 2.0, "upper": float(value) + ulp / 2.0}


def cast_to_fp16_tracked(
    values: np.ndarray, stage: str, leading_axis: str = "row"
) -> tuple[np.ndarray, list[dict]]:
    with np.errstate(over="ignore"):
        fp16 = values.astype(np.float16)
    saturated = np.abs(values) > FP16_MAX
    events: list[dict] = []
    for flat_index in np.flatnonzero(saturated):
        coords = np.unravel_index(flat_index, values.shape)
        original = float(values.flat[flat_index])
        event = {
            "stage": stage,
            "coordinates": [int(coord) for coord in coords],
            "original_fp32": original,
            "stored_fp16": float(np.sign(original) * FP16_MAX),
            "truncation": float(abs(original) - FP16_MAX),
        }
        if leading_axis == "row":
            event["row"] = int(coords[0])
            event["col"] = int(coords[1])
        else:
            event["chunk"] = int(coords[0])
            event["row"] = int(coords[1])
            event["col"] = int(coords[2])
        events.append(event)
    safe = np.where(np.isfinite(fp16.astype(np.float32)), fp16.astype(np.float32), np.sign(values) * FP16_MAX)
    return safe.astype(np.float32), events


def fp16_tree_reduce(fp16_partials: np.ndarray, shape: TreeShape) -> tuple[np.ndarray, list[list[dict]]]:
    current = fp16_partials.astype(np.float32).copy()
    ledger: list[list[dict]] = []
    overflow_events: list[dict] = []
    for level, level_pairs in enumerate(shape.pairings):
        width = current.shape[0]
        next_width = (width + 1) // 2
        nxt = np.zeros((next_width,) + current.shape[1:], dtype=np.float32)
        records: list[dict] = []
        carried = set(range(width))
        for left, right in level_pairs:
            with np.errstate(over="ignore"):
                summed = current[left] + current[right]
            overflow = ~np.isfinite(summed)
            if overflow.any():
                for flat_index in np.flatnonzero(overflow):
                    row, col = np.unravel_index(flat_index, summed.shape)
                    sign = np.sign(current[left][row, col] + current[right][row, col])
                    overflow_events.append(
                        {
                            "stage": "fp32_accumulation_overflow",
                            "level": level,
                            "node": left // 2,
                            "row": int(row),
                            "col": int(col),
                            "stored_fp16": float(sign * FP16_MAX),
                        }
                    )
                summed = np.where(overflow, np.sign(summed) * FP16_MAX, summed)
            nxt[left // 2] = summed
            carried.discard(left)
            carried.discard(right)
            records.append({"level": level, "node": left // 2, "kind": "pair", "left": left, "right": right})
        for lone in sorted(carried):
            nxt[lone // 2] = current[lone]
            records.append({"level": level, "node": lone // 2, "kind": "carry", "from": lone})
        ledger.append(records)
        current = nxt
    if shape.leaf_count == 0:
        return np.zeros(fp16_partials.shape[1:], dtype=np.float32), ledger, overflow_events
    return current[0], ledger, overflow_events


def _band_for(abs_err: float, rel_err: float, ulp_count: float) -> str:
    if abs_err == 0.0:
        return "exact"
    if ulp_count <= 1.0:
        return "le_1ulp_fp16"
    if ulp_count <= 10.0:
        return "le_10ulp_fp16"
    if rel_err <= 1e-3:
        return "le_1e-3_rel"
    if rel_err <= 1e-2:
        return "le_1e-2_rel"
    return "gt_1e-2_rel"


def low_precision_run(
    fp32_partials: np.ndarray,
    fp32_table: np.ndarray,
    vocab_size: int,
    embed_dim: int,
) -> dict:
    shape = build_tree_shape(fp32_partials.shape[0])
    fp16_leaf, leaf_events = cast_to_fp16_tracked(fp32_partials, "leaf_partial_cast", leading_axis="chunk")
    fp32_accum_table, tree_ledger, accum_events = fp16_tree_reduce(fp16_leaf, shape)
    fp16_stored, store_events = cast_to_fp16_tracked(fp32_accum_table, "final_row_store", leading_axis="row")

    row_reports: list[dict] = []
    partition_counts: dict[str, int] = {name: 0 for name in ERROR_BAND_NAMES}
    component_details: list[dict] = []
    for row in range(vocab_size):
        ref = fp32_table[row]
        got = fp16_stored[row]
        abs_err = np.abs(got - ref)
        denom = np.maximum(np.abs(ref), 1e-12)
        rel_err = abs_err / denom
        row_partitions: dict[str, int] = {name: 0 for name in ERROR_BAND_NAMES}
        intervals: list[dict] = []
        for col in range(embed_dim):
            ulp = fp16_ulp(float(ref[col]))
            ulp_count = float(abs_err[col]) / ulp if ulp else 0.0
            band = _band_for(float(abs_err[col]), float(rel_err[col]), ulp_count)
            row_partitions[band] += 1
            partition_counts[band] += 1
            interval = fp16_representable_interval(float(ref[col]))
            interval["component"] = col
            interval["stored_fp16"] = float(got[col])
            interval["absolute_error"] = float(abs_err[col])
            interval["relative_error"] = float(rel_err[col])
            interval["ulp_count"] = ulp_count
            interval["band"] = band
            intervals.append(interval)
            component_details.append(
                {
                    "embedding_index": row,
                    "component": col,
                    "reference_fp32": float(ref[col]),
                    "stored_fp16": float(got[col]),
                    "absolute_error": float(abs_err[col]),
                    "relative_error": float(rel_err[col]),
                    "ulp_count": ulp_count,
                    "band": band,
                }
            )
        row_reports.append(
            {
                "embedding_index": row,
                "reference_fp32": ref.tolist(),
                "stored_fp16": got.tolist(),
                "max_absolute_error": float(abs_err.max()),
                "max_relative_error": float(rel_err.max()),
                "representable_intervals": intervals,
                "band_counts": row_partitions,
            }
        )
    return {
        "tree_shape": shape.to_record(),
        "saturation_events": leaf_events + accum_events + store_events,
        "row_reports": row_reports,
        "component_details": component_details,
        "band_totals": partition_counts,
        "fp16_accumulated_table_fp32_dtype": fp32_accum_table.tolist(),
        "fp16_stored_table": fp16_stored.astype(np.float16).tolist(),
        "tree_ledger": tree_ledger,
    }
