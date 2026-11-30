from __future__ import annotations

import itertools
import math
import time
from collections import OrderedDict
from typing import Any

import numpy as np


PRECISION_ALIASES = {
    "fp64": "fp64",
    "float64": "fp64",
    "double": "fp64",
    "fp32": "fp32",
    "float32": "fp32",
    "single": "fp32",
    "fp16": "fp16",
    "float16": "fp16",
    "half": "fp16",
}

ROUNDING_ALIASES = {
    "nearest_even": "nearest_even",
    "rn": "nearest_even",
    "nearest": "nearest_even",
    "toward_zero": "toward_zero",
    "rtz": "toward_zero",
    "truncate": "toward_zero",
    "toward_positive": "toward_positive",
    "rup": "toward_positive",
    "up": "toward_positive",
    "toward_negative": "toward_negative",
    "rdn": "toward_negative",
    "down": "toward_negative",
}

PRECISION_DTYPES = {
    "fp64": np.float64,
    "fp32": np.float32,
    "fp16": np.float16,
}

PRECISION_LABELS = {
    "fp64": "FP64 / 无低精度累加",
    "fp32": "FP32 / 单精度累加",
    "fp16": "FP16 / 半精度累加",
}

ROUNDING_LABELS = {
    "nearest_even": "就近偶数（RN）",
    "toward_zero": "向零截断（RTZ）",
    "toward_positive": "向正无穷（RUP）",
    "toward_negative": "向负无穷（RDN）",
}


class WorkbenchError(Exception):
    """A business error that rejects the complete input batch."""

    def __init__(
        self,
        code: str,
        config_item: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.config_item = config_item
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "config_item": self.config_item,
            "message": self.message,
            "details": self.details,
        }


def _is_integral_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value).is_integer()
    )


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _event_positions_label(positions: list[int]) -> list[int]:
    return [position + 1 for position in positions]


def _window_sort_key(label: int | str) -> tuple[int, Any]:
    if isinstance(label, int):
        return (0, label)
    return (1, str(label))


def _normalise_window_label(value: Any, position: int) -> int | str:
    if isinstance(value, bool) or value is None:
        raise WorkbenchError(
            "E_WINDOWS_INVALID",
            f"windows[{position}]",
            "分析窗标记必须是整数或非空字符串。",
            {"value": value},
        )
    if isinstance(value, int):
        return value
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip():
        return value
    raise WorkbenchError(
        "E_WINDOWS_INVALID",
        f"windows[{position}]",
        "分析窗标记必须是整数或非空字符串。",
        {"value": value},
    )


def _normalise_events(raw_events: Any) -> list[int]:
    if not isinstance(raw_events, list):
        raise WorkbenchError(
            "E_EVENTS_INVALID",
            "events",
            "事件索引清单必须是数组。",
            {"actual_type": type(raw_events).__name__},
        )
    events: list[int] = []
    for position, value in enumerate(raw_events):
        if not _is_integral_number(value):
            raise WorkbenchError(
                "E_EVENTS_INVALID",
                f"events[{position}]",
                "事件索引必须是有限整数。",
                {"position": position, "value": value},
            )
        events.append(int(value))
    return events


def _normalise_windows(raw_windows: Any, event_count: int) -> list[int | str]:
    if not isinstance(raw_windows, list):
        raise WorkbenchError(
            "E_WINDOWS_INVALID",
            "windows",
            "分析窗标记必须是数组。",
            {"actual_type": type(raw_windows).__name__},
        )
    if len(raw_windows) != event_count:
        raise WorkbenchError(
            "E_LENGTH_MISMATCH",
            "windows",
            "事件索引序列与分析窗标记长度不一致。",
            {
                "events_length": event_count,
                "windows_length": len(raw_windows),
                "required": "len(windows) == len(events)",
            },
        )
    return [
        _normalise_window_label(value, position)
        for position, value in enumerate(raw_windows)
    ]


