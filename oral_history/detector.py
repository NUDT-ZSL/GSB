"""Energy-rise and zero-crossing-density pulse detector."""

from __future__ import annotations

from statistics import median
from typing import Any

from .config import config_digest
from .errors import degenerate_detection


def _window_bounds(index: int, start: int, end: int, half_window: int) -> tuple[int, int]:
    left = max(start, index - half_window)
    right = min(end, index + half_window + 1)
    return left, right


def _energy(prefix: list[float], left: int, right: int) -> float:
    return (prefix[right] - prefix[left]) / max(1, right - left)


def detect_round_pulses(
    mono: list[int],
    sample_rate: int,
    round_start: int,
    round_end: int,
    config: dict[str, Any],
    *,
    round_id: str,
) -> dict[str, Any]:
    detector = config["detector"]
    window = max(3, int(round(float(detector["short_window_ms"]) * sample_rate / 1000.0)))
    if window % 2 == 0:
        window += 1
    half_window = window // 2
    radius = max(window, int(round(float(detector["neighborhood_radius_ms"]) * sample_rate / 1000.0)))
    step = max(1, int(detector["median_step_samples"]))
    merge_gap = int(detector["merge_gap_samples"])
    min_interval = int(detector["min_interval_samples"])
    min_peak_amplitude = int(detector.get("min_peak_amplitude", 1))
    ratio_threshold = float(detector["energy_ratio_threshold"])
    zcr_threshold = float(detector["zero_crossing_density_threshold"])
    coverage_limit = float(detector["degenerate_coverage_ratio"])

    squares_prefix = [0.0]
    crossing_prefix = [0]
    previous_sign = None
    for index in range(len(mono)):
        value = mono[index]
        squares_prefix.append(squares_prefix[-1] + float(value) * value)
        sign = value >= 0
        if previous_sign is None:
            crossing_prefix.append(crossing_prefix[-1])
        else:
            crossing_prefix.append(crossing_prefix[-1] + (1 if sign != previous_sign else 0))
        previous_sign = sign

    coarse_centers = list(range(round_start, round_end, step))
    if not coarse_centers:
        coarse_centers = [round_start]
    coarse_energies = []
    for index in coarse_centers:
        left, right = _window_bounds(index, round_start, round_end, half_window)
        coarse_energies.append(_energy(squares_prefix, left, right))

    block_radius = max(1, radius // step)
    block_medians: list[float] = []
    for block_index, _center in enumerate(coarse_centers):
        lo_index = max(0, block_index - block_radius)
        hi_index = min(len(coarse_energies), block_index + block_radius + 1)
        nearby = coarse_energies[lo_index:hi_index]
        block_medians.append(median(nearby) if nearby else median(coarse_energies))

    detected: list[int] = []
    sample_features: dict[int, tuple[float, float, float]] = {}
    for index in range(round_start, round_end):
        if abs(mono[index]) < min_peak_amplitude:
            continue
        left, right = _window_bounds(index, round_start, round_end, half_window)
        energy = _energy(squares_prefix, left, right)
        crossings = crossing_prefix[right] - crossing_prefix[left + 1] if right - left > 1 else 0
        zcr = crossings / max(1, right - left - 1)
        block_index = min(
            len(block_medians) - 1,
            max(0, (index - round_start) // step),
        )
        local_median = block_medians[block_index]
        baseline = max(local_median, 1.0)
        ratio = energy / baseline
        if ratio >= ratio_threshold and zcr >= zcr_threshold:
            detected.append(index)
            sample_features[index] = (energy, ratio, zcr)

    raw_intervals: list[tuple[int, int]] = []
    for index in detected:
        if not raw_intervals or index - raw_intervals[-1][1] > merge_gap:
            raw_intervals.append([index, index + 1])
        else:
            raw_intervals[-1][1] = index + 1
    intervals: list[dict[str, Any]] = []
    covered_samples = 0
    for start, end in raw_intervals:
        if end - start < min_interval:
            continue
        if max(abs(mono[index]) for index in range(start, end)) < min_peak_amplitude:
            continue
        covered_samples += end - start
        peak_sample = max(
            range(start, end),
            key=lambda index: abs(mono[index]),
        )
        peak_amplitude = abs(mono[peak_sample])
        if peak_sample not in sample_features:
            left, right = _window_bounds(peak_sample, round_start, round_end, half_window)
            energy = _energy(squares_prefix, left, right)
            crossings = crossing_prefix[right] - crossing_prefix[left + 1] if right - left > 1 else 0
            zcr = crossings / max(1, right - left - 1)
            block_index = min(
                len(block_medians) - 1,
                max(0, (peak_sample - round_start) // step),
            )
            ratio = energy / max(block_medians[block_index], 1.0)
        else:
            energy, ratio, zcr = sample_features[peak_sample]
        intervals.append(
            {
                "round_id": round_id,
                "start_sample": start,
                "end_sample": end,
                "length_samples": end - start,
                "peak_sample": peak_sample,
                "peak_amplitude": peak_amplitude,
                "energy_ratio": round(ratio, 6),
                "zero_crossing_density": round(zcr, 6),
            }
        )

    round_samples = max(1, round_end - round_start)
    coverage = covered_samples / round_samples
    if coverage >= coverage_limit:
        raise degenerate_detection(
            "检测门限使当前轮次的几乎所有样本都被判为脉冲",
            round_id=round_id,
            round_start_sample=round_start,
            round_end_sample=round_end,
            detected_samples=covered_samples,
            round_samples=round_samples,
            coverage_ratio=round(coverage, 6),
            energy_ratio_threshold=ratio_threshold,
            zero_crossing_density_threshold=zcr_threshold,
        )

    return {
        "round_id": round_id,
        "round_start_sample": round_start,
        "round_end_sample": round_end,
        "intervals": intervals,
        "detected_sample_count": covered_samples,
        "coverage_ratio": round(coverage, 6),
        "params": {
            "short_window_samples": window,
            "neighborhood_radius_samples": radius,
            "median_step_samples": step,
            "energy_ratio_threshold": ratio_threshold,
            "zero_crossing_density_threshold": zcr_threshold,
            "merge_gap_samples": merge_gap,
            "min_peak_amplitude": min_peak_amplitude,
        },
        "config_digest": config_digest(config),
    }


def detection_signature(detection: dict[str, Any]) -> tuple[tuple[int, int], ...]:
    return tuple(
        (int(interval["start_sample"]), int(interval["end_sample"]))
        for interval in detection["intervals"]
    )


def assign_interval_ids(detections: list[dict[str, Any]]) -> None:
    counter = 0
    for detection in detections:
        for interval in detection["intervals"]:
            counter += 1
            interval["interval_id"] = f"D{counter:03d}"
