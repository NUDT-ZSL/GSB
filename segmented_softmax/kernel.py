"""Segmented, saturating, numerically stable row-softmax kernel."""

from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np

from .sanitize import sanitize_features


def segment_ranges(columns: int, segment_length: int) -> list[tuple[int, int]]:
    """Return half-open segment ranges covering ``[0, columns)`` exactly."""

    if isinstance(columns, bool) or not isinstance(columns, int) or columns < 1:
        raise ValueError("columns must be a positive integer")
    if (
        isinstance(segment_length, bool)
        or not isinstance(segment_length, int)
        or segment_length < 1
    ):
        raise ValueError("segment_length must be a positive integer")
    if segment_length > columns:
        raise ValueError(
            f"segment_length={segment_length} does not cover row width {columns}"
        )
    return [
        (int(start), int(min(start + segment_length, columns)))
        for start in range(0, columns, segment_length)
    ]


def _policy_limits(policy: Mapping[str, Any]) -> tuple[float, float]:
    max_finite = float(policy["max_finite"])
    min_subnormal = float(policy["min_subnormal"])
    return math.log(max_finite), math.log(min_subnormal)


def _saturating_exp(
    exponent: float,
    policy: Mapping[str, Any],
) -> tuple[float, str | None, float | None, str | None]:
    """Saturate ``exp(exponent)`` to the configured low-precision range.

    Returns ``(saturated_value, cause, raw_value, raw_value_text)``.
    ``raw_value`` is the untruncated exponent result when it is representable
    as a finite Python float. ``raw_value_text`` carries the mathematical
    sentinel for exponents outside that range.
    """

    log_max, log_min = _policy_limits(policy)
    exponent = float(exponent)
    max_finite = float(policy["max_finite"])
    min_subnormal = float(policy["min_subnormal"])

    if math.isnan(exponent):
        return min_subnormal, "underflow", None, "NaN"

    if exponent > log_max:
        if exponent <= 709.0:
            raw_value: float | None = math.exp(exponent)
            raw_text: str | None = None
        else:
            raw_value = None
            raw_text = "Infinity"
        return max_finite, "overflow", raw_value, raw_text

    if exponent < log_min:
        if exponent >= -745.0:
            raw_value = math.exp(exponent)
        else:
            raw_value = 0.0
        return min_subnormal, "underflow", raw_value, None

    result = math.exp(exponent)
    return result, None, result, None


def _event_record(
    event_index: int,
    row: int,
    column: int | None,
    segment_index: int | None,
    stage: str,
    cause: str,
    raw_exponent: float,
    raw_value: float | None,
    raw_value_text: str | None,
    saturated_value: float,
    policy: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "event_index": event_index,
        "row": row,
        "column": column,
        "segment_index": segment_index,
        "stage": stage,
        "cause": cause,
        "raw_exponent": raw_exponent,
        "raw_value": raw_value,
        "raw_value_text": raw_value_text,
        "saturated_value": saturated_value,
        "low_precision_format": policy["format"],
    }


def _row_saturation_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    overflow_positions = [
        {
            "row": event["row"],
            "column": event["column"],
            "segment_index": event["segment_index"],
            "stage": event["stage"],
        }
        for event in events
        if event["cause"] == "overflow"
    ]
    underflow_positions = [
        {
            "row": event["row"],
            "column": event["column"],
            "segment_index": event["segment_index"],
            "stage": event["stage"],
        }
        for event in events
        if event["cause"] == "underflow"
    ]
    return {
        "saturated": bool(events),
        "event_count": len(events),
        "overflow_count": len(overflow_positions),
        "underflow_count": len(underflow_positions),
        "causes": sorted({event["cause"] for event in events}),
        "overflow_positions": overflow_positions,
        "underflow_positions": underflow_positions,
    }