def _normalise_embedding(raw_embedding: Any) -> tuple[np.ndarray, dict[str, Any]]:
    metadata: dict[str, Any] = {}
    values = raw_embedding
    if isinstance(raw_embedding, dict):
        metadata = {
            "description": raw_embedding.get("description", ""),
            "row_labels": raw_embedding.get("row_labels", []),
        }
        for key in ("values", "data", "matrix", "embedding"):
            candidate = raw_embedding.get(key)
            if candidate is not None:
                values = candidate
                break
        else:
            rows = raw_embedding.get("rows")
            if isinstance(rows, list):
                values = rows
            else:
                raise WorkbenchError(
                    "E_EMBEDDING_INVALID",
                    "embedding_table.values",
                    "嵌入表描述中缺少二维数值数组。",
                    {"accepted_keys": ["values", "data", "matrix", "embedding", "rows"]},
                )
    if not isinstance(values, list) or not values:
        raise WorkbenchError(
            "E_EMBEDDING_INVALID",
            "embedding_table",
            "嵌入表必须是非空二维数组。",
        )

    width: int | None = None
    parsed_rows: list[list[float]] = []
    for row_position, row in enumerate(values):
        if not isinstance(row, list) or not row:
            raise WorkbenchError(
                "E_EMBEDDING_INVALID",
                f"embedding_table.values[{row_position}]",
                "嵌入表每一行必须是非空数值数组。",
                {"row": row_position},
            )
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise WorkbenchError(
                "E_EMBEDDING_INVALID",
                f"embedding_table.values[{row_position}]",
                "嵌入表各行维度必须一致。",
                {
                    "row": row_position,
                    "expected_dimension": width,
                    "actual_dimension": len(row),
                },
            )
        parsed_row: list[float] = []
        for dimension, value in enumerate(row):
            if not _is_finite_number(value):
                raise WorkbenchError(
                    "E_EMBEDDING_INVALID",
                    f"embedding_table.values[{row_position}][{dimension}]",
                    "嵌入表只能包含有限数值。",
                    {"row": row_position, "dimension": dimension, "value": value},
                )
            parsed_row.append(float(value))
        parsed_rows.append(parsed_row)

    matrix = np.asarray(parsed_rows, dtype=np.float64)
    metadata.update({"rows": matrix.shape[0], "dimension": matrix.shape[1]})
    return matrix, metadata


def _normalise_options(raw_options: Any, event_count: int) -> dict[str, Any]:
    if raw_options is None:
        raw_options = {}
    if not isinstance(raw_options, dict):
        raise WorkbenchError(
            "E_OPTIONS_INVALID",
            "options",
            "options 必须是对象。",
            {"actual_type": type(raw_options).__name__},
        )

    default_chunk = raw_options.get("chunk_size", max(1, min(16, event_count)))
    if not _is_integral_number(default_chunk) or int(default_chunk) <= 0:
        raise WorkbenchError(
            "E_CHUNK_SIZE_INVALID",
            "options.chunk_size",
            "分块大小必须是正整数。",
            {"value": default_chunk, "required": "chunk_size > 0"},
        )
    primary_chunk_size = int(default_chunk)

    raw_chunk_sizes = raw_options.get("chunk_sizes", [primary_chunk_size])
    if not isinstance(raw_chunk_sizes, list) or not raw_chunk_sizes:
        raise WorkbenchError(
            "E_CHUNK_SIZE_INVALID",
            "options.chunk_sizes",
            "分块比较列表必须是非空整数数组。",
        )
    chunk_sizes: list[int] = []
    for position, value in enumerate(raw_chunk_sizes):
        if not _is_integral_number(value) or int(value) <= 0:
            raise WorkbenchError(
                "E_CHUNK_SIZE_INVALID",
                f"options.chunk_sizes[{position}]",
                "分块大小必须是正整数。",
                {"value": value, "required": "chunk_size > 0"},
            )
        chunk_sizes.append(int(value))
    chunk_sizes.append(primary_chunk_size)
    chunk_sizes = sorted(set(chunk_sizes))

    raw_precision = raw_options.get("precision", "fp16")
    precision = PRECISION_ALIASES.get(str(raw_precision).lower())
    if precision is None:
        raise WorkbenchError(
            "E_PRECISION_INVALID",
            "options.precision",
            "低精度累加档位不受支持。",
            {
                "value": raw_precision,
                "supported": ["fp64", "fp32", "fp16"],
            },
        )

    raw_rounding = raw_options.get("rounding", "nearest_even")
    rounding = ROUNDING_ALIASES.get(str(raw_rounding).lower())
    if rounding is None:
        raise WorkbenchError(
            "E_ROUNDING_INVALID",
            "options.rounding",
            "舍入规则不受支持。",
            {
                "value": raw_rounding,
                "supported": sorted(ROUNDING_LABELS),
            },
        )

    tolerance = raw_options.get("reference_tolerance", 1e-9)
    if not _is_finite_number(tolerance) or float(tolerance) < 0:
        raise WorkbenchError(
            "E_REFERENCE_TOLERANCE_INVALID",
            "options.reference_tolerance",
            "参考比对容差必须是大于或等于零的有限数值。",
            {"value": tolerance},
        )

    return {
        "primary_chunk_size": primary_chunk_size,
        "chunk_sizes": chunk_sizes,
        "precision": precision,
        "rounding": rounding,
        "reference_tolerance": float(tolerance),
    }


