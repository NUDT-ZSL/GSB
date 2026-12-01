"""Deterministic time-window aggregation for sensor channels."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

import numpy as np

from .lexicon import CHANNEL_SPECS
from .models import BusinessError, ChannelEvidence


def parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError) as exc:
        raise BusinessError("E_INVALID_WINDOW", f"时窗时间格式无效: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=None)
    else:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def validate_window(
    log_item: dict[str, Any], readings_doc: dict[str, Any]
) -> tuple[datetime, datetime, list[dict[str, Any]]]:
    """Validate a sentence's time window and return ordered sample rows."""
    start_raw = log_item.get("window_start")
    end_raw = log_item.get("window_end")
    window_id = log_item.get("window_id")
    windows = readings_doc.get("windows", {})

    if isinstance(windows, list):
        windows = {
            str(item.get("window_id")): item
            for item in windows
            if isinstance(item, dict) and item.get("window_id") is not None
        }

    if (start_raw is None or end_raw is None) and window_id is not None:
        source = windows.get(str(window_id))
        if source is None:
            raise BusinessError(
                "E_INVALID_WINDOW", f"找不到时窗 {window_id!r} 的读数"
            )
        start_raw = source.get("start")
        end_raw = source.get("end")

    if start_raw is None or end_raw is None:
        raise BusinessError("E_INVALID_WINDOW", "句子缺少完整的时窗起止时间")

    try:
        start = parse_time(str(start_raw))
        end = parse_time(str(end_raw))
    except BusinessError:
        raise

    if end <= start:
        raise BusinessError(
            "E_INVALID_WINDOW", f"时窗结束时间 {end_raw!r} 不晚于开始时间 {start_raw!r}"
        )

    source = windows.get(str(window_id), {}) if window_id is not None else {}
    samples = source.get("samples", []) if isinstance(source, dict) else []
    if not samples:
        samples = readings_doc.get("samples", [])

    ordered = sorted(
        (row for row in samples if isinstance(row, dict)),
        key=lambda row: str(row.get("timestamp", "")),
    )
    filtered: list[dict[str, Any]] = []
    for row in ordered:
        ts_raw = row.get("timestamp")
        if ts_raw is None:
            continue
        ts = parse_time(str(ts_raw))
        if start <= ts <= end:
            filtered.append(row)

    if not filtered:
        raise BusinessError(
            "E_INVALID_WINDOW", "句子时窗内没有可用读数，整句隔离"
        )
    return start, end, filtered


def _mean(values: Iterable[float]) -> float:
    return float(np.mean(np.asarray(list(values), dtype=float)))


def _round(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 3)


def _classify_direction(delta: float, threshold: float) -> str:
    if delta >= threshold:
        return "up"
    if delta <= -threshold:
        return "down"
    return "steady"


def _classify_magnitude(delta: float, spec: dict[str, object]) -> str:
    absolute = abs(delta)
    if absolute >= float(spec["strong_threshold"]):
        return "strong"
    if absolute >= float(spec["mild_threshold"]):
        return "mild"
    return "none"


def _is_sustained(values: list[float], direction: str, threshold: float) -> bool:
    if direction == "steady" or len(values) < 3:
        return False
    increments = np.diff(np.asarray(values, dtype=float))
    if direction == "up":
        useful = increments[increments > 0]
        wrong = increments[increments < 0]
    else:
        useful = increments[increments < 0]
        wrong = increments[increments > 0]
    useful_sum = float(np.abs(useful).sum())
    wrong_sum = float(np.abs(wrong).sum())
    if useful_sum + wrong_sum == 0:
        return False
    return useful_sum / (useful_sum + wrong_sum) >= 0.72 and useful_sum >= threshold * 2


def aggregate_channel(
    samples: list[dict[str, Any]],
    channel: str,
) -> ChannelEvidence:
    spec = CHANNEL_SPECS[channel]
    unit = str(spec["unit"])
    raw_values: list[float | None] = []
    for row in samples:
        value = row.get(channel)
        if value is None:
            raw_values.append(None)
        else:
            try:
                raw_values.append(float(value))
            except (TypeError, ValueError):
                raw_values.append(None)

    total = len(samples)
    values = [value for value in raw_values if value is not None]
    coverage = len(values) / total if total else 0.0
    if total == 0 or len(values) < max(3, int(total * 0.8)) or coverage < 0.8:
        return ChannelEvidence(
            channel=channel,
            comparable=False,
            reason_code="E_INCOMPLETE_CHANNEL",
            reason=(
                f"通道有效读数 {len(values)}/{total}，覆盖不足，"
                "按不可比较处理"
            ),
            sample_count=total,
            coverage=round(coverage, 3),
            baseline_mean=None,
            baseline_min=None,
            baseline_max=None,
            endpoint_mean=None,
            endpoint_min=None,
            endpoint_max=None,
            interval_min=None,
            interval_max=None,
            delta=None,
            relative_change_pct=None,
            direction=None,
            magnitude=None,
            sustained=None,
            unit=unit,
        )

    # Use the first/last 25% (at least two points) as baseline and endpoint.
    edge = max(2, int(round(len(values) * 0.25)))
    baseline_values = values[:edge]
    endpoint_values = values[-edge:]
    baseline = _mean(baseline_values)
    endpoint = _mean(endpoint_values)
    delta = endpoint - baseline
    direction = _classify_direction(delta, float(spec["direction_threshold"]))
    magnitude = _classify_magnitude(delta, spec)
    sustained = _is_sustained(
        values, direction, float(spec["direction_threshold"])
    )

    return ChannelEvidence(
        channel=channel,
        comparable=True,
        reason_code=None,
        reason=None,
        sample_count=total,
        coverage=round(coverage, 3),
        baseline_mean=_round(baseline),
        baseline_min=_round(min(baseline_values)),
        baseline_max=_round(max(baseline_values)),
        endpoint_mean=_round(endpoint),
        endpoint_min=_round(min(endpoint_values)),
        endpoint_max=_round(max(endpoint_values)),
        interval_min=_round(min(values)),
        interval_max=_round(max(values)),
        delta=_round(delta),
        relative_change_pct=(
            _round(delta / baseline * 100.0) if baseline != 0 else None
        ),
        direction=direction,
        magnitude=magnitude,
        sustained=sustained,
        unit=unit,
    )


def aggregate_window(
    samples: list[dict[str, Any]], channels: Iterable[str]
) -> dict[str, ChannelEvidence]:
    unique = sorted(set(channels), key=_channel_index)
    return {channel: aggregate_channel(samples, channel) for channel in unique}


def _channel_index(channel: str) -> int:
    order = {
        "wind_speed": 0,
        "wave_height": 1,
        "visibility": 2,
        "sensor_status": 3,
    }
    return order.get(channel, 99)
