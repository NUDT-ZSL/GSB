"""Neighborhood linear interpolation and two-sided linear prediction repair."""

from __future__ import annotations

import math
from typing import Any

from .audio import INT16_MAX, INT16_MIN, Recording


def _clipped(value: float) -> float:
    return max(float(INT16_MIN), min(float(INT16_MAX), value))


def _solve_linear_system(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    size = len(vector)
    augmented = [list(matrix[row]) + [vector[row]] for row in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        for item in range(column, size + 1):
            augmented[column][item] /= divisor
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor == 0.0:
                continue
            for item in range(column, size + 1):
                augmented[row][item] -= factor * augmented[column][item]
    return [augmented[row][size] for row in range(size)]


def _fit_ar(values: list[float], order: int, ridge: float) -> list[float] | None:
    if len(values) <= order:
        return None
    matrix = [[0.0 for _ in range(order)] for _ in range(order)]
    vector = [0.0 for _ in range(order)]
    for index in range(order, len(values)):
        history = [values[index - order + column] for column in range(order)]
        target = values[index]
        for row in range(order):
            vector[row] += history[row] * target
            for column in range(row, order):
                matrix[row][column] += history[row] * history[column]
    for row in range(order):
        for column in range(row):
            matrix[row][column] = matrix[column][row]
        matrix[row][row] += ridge
    return _solve_linear_system(matrix, vector)


def _linear_candidate(
    samples: list[int],
    start: int,
    end: int,
    round_start: int,
    round_end: int,
    context: int,
) -> list[float]:
    left_start = max(round_start, start - context)
    left_values = [float(value) for value in samples[left_start:start]]
    right_end = min(round_end, end + context)
    right_values = [float(value) for value in samples[end:right_end]]
    xs: list[float] = []
    ys: list[float] = []
    for offset, value in enumerate(left_values):
        xs.append(float(left_start + offset))
        ys.append(value)
    for offset, value in enumerate(right_values):
        xs.append(float(end + offset))
        ys.append(value)
    if not xs:
        return [0.0 for _ in range(start, end)]
    if len(xs) == 1:
        slope = 0.0
        intercept = ys[0]
    else:
        mean_x = sum(xs) / len(xs)
        mean_y = sum(ys) / len(ys)
        numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
        denominator = sum((x - mean_x) ** 2 for x in xs)
        slope = numerator / denominator if denominator > 0 else 0.0
        intercept = mean_y - slope * mean_x
    return [_clipped(intercept + slope * index) for index in range(start, end)]


def _lpc_candidate(
    samples: list[int],
    start: int,
    end: int,
    round_start: int,
    round_end: int,
    order: int,
    context: int,
    guard: int,
    ridge: float,
) -> tuple[list[float], list[float] | None, list[float] | None]:
    length = end - start
    left_limit = max(round_start, start - guard)
    left_context_start = max(round_start, left_limit - context)
    left_context = [float(value) for value in samples[left_context_start:left_limit]]
    right_limit = min(round_end, end + guard)
    right_context_end = min(round_end, right_limit + context)
    right_context = [float(value) for value in samples[right_limit:right_context_end]]

    coeffs = _fit_ar(left_context, order, ridge)
    forward: list[float] | None = None
    if coeffs is not None and len(left_context) >= order:
        history = left_context[-order:]
        predictions: list[float] = []
        for _ in range(length):
            next_value = sum(coeff * previous for coeff, previous in zip(coeffs, history, strict=True))
            if not math.isfinite(next_value):
                forward = None
                break
            predictions.append(_clipped(next_value))
            history = history[1:] + [predictions[-1]]
        if len(predictions) == length:
            forward = predictions

    backward: list[float] | None = None
    reversed_right = list(reversed(right_context))
    backward_coeffs = _fit_ar(reversed_right, order, ridge)
    if backward_coeffs is not None and len(reversed_right) >= order:
        history = reversed_right[-order:]
        predictions_reversed: list[float] = []
        for _ in range(length):
            next_value = sum(coeff * previous for coeff, previous in zip(backward_coeffs, history, strict=True))
            if not math.isfinite(next_value):
                backward = None
                break
            predictions_reversed.append(_clipped(next_value))
            history = history[1:] + [predictions_reversed[-1]]
        if len(predictions_reversed) == length:
            backward = list(reversed(predictions_reversed))

    if forward is None and backward is None:
        return _linear_candidate(samples, start, end, round_start, round_end, context), None, None
    if forward is None:
        return list(backward or []), None, backward
    if backward is None:
        return list(forward), forward, None
    combined: list[float] = []
    for index in range(length):
        right_weight = index / max(1, length - 1)
        left_weight = 1.0 - right_weight
        combined.append(_clipped(left_weight * forward[index] + right_weight * backward[index]))
    return combined, forward, backward


def _candidate_residual(
    candidate: list[float],
    samples: list[int],
    start: int,
    end: int,
    round_start: int,
    round_end: int,
    order: int,
    context: int,
    guard: int,
    ridge: float,
) -> tuple[float, float]:
    left_limit = max(round_start, start - guard)
    left_context = [float(value) for value in samples[max(round_start, left_limit - context):left_limit]]
    right_limit = min(round_end, end + guard)
    right_context = [float(value) for value in samples[right_limit:min(round_end, right_limit + context)]]
    totals = 0.0
    count = 0
    forward_coeffs = _fit_ar(left_context, order, ridge)
    if forward_coeffs is not None and len(left_context) >= order:
        history = left_context[-order:]
        for value in candidate:
            predicted = sum(
                coefficient * previous
                for coefficient, previous in zip(forward_coeffs, history, strict=True)
            )
            difference = value - predicted
            totals += difference * difference
            count += 1
            history = history[1:] + [value]
    reversed_candidate = list(reversed(candidate))
    reversed_right = list(reversed(right_context))
    backward_coeffs = _fit_ar(reversed_right, order, ridge)
    if backward_coeffs is not None and len(reversed_right) >= order:
        history = reversed_right[-order:]
        for value in reversed_candidate:
            predicted = sum(
                coefficient * previous
                for coefficient, previous in zip(backward_coeffs, history, strict=True)
            )
            difference = value - predicted
            totals += difference * difference
            count += 1
            history = history[1:] + [value]
    if count == 0:
        for index in range(len(candidate)):
            previous = candidate[index - 1] if index else float(samples[start - 1] if start > 0 else 0)
            differenced = candidate[index] - previous
            totals += differenced * differenced
            count += 1
    return float(totals), float(totals / max(1, count))


def repair_interval(
    repaired: Recording,
    mono: list[int],
    start: int,
    end: int,
    round_start: int,
    round_end: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    repair_config = config["repair"]
    context = int(repair_config["interpolation_context_samples"])
    order = int(repair_config["prediction_order"])
    prediction_context = int(repair_config["prediction_context_samples"])
    guard = int(repair_config["prediction_guard_samples"])
    ridge = float(repair_config["ridge"])
    max_repair = int(repair_config["max_repair_samples"])

    start = max(round_start, start)
    end = min(round_end, end)
    if start >= end:
        raise ValueError("repair interval is empty after round clipping")
    if end - start > max_repair:
        context = max(context, end - start)
    linear_values = _linear_candidate(mono, start, end, round_start, round_end, context)
    lpc_values, _, _ = _lpc_candidate(
        mono,
        start,
        end,
        round_start,
        round_end,
        order,
        prediction_context,
        guard,
        ridge,
    )
    linear_total, linear_mean = _candidate_residual(
        linear_values,
        mono,
        start,
        end,
        round_start,
        round_end,
        order,
        prediction_context,
        guard,
        ridge,
    )
    lpc_total, lpc_mean = _candidate_residual(
        lpc_values,
        mono,
        start,
        end,
        round_start,
        round_end,
        order,
        prediction_context,
        guard,
        ridge,
    )
    if not math.isfinite(lpc_total):
        lpc_total = float("inf")
        lpc_mean = float("inf")
    if lpc_mean <= linear_mean:
        method = "two_sided_linear_prediction"
        residual_total = lpc_total
        residual_mean = lpc_mean
    else:
        method = "neighborhood_linear_interpolation"
        residual_total = linear_total
        residual_mean = linear_mean

    for channel in repaired.channels:
        values = _method_values_for_channel(
            channel,
            start,
            end,
            round_start,
            round_end,
            method,
            context,
            order,
            prediction_context,
            guard,
            ridge,
        )
        for offset, value in enumerate(values):
            channel[start + offset] = int(round(_clipped(value)))

    return {
        "method": method,
        "residual_energy": round(residual_total, 6),
        "residual_mean_energy": round(residual_mean, 6),
        "method_scores": {
            "neighborhood_linear_interpolation": {
                "residual_energy": round(linear_total, 6),
                "residual_mean_energy": round(linear_mean, 6),
            },
            "two_sided_linear_prediction": {
                "residual_energy": round(lpc_total, 6),
                "residual_mean_energy": round(lpc_mean, 6),
            },
        },
    }


def _method_values_for_channel(
    channel: list[int],
    start: int,
    end: int,
    round_start: int,
    round_end: int,
    method: str,
    context: int,
    order: int,
    prediction_context: int,
    guard: int,
    ridge: float,
) -> list[float]:
    if method == "two_sided_linear_prediction":
        values, _, _ = _lpc_candidate(
            channel,
            start,
            end,
            round_start,
            round_end,
            order,
            prediction_context,
            guard,
            ridge,
        )
        return values
    return _linear_candidate(channel, start, end, round_start, round_end, context)