def run_segmented_softmax(
    features: np.ndarray,
    segment_length: int,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    """Run the segmented softmax and return probabilities plus a full ledger."""

    sanitized = sanitize_features(features, config)
    working = sanitized.working
    invalid_mask = sanitized.invalid_mask
    rows, columns = working.shape
    ranges = segment_ranges(columns, segment_length)
    policy = config["overflow_policy"]
    audit_raw = bool(policy["audit_raw_exponents"])
    apply_shifted = bool(policy["apply_to_shifted_exponents"])

    probabilities = np.zeros((rows, columns), dtype=np.float64)
    row_ledger: list[dict[str, Any]] = []
    saturation_events: list[dict[str, Any]] = []

    for row_index in range(rows):
        valid_row = ~invalid_mask[row_index]
        row_values = working[row_index]
        row_events: list[dict[str, Any]] = []
        segment_records: list[dict[str, Any]] = []
        shifted_values = np.zeros((columns,), dtype=np.float64)
        segment_max_values: list[float] = []

        for segment_index, (start, end) in enumerate(ranges):
            valid_segment = valid_row[start:end]
            segment_values = row_values[start:end]
            valid_count = int(np.count_nonzero(valid_segment))

            if valid_count:
                segment_max = float(np.max(segment_values[valid_segment]))
                valid_indices = np.flatnonzero(valid_segment)
                local_max_index = int(
                    valid_indices[
                        int(np.argmax(segment_values[valid_segment]))
                    ]
                )
                global_max_index = int(start + local_max_index)
            else:
                segment_max = 0.0
                global_max_index = None

            segment_exp_sum = 0.0
            segment_overflow = 0
            segment_underflow = 0
            for offset in range(start, end):
                column = offset
                if not valid_row[column]:
                    shifted_values[column] = 0.0
                    continue

                value = float(row_values[column])
                if audit_raw:
                    (
                        raw_saturated,
                        raw_cause,
                        raw_value,
                        raw_text,
                    ) = _saturating_exp(value, policy)
                    if raw_cause is not None:
                        event = _event_record(
                            len(saturation_events) + 1,
                            row_index,
                            column,
                            segment_index,
                            "raw_exponent_audit",
                            raw_cause,
                            value,
                            raw_value,
                            raw_text,
                            raw_saturated,
                            policy,
                        )
                        saturation_events.append(event)
                        row_events.append(event)
                        if raw_cause == "overflow":
                            segment_overflow += 1
                        else:
                            segment_underflow += 1

                shifted_exponent = value - segment_max
                if apply_shifted:
                    (
                        shifted_exp,
                        shifted_cause,
                        raw_value,
                        raw_text,
                    ) = _saturating_exp(shifted_exponent, policy)
                    if shifted_cause is not None:
                        event = _event_record(
                            len(saturation_events) + 1,
                            row_index,
                            column,
                            segment_index,
                            "segment_shifted_exponent",
                            shifted_cause,
                            shifted_exponent,
                            raw_value,
                            raw_text,
                            shifted_exp,
                            policy,
                        )
                        saturation_events.append(event)
                        row_events.append(event)
                        if shifted_cause == "overflow":
                            segment_overflow += 1
                        else:
                            segment_underflow += 1
                else:
                    shifted_exp = math.exp(shifted_exponent)

                shifted_values[column] = shifted_exp
                segment_exp_sum += shifted_exp

            segment_records.append(
                {
                    "segment_index": segment_index,
                    "start": start,
                    "end": end,
                    "length": end - start,
                    "valid_count": valid_count,
                    "max_value": segment_max if valid_count else None,
                    "max_index": global_max_index,
                    "exp_sum_shifted": segment_exp_sum,
                    "rescale_factor_to_row_max": None,
                    "scaled_exp_sum": None,
                    "saturation_overflow_count": segment_overflow,
                    "saturation_underflow_count": segment_underflow,
                }
            )
            if valid_count:
                segment_max_values.append(segment_max)

        row_max = float(max(segment_max_values)) if segment_max_values else 0.0
        denominator = 0.0
        for segment_record in segment_records:
            segment_max = (
                float(segment_record["max_value"])
                if segment_record["max_value"] is not None
                else row_max
            )
            scale_exponent = segment_max - row_max
            if apply_shifted:
                (
                    scale_factor,
                    scale_cause,
                    raw_value,
                    raw_text,
                ) = _saturating_exp(scale_exponent, policy)
                if scale_cause is not None:
                    event = _event_record(
                        len(saturation_events) + 1,
                        row_index,
                        None,
                        int(segment_record["segment_index"]),
                        "segment_rescale",
                        scale_cause,
                        scale_exponent,
                        raw_value,
                        raw_text,
                        scale_factor,
                        policy,
                    )
                    saturation_events.append(event)
                    row_events.append(event)
            else:
                scale_factor = math.exp(scale_exponent)

            segment_record["rescale_factor_to_row_max"] = float(scale_factor)
            scaled_sum = float(segment_record["exp_sum_shifted"]) * float(
                scale_factor
            )
            segment_record["scaled_exp_sum"] = scaled_sum
            denominator += scaled_sum

        if denominator > 0.0:
            for segment_record in segment_records:
                start = int(segment_record["start"])
                end = int(segment_record["end"])
                scale = float(segment_record["rescale_factor_to_row_max"])
                for column in range(start, end):
                    if valid_row[column]:
                        probabilities[row_index, column] = (
                            shifted_values[column] * scale / denominator
                        )
            probability_sum = float(np.sum(probabilities[row_index, :]))
            if not math.isfinite(probability_sum) or probability_sum <= 0.0:
                # The stable construction makes this unreachable for finite
                # inputs; keep an explicit finite fallback for audit safety.
                probabilities[row_index, :] = 0.0
                valid_count = int(np.count_nonzero(valid_row))
                if valid_count:
                    probabilities[row_index, valid_row] = 1.0 / valid_count
                else:
                    probabilities[row_index, :] = 1.0 / columns
                probability_sum = 1.0
        else:
            probabilities[row_index, :] = 1.0 / columns
            probability_sum = 1.0

        if np.count_nonzero(valid_row) == 0:
            probabilities[row_index, :] = 1.0 / columns
            probability_sum = 1.0
        elif np.count_nonzero(valid_row) < columns:
            probabilities[row_index, ~valid_row] = 0.0
            probability_sum = float(np.sum(probabilities[row_index, :]))
            if probability_sum > 0.0:
                probabilities[row_index, :] /= probability_sum
                probability_sum = float(np.sum(probabilities[row_index, :]))

        finite = bool(np.all(np.isfinite(probabilities[row_index, :])))
        nonzero = bool(probability_sum > 0.0)
        logsumexp = (
            row_max + math.log(denominator)
            if denominator > 0.0
            else math.log(columns)
        )

        row_ledger.append(
            {
                "row_index": row_index,
                "invalid_positions": [
                    int(column)
                    for column in np.flatnonzero(~valid_row)
                ],
                "all_invalid": bool(not np.any(valid_row)),
                "segment_boundaries": [
                    [int(start), int(end)] for start, end in ranges
                ],
                "segment_boundary_indices": [
                    int(ranges[0][0]),
                    *[int(end) for _, end in ranges],
                ],
                "segments": segment_records,
                "row_max_value": row_max,
                "rescale_factors_by_segment": [
                    float(record["rescale_factor_to_row_max"])
                    for record in segment_records
                ],
                "normalization_denominator": denominator,
                "normalization_rescale_factor": (
                    1.0 / denominator if denominator > 0.0 else 0.0
                ),
                "logsumexp": logsumexp,
                "probabilities": [
                    float(value) for value in probabilities[row_index, :]
                ],
                "probability_sum": probability_sum,
                "all_probabilities_finite": finite,
                "no_all_zero_probabilities": nonzero,
                "saturation": _row_saturation_summary(row_events),
            }
        )

    unique_cells = {
        (event["row"], event["column"])
        for event in saturation_events
        if event["column"] is not None
    }
    total_cells = rows * columns
    overflow_count = sum(
        event["cause"] == "overflow" for event in saturation_events
    )
    underflow_count = sum(
        event["cause"] == "underflow" for event in saturation_events
    )
    saturation_summary = {
        "policy": {
            "format": policy["format"],
            "mode": policy["mode"],
            "max_finite": float(policy["max_finite"]),
            "min_subnormal": float(policy["min_subnormal"]),
            "raw_exponent_audit_enabled": audit_raw,
            "shifted_exponent_saturation_enabled": apply_shifted,
        },
        "event_count": len(saturation_events),
        "overflow_count": overflow_count,
        "underflow_count": underflow_count,
        "saturated_cell_count": len(unique_cells),
        "cell_count": total_cells,
        "ratio": len(unique_cells) / total_cells if total_cells else 0.0,
        "event_ratio": (
            len(saturation_events) / total_cells if total_cells else 0.0
        ),
        "overflow_ratio": (
            overflow_count / total_cells if total_cells else 0.0
        ),
        "underflow_ratio": (
            underflow_count / total_cells if total_cells else 0.0
        ),
        "positions": saturation_events,
    }

    return {
        "implementation": "segmented_stable_saturating_softmax",
        "segment_length": segment_length,
        "shape": [int(rows), int(columns)],
        "segment_boundaries_global": [
            [int(start), int(end)] for start, end in ranges
        ],
        "segment_boundary_indices_global": [
            int(ranges[0][0]),
            *[int(end) for _, end in ranges],
        ],
        "probabilities": probabilities.tolist(),
        "probability_sums": [
            float(row_ledger[index]["probability_sum"])
            for index in range(rows)
        ],
        "all_probabilities_finite": bool(np.all(np.isfinite(probabilities))),
        "all_rows_have_nonzero_probability": all(
            record["no_all_zero_probabilities"] for record in row_ledger
        ),
        "invalid_input_positions": sanitized.invalid_positions,
        "all_invalid_rows": sanitized.all_invalid_rows,
        "saturation": saturation_summary,
        "row_ledger": row_ledger,
    }