def _normalise_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise WorkbenchError(
            "E_CONFIG_INVALID",
            "$",
            "提交内容必须是配置对象。",
            {"actual_type": type(config).__name__},
        )
    events = _normalise_events(config.get("events"))
    windows = _normalise_windows(config.get("windows"), len(events))
    embedding, embedding_meta = _normalise_embedding(config.get("embedding_table"))
    options = _normalise_options(config.get("options"), len(events))

    row_count = int(embedding.shape[0])
    for position, index in enumerate(events):
        if index < 0 or index >= row_count:
            raise WorkbenchError(
                "E_INDEX_OUT_OF_RANGE",
                f"events[{position}]",
                "事件索引越出嵌入表行范围。",
                {
                    "event_position": position,
                    "index": index,
                    "valid_range": [0, row_count - 1],
                    "embedding_rows": row_count,
                },
            )

    unique_windows = sorted(set(windows), key=_window_sort_key)
    return {
        "events": events,
        "windows": windows,
        "embedding": embedding,
        "embedding_meta": embedding_meta,
        "unique_windows": unique_windows,
        "options": options,
    }


def quantize(
    values: np.ndarray | float,
    precision: str,
    rounding: str,
) -> np.ndarray:
    """Apply an explicit precision rounding step without changing the value dtype."""

    array = np.asarray(values, dtype=np.float64)
    if precision == "fp64":
        return array.copy()

    dtype = PRECISION_DTYPES[precision]
    with np.errstate(over="ignore", invalid="ignore"):
        nearest = array.astype(dtype).astype(np.float64)
    if rounding == "nearest_even":
        return nearest

    finite_exact = np.isfinite(array)
    adjusted = nearest.copy()
    if rounding == "toward_zero":
        mask = finite_exact & (np.abs(nearest) > np.abs(array))
        targets = np.zeros_like(nearest)
    elif rounding == "toward_positive":
        mask = finite_exact & (nearest < array)
        targets = np.full_like(nearest, np.inf)
    elif rounding == "toward_negative":
        mask = finite_exact & (nearest > array)
        targets = np.full_like(nearest, -np.inf)
    else:
        return nearest

    if np.any(mask):
        with np.errstate(over="ignore", invalid="ignore"):
            stepped = np.nextafter(
                nearest[mask].astype(dtype),
                targets[mask].astype(dtype),
                dtype=dtype,
            )
        adjusted[mask] = stepped.astype(np.float64)
    return adjusted


def _new_accumulator(dimension: int) -> np.ndarray:
    return np.zeros(dimension, dtype=np.float64)


def _accumulate(
    accumulator: np.ndarray,
    contribution: np.ndarray,
    precision: str,
    rounding: str,
) -> np.ndarray:
    with np.errstate(over="ignore", invalid="ignore"):
        candidate = accumulator + contribution
    return quantize(candidate, precision, rounding)


def _floats(values: np.ndarray) -> list[float]:
    return [float(value) for value in np.asarray(values, dtype=np.float64)]


def _vector_record(values: np.ndarray) -> dict[str, Any]:
    return {
        "values": _floats(values),
        "norm_l2": float(np.linalg.norm(values)),
        "norm_max": float(np.max(np.abs(values))) if values.size else 0.0,
    }


def _chunk_reports(
    embedding: np.ndarray,
    events: list[int],
    chunk_sizes: list[int],
) -> tuple[dict[int, dict[str, Any]], dict[int, np.ndarray]]:
    reports: dict[int, dict[str, Any]] = {}
    matrices: dict[int, np.ndarray] = {}
    row_width = int(embedding.shape[1])
    row_bytes = row_width * 8

    for chunk_size in chunk_sizes:
        started_all = time.perf_counter_ns()
        blocks: list[dict[str, Any]] = []
        gathered_blocks: list[np.ndarray] = []
        seen_global: set[int] = set()
        total_cross_block = 0
        total_intra_block = 0
        total_unique_fetches = 0

        for block_number, start in enumerate(range(0, len(events), chunk_size)):
            end = min(start + chunk_size, len(events))
            indices = np.asarray(events[start:end], dtype=np.int64)
            started = time.perf_counter_ns()
            gathered = np.take(embedding, indices, axis=0)
            elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000.0
            gathered_blocks.append(gathered)

            local_seen: set[int] = set()
            cross_block = 0
            intra_block = 0
            unique_fetches = 0
            for index in events[start:end]:
                if index in seen_global:
                    cross_block += 1
                elif index in local_seen:
                    intra_block += 1
                else:
                    unique_fetches += 1
                local_seen.add(index)
            seen_global.update(local_seen)
            total_cross_block += cross_block
            total_intra_block += intra_block
            total_unique_fetches += unique_fetches

            expected = embedding[indices]
            alignment_ok = bool(np.array_equal(gathered, expected))
            blocks.append(
                {
                    "block": block_number + 1,
                    "start_event": start,
                    "end_event_exclusive": end,
                    "event_count": int(end - start),
                    "read_rows": int(end - start),
                    "unique_row_fetches": unique_fetches,
                    "intra_block_duplicate_rows": intra_block,
                    "cross_block_repeat_rows": cross_block,
                    "read_bytes": int((end - start) * row_bytes),
                    "elapsed_ms": round(elapsed_ms, 6),
                    "alignment_ok": alignment_ok,
                }
            )

        total_elapsed_ms = (time.perf_counter_ns() - started_all) / 1_000_000.0
        matrix = (
            np.concatenate(gathered_blocks, axis=0)
            if gathered_blocks
            else np.empty((0, row_width), dtype=np.float64)
        )
        matrices[chunk_size] = matrix
        reports[chunk_size] = {
            "chunk_size": chunk_size,
            "event_count": len(events),
            "block_count": len(blocks),
            "total_read_rows": sum(block["read_rows"] for block in blocks),
            "total_unique_row_fetches": total_unique_fetches,
            "cross_block_repeat_rows": total_cross_block,
            "intra_block_duplicate_rows": total_intra_block,
            "cross_block_repeat_ratio": (
                total_cross_block / len(events) if events else 0.0
            ),
            "peak_block_rows": max(
                (block["event_count"] for block in blocks), default=0
            ),
            "peak_block_bytes": max(
                (block["read_bytes"] for block in blocks), default=0
            ),
            "gather_elapsed_ms": round(total_elapsed_ms, 6),
            "rows_per_ms": (
                len(events) / total_elapsed_ms if total_elapsed_ms > 0 else 0.0
            ),
            "all_blocks_aligned": all(block["alignment_ok"] for block in blocks),
            "blocks": blocks,
        }
    return reports, matrices


def _aggregate_by_window(
    embedding: np.ndarray,
    events: list[int],
    windows: list[int | str],
    unique_windows: list[int | str],
    options: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    dimension = int(embedding.shape[1])
    positions_by_window: "OrderedDict[int | str, list[int]]" = OrderedDict(
        (window, []) for window in unique_windows
    )
    for position, window in enumerate(windows):
        positions_by_window[window].append(position)

    aggregate_windows: list[dict[str, Any]] = []
    adjudications: list[dict[str, Any]] = []
    total_rounded_additions = 0
    precision = options["precision"]
    rounding = options["rounding"]

    for window in unique_windows:
        source_positions = positions_by_window[window]
        canonical_positions = sorted(
            source_positions, key=lambda position: (events[position], position)
        )
        accumulator = _new_accumulator(dimension)
        duplicate_event_count = 0
        groups = itertools.groupby(
            canonical_positions, key=lambda position: events[position]
        )

        for index, group_iter in groups:
            participants = list(group_iter)
            if len(participants) > 1:
                duplicate_event_count += len(participants) - 1
            group_accumulator = _new_accumulator(dimension)
            steps: list[dict[str, Any]] = []

            for sequence_number, position in enumerate(participants, start=1):
                contribution = embedding[events[position]]
                window_before = accumulator.copy()
                accumulator = _accumulate(
                    accumulator, contribution, precision, rounding
                )
                group_before = group_accumulator.copy()
                group_accumulator = _accumulate(
                    group_accumulator, contribution, precision, rounding
                )
                total_rounded_additions += int(precision != "fp64")
                if len(participants) > 1:
                    steps.append(
                        {
                            "sequence": sequence_number,
                            "event_position": position,
                            "event_no": position + 1,
                            "index": index,
                            "window_accumulator_before": _floats(window_before),
                            "group_accumulator_before": _floats(group_before),
                            "contribution": _floats(contribution),
                            "window_accumulator_after": _floats(accumulator),
                            "group_accumulator_after": _floats(group_accumulator),
                        }
                    )

            if len(participants) > 1:
                adjudications.append(
                    {
                        "window": window,
                        "index": index,
                        "occurrences": len(participants),
                        "merge_count": len(participants) - 1,
                        "participant_positions": participants,
                        "participant_event_nos": _event_positions_label(participants),
                        "merge_order_positions": participants,
                        "merge_order_event_nos": _event_positions_label(participants),
                        "ordering_rule": "index_ascending_then_original_event_position",
                        "group_sum": _floats(group_accumulator),
                        "steps": steps,
                    }
                )

        unique_indices = sorted({events[position] for position in source_positions})
        aggregate_windows.append(
            {
                "window": window,
                "event_count": len(source_positions),
                "unique_index_count": len(unique_indices),
                "duplicate_event_count": duplicate_event_count,
                "unique_indices": unique_indices,
                "event_positions": source_positions,
                "embedding_sum": _floats(accumulator),
            }
        )

    return aggregate_windows, adjudications, total_rounded_additions


def _full_precision_aggregate(
    embedding: np.ndarray,
    events: list[int],
    windows: list[int | str],
    unique_windows: list[int | str],
) -> list[dict[str, Any]]:
    dimension = int(embedding.shape[1])
    window_positions = {window: [] for window in unique_windows}
    for position, window in enumerate(windows):
        window_positions[window].append(position)

    result: list[dict[str, Any]] = []
    for window in unique_windows:
        accumulator = _new_accumulator(dimension)
        positions = window_positions[window]
        canonical = sorted(positions, key=lambda position: (events[position], position))
        for position in canonical:
            accumulator = accumulator + embedding[events[position]]
        result.append(
            {
                "window": window,
                "event_count": len(positions),
                "event_positions": positions,
                "embedding_sum": _floats(accumulator),
            }
        )
    return result


def _reference_forward(
    embedding: np.ndarray,
    events: list[int],
    windows: list[int | str],
    unique_windows: list[int | str],
) -> dict[str, Any]:
    """Full event-by-event gather followed by sequential arrival-order scatter-add."""

    dimension = int(embedding.shape[1])
    window_slot = {window: slot for slot, window in enumerate(unique_windows)}
    aggregate = np.zeros((len(unique_windows), dimension), dtype=np.float64)
    per_event_rows: list[list[float]] = []

    for position, index in enumerate(events):
        row = embedding[index].copy()
        per_event_rows.append(_floats(row))
        aggregate[window_slot[windows[position]]] += row

    averaged_windows = []
    for slot, window in enumerate(unique_windows):
        positions = [
            position for position, label in enumerate(windows) if label == window
        ]
        averaged_windows.append(
            {
                "window": window,
                "event_count": len(positions),
                "event_positions": positions,
                "indices": [events[position] for position in positions],
                "embedding_sum": _floats(aggregate[slot]),
            }
        )

    return {
        "method": "full_gather_then_sequential_arrival_scatter_add",
        "dtype": "float64",
        "event_rows": per_event_rows,
        "windows": averaged_windows,
    }


def _compare_with_reference(
    candidate_windows: list[dict[str, Any]],
    configured_windows: list[dict[str, Any]],
    reference: dict[str, Any],
    embedding: np.ndarray,
    events: list[int],
    windows: list[int | str],
    tolerance: float,
) -> dict[str, Any]:
    reference_by_window = {
        window["window"]: window for window in reference["windows"]
    }
    configured_by_window = {
        window["window"]: window for window in configured_windows
    }
    comparisons: list[dict[str, Any]] = []
    mismatched_windows = 0
    configured_mismatched_windows = 0

    for candidate in candidate_windows:
        window = candidate["window"]
        reference_window = reference_by_window[window]
        candidate_sum = np.asarray(candidate["embedding_sum"], dtype=np.float64)
        reference_sum = np.asarray(
            reference_window["embedding_sum"], dtype=np.float64
        )
        absolute_diff = np.abs(candidate_sum - reference_sum)
        denominator = np.maximum(np.abs(reference_sum), np.finfo(np.float64).tiny)
        relative_diff = absolute_diff / denominator
        max_abs_diff = float(np.max(absolute_diff)) if absolute_diff.size else 0.0
        max_rel_diff = float(np.max(relative_diff)) if relative_diff.size else 0.0
        matched = max_abs_diff <= tolerance
        if not matched:
            mismatched_windows += 1
        configured_sum = np.asarray(
            configured_by_window[window]["embedding_sum"], dtype=np.float64
        )
        configured_abs_diff = np.abs(configured_sum - reference_sum)
        configured_max_abs_diff = (
            float(np.max(configured_abs_diff)) if configured_abs_diff.size else 0.0
        )
        configured_matched = configured_max_abs_diff <= tolerance
        if not configured_matched:
            configured_mismatched_windows += 1

        differences: list[dict[str, Any]] = []
        if not matched:
            source_positions = reference_window["event_positions"]
            for dimension in np.flatnonzero(absolute_diff > tolerance):
                event_details = []
                for position in source_positions:
                    index = events[position]
                    event_details.append(
                        {
                            "event_position": position,
                            "event_no": position + 1,
                            "index": index,
                            "window": windows[position],
                            "contribution_to_dimension": float(
                                embedding[index, int(dimension)]
                            ),
                        }
                    )
                differences.append(
                    {
                        "dimension": int(dimension),
                        "candidate": float(candidate_sum[dimension]),
                        "reference": float(reference_sum[dimension]),
                        "abs_diff": float(absolute_diff[dimension]),
                        "rel_diff": float(relative_diff[dimension]),
                        "window_events": event_details,
                    }
                )

        comparisons.append(
            {
                "window": window,
                "event_count": candidate["event_count"],
                "event_positions": reference_window["event_positions"],
                "indices": reference_window["indices"],
                "candidate_sum": _floats(candidate_sum),
                "reference_sum": _floats(reference_sum),
                "configured_sum": _floats(configured_sum),
                "max_abs_diff": max_abs_diff,
                "max_rel_diff": max_rel_diff,
                "matched": matched,
                "configured_max_abs_diff": configured_max_abs_diff,
                "configured_matched": configured_matched,
                "differences": differences,
            }
        )

    return {
        "candidate_kind": "canonical_full_precision_scatter_add",
        "reference_kind": reference["method"],
        "tolerance": tolerance,
        "all_matched": mismatched_windows == 0,
        "mismatched_windows": mismatched_windows,
        "configured_mismatched_windows": configured_mismatched_windows,
        "configured_output_all_matched": configured_mismatched_windows == 0,
        "configured_output_note": (
            "低精度档位相对全精度参考的偏差属于显式舍入代价，详见 error_ledger。"
        ),
        "window_count": len(comparisons),
        "windows": comparisons,
    }


def _error_ledger(
    aggregate_windows: list[dict[str, Any]],
    reference: dict[str, Any],
    options: dict[str, Any],
    total_rounded_additions: int,
) -> dict[str, Any]:
    reference_by_window = {
        window["window"]: window for window in reference["windows"]
    }
    entries: list[dict[str, Any]] = []
    for window in aggregate_windows:
        value = np.asarray(window["embedding_sum"], dtype=np.float64)
        full = np.asarray(
            reference_by_window[window["window"]]["embedding_sum"], dtype=np.float64
        )
        signed_error = value - full
        absolute_error = np.abs(signed_error)
        denominator = np.maximum(np.abs(full), np.finfo(np.float64).tiny)
        relative_error = absolute_error / denominator
        components = []
        for dimension, (value_item, reference_item) in enumerate(zip(value, full)):
            components.append(
                {
                    "dimension": dimension,
                    "value": float(value_item),
                    "reference": float(reference_item),
                    "signed_error": float(signed_error[dimension]),
                    "abs_error": float(absolute_error[dimension]),
                    "relative_error": float(relative_error[dimension]),
                }
            )
        entries.append(
            {
                "window": window["window"],
                "event_count": window["event_count"],
                "rounded_additions": (
                    window["event_count"] if options["precision"] != "fp64" else 0
                ),
                "components": components,
                "max_abs_error": (
                    float(np.max(absolute_error)) if absolute_error.size else 0.0
                ),
                "mean_abs_error": (
                    float(np.mean(absolute_error)) if absolute_error.size else 0.0
                ),
                "rmse": (
                    float(np.sqrt(np.mean(np.square(absolute_error))))
                    if absolute_error.size
                    else 0.0
                ),
                "max_relative_error": (
                    float(np.max(relative_error)) if relative_error.size else 0.0
                ),
                "mean_signed_error": (
                    float(np.mean(signed_error)) if signed_error.size else 0.0
                ),
            }
        )

    all_max_abs = max(
        (entry["max_abs_error"] for entry in entries), default=0.0
    )
    all_mean_abs = (
        float(np.mean([entry["mean_abs_error"] for entry in entries]))
        if entries
        else 0.0
    )
    all_max_rel = max(
        (entry["max_relative_error"] for entry in entries), default=0.0
    )
    precision = options["precision"]
    rounding = options["rounding"]
    sources = [
        {
            "source": "full_precision_reference",
            "description": "独立参考实现：逐事件 Gather 后按到达序执行 float64 Scatter-Add。",
            "magnitude": 0.0,
        }
    ]
    if precision != "fp64":
        sources.append(
            {
                "source": "round_after_each_scatter_add",
                "description": (
                    f"每个 Scatter-Add 结果按 {PRECISION_LABELS[precision]} 与 "
                    f"{ROUNDING_LABELS[rounding]} 统一归整，再进入下一次累加。"
                ),
                "precision": precision,
                "rounding": rounding,
                "affected_additions": total_rounded_additions,
                "max_abs_error": all_max_abs,
                "mean_abs_error": all_mean_abs,
            }
        )

    return {
        "precision": precision,
        "rounding": rounding,
        "precision_label": PRECISION_LABELS[precision],
        "rounding_label": ROUNDING_LABELS[rounding],
        "reference_kind": reference["method"],
        "total_rounded_additions": total_rounded_additions,
        "max_abs_error": all_max_abs,
        "mean_abs_error": all_mean_abs,
        "max_relative_error": all_max_rel,
        "sources": sources,
        "windows": entries,
    }


def _cost_notes(chunk_reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not chunk_reports:
        return []
    ordered = sorted(chunk_reports, key=lambda item: item["chunk_size"])
    smallest = ordered[0]
    largest = ordered[-1]
    notes = [
        {
            "topic": "访存粒度",
            "observation": (
                f"分块从 {smallest['chunk_size']} 增至 {largest['chunk_size']} 时，"
                f"块数由 {smallest['block_count']} 降至 {largest['block_count']}，"
                f"单块峰值字节由 {smallest['peak_block_bytes']} 增至 "
                f"{largest['peak_block_bytes']}。"
            ),
            "tradeoff": "大块降低块调度开销并提高连续读取机会，但抬高单块瞬时占用。",
        },
        {
            "topic": "跨块重复",
            "observation": (
                f"跨块重复读取行数由 {smallest['cross_block_repeat_rows']} 变为 "
                f"{largest['cross_block_repeat_rows']}；块内重复合并行数由 "
                f"{smallest['intra_block_duplicate_rows']} 变为 "
                f"{largest['intra_block_duplicate_rows']}。"
            ),
            "tradeoff": (
                "小块更早结束当前块，重复索引更容易跨越块边界；大块把更多重复命中"
                "收进同一个块。"
            ),
        },
        {
            "topic": "确定性聚合",
            "observation": (
                "聚合顺序固定为分析窗、索引升序、原事件位置；分块仅改变 Gather "
                "访存账目，不参与 Scatter-Add 次序。"
            ),
            "tradeoff": "任意分块配置得到逐元素一致的聚合、裁决与误差账目。",
        },
    ]
    return notes


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return "NaN"
        return "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def execute(config: Any) -> dict[str, Any]:
    """Validate one complete batch, then compute all workbench artifacts."""

    normalised = _normalise_config(config)
    events = normalised["events"]
    windows = normalised["windows"]
    embedding = normalised["embedding"]
    unique_windows = normalised["unique_windows"]
    options = normalised["options"]

    chunk_reports_by_size, _ = _chunk_reports(
        embedding, events, options["chunk_sizes"]
    )
    chunk_reports = [
        chunk_reports_by_size[chunk_size] for chunk_size in options["chunk_sizes"]
    ]
    primary_chunk_report = chunk_reports_by_size[options["primary_chunk_size"]]

    aggregate_windows, adjudications, total_rounded_additions = _aggregate_by_window(
        embedding, events, windows, unique_windows, options
    )
    full_precision_windows = _full_precision_aggregate(
        embedding, events, windows, unique_windows
    )
    reference = _reference_forward(embedding, events, windows, unique_windows)
    comparison = _compare_with_reference(
        full_precision_windows,
        aggregate_windows,
        reference,
        embedding,
        events,
        windows,
        options["reference_tolerance"],
    )
    error_ledger = _error_ledger(
        aggregate_windows, reference, options, total_rounded_additions
    )

    duplicate_groups = len(adjudications)
    duplicate_events = sum(record["merge_count"] for record in adjudications)
    event_no_by_position = {position: position + 1 for position in range(len(events))}
    aggregate_windows = [
        {
            **window,
            "event_nos": [
                event_no_by_position[position]
                for position in window["event_positions"]
            ],
        }
        for window in aggregate_windows
    ]

    result = {
        "meta": {
            "event_count": len(events),
            "window_count": len(unique_windows),
            "embedding_rows": int(embedding.shape[0]),
            "embedding_dimension": int(embedding.shape[1]),
            "duplicate_group_count": duplicate_groups,
            "duplicate_event_count": duplicate_events,
            "embedding_description": normalised["embedding_meta"].get(
                "description", ""
            ),
            "row_labels": normalised["embedding_meta"].get("row_labels", []),
            "windows": unique_windows,
        },
        "config": {
            "primary_chunk_size": options["primary_chunk_size"],
            "chunk_sizes": options["chunk_sizes"],
            "precision": options["precision"],
            "rounding": options["rounding"],
            "reference_tolerance": options["reference_tolerance"],
            "precision_label": PRECISION_LABELS[options["precision"]],
            "rounding_label": ROUNDING_LABELS[options["rounding"]],
        },
        "aggregate": {
            "scope": "per_analysis_window",
            "ordering_rule": "window_then_index_ascending_then_event_position",
            "windows": aggregate_windows,
        },
        "adjudication": {
            "record_count": len(adjudications),
            "records": adjudications,
        },
        "error_ledger": error_ledger,
        "performance": {
            "primary_chunk_size": options["primary_chunk_size"],
            "primary": primary_chunk_report,
            "configurations": chunk_reports,
            "cost_notes": _cost_notes(chunk_reports),
        },
        "reference": {
            "method": reference["method"],
            "dtype": reference["dtype"],
            "windows": reference["windows"],
        },
        "comparison": comparison,
    }
    return _json_safe(result)
