"""Sliding-window attitude trend analysis with interpolation of lost frames."""

from __future__ import annotations

from typing import Any

import numpy as np

from .pose import unwrap_sequence, wrap_deg


LABEL_ZH = {
    "stable": "平稳",
    "oscillating": "振荡",
    "tilting": "倾斜加剧",
    "insufficient": "数据不足",
}
PRIMARY_CHANNELS = ("roll", "pitch")


def default_trend_config() -> dict[str, Any]:
    return {
        "window_size": 9,
        "min_window_samples": 5,
        "tilt_slope_threshold_deg_per_frame": 0.22,
        "tilt_min_change_deg": 1.4,
        "tilt_min_r2": 0.32,
        "oscillation_amplitude_threshold_deg": 1.0,
        "tilt_dominance_ratio": 1.85,
        "min_oscillation_period_frames": 2.5,
        "max_oscillation_period_frames": 12.0,
        "primary_channels": list(PRIMARY_CHANNELS),
    }


def _linear_fit(values: np.ndarray) -> dict[str, Any]:
    n = values.size
    t = np.arange(n, dtype=np.float64)
    slope, intercept = np.polyfit(t, values, 1)
    fitted = slope * t + intercept
    residual = values - fitted
    total = float(np.sum((values - np.mean(values)) ** 2))
    residual_sum = float(np.sum(residual**2))
    r2 = float(1.0 - residual_sum / total) if total > 1e-12 else 1.0
    return {
        "slope_deg_per_frame": float(slope),
        "intercept_deg": float(intercept),
        "fit_r2": float(np.clip(r2, 0.0, 1.0)),
        "total_change_deg": float(slope * max(n - 1, 1)),
        "residual_deg": residual,
    }


def _dominant_period(values: np.ndarray, residual: np.ndarray) -> dict[str, Any]:
    n = values.size
    if n < 4:
        return {
            "period_frames": None,
            "frequency_cycles_per_frame": None,
            "spectral_peak_ratio": None,
            "detrended_amplitude_deg": float((np.max(values - np.mean(values)) - np.min(values - np.mean(values)) / 2))
            if n
            else 0.0,
        }
    detrended = residual - np.mean(residual)
    amplitude = float((np.max(detrended) - np.min(detrended)) / 2.0) if n else 0.0
    window = np.hanning(n)
    spectrum = np.abs(np.fft.rfft(detrended * window)) ** 2
    if spectrum.size <= 1:
        return {
            "period_frames": None,
            "frequency_cycles_per_frame": None,
            "spectral_peak_ratio": None,
            "detrended_amplitude_deg": amplitude,
        }
    candidates = spectrum[1:]
    peak_index = int(np.argmax(candidates)) + 1
    peak_power = float(spectrum[peak_index])
    other_power = float(np.sum(spectrum[1:]) - peak_power)
    ratio = peak_power / max(other_power, 1e-12)
    frequency = peak_index / float(n)
    period = 1.0 / frequency if frequency > 0 else None
    return {
        "period_frames": float(period) if period is not None else None,
        "frequency_cycles_per_frame": float(frequency),
        "spectral_peak_ratio": float(ratio),
        "detrended_amplitude_deg": amplitude,
        "detrended_series_deg": [float(v) for v in detrended],
    }


def _joint_trend_fit(values: np.ndarray, config: dict[str, Any]) -> dict[str, Any]:
    """Fit an offset + linear trend + one sinusoid simultaneously.

    A short sliding window can contain only one or two oscillation cycles.  A
    plain linear fit then mistakes the phase of a sine for a persistent slope.
    Searching the oscillation period jointly with the linear term separates a
    genuine ramp from an oscillatory half-cycle.
    """

    n = values.size
    t = np.arange(n, dtype=np.float64)
    min_period = max(2.5, float(config.get("min_oscillation_period_frames", 2.5)))
    max_period = max(min_period + 1.0, float(config.get("max_oscillation_period_frames", 12.0)))
    # Require at least roughly 1.2 cycles in the window; otherwise a sinusoid
    # can absorb an entire monotonic ramp and falsely erase the tilt.
    search_max = min(max_period, max(min_period + 1.0, n / 1.2))
    best: dict[str, Any] | None = None
    for period in np.arange(min_period, search_max + 0.05, 0.1):
        phase = 2.0 * np.pi * t / period
        design = np.column_stack((np.ones(n), t, np.sin(phase), np.cos(phase)))
        coefficients, _, _, _ = np.linalg.lstsq(design, values, rcond=None)
        fitted = design @ coefficients
        sse = float(np.sum((values - fitted) ** 2))
        if best is None or sse < best["sse"] - 1e-12:
            best = {
                "sse": sse,
                "period": float(period),
                "coefficients": coefficients,
                "fitted": fitted,
            }
    if best is None:
        fit = _linear_fit(values)
        fit["period_frames"] = None
        fit["detrended_amplitude_deg"] = 0.0
        return fit

    coefficients = best["coefficients"]
    fitted = best["fitted"]
    slope = float(coefficients[1])
    intercept = float(coefficients[0])
    amplitude = float(np.hypot(coefficients[2], coefficients[3]))
    residual = values - fitted
    total = float(np.sum((values - np.mean(values)) ** 2))
    residual_sum = float(np.sum(residual**2))
    r2 = float(1.0 - residual_sum / total) if total > 1e-12 else 1.0
    return {
        "slope_deg_per_frame": slope,
        "intercept_deg": intercept,
        "fit_r2": float(np.clip(r2, 0.0, 1.0)),
        "total_change_deg": float(slope * max(n - 1, 1)),
        "period_frames": float(best["period"]),
        "frequency_cycles_per_frame": float(1.0 / best["period"]),
        "spectral_peak_ratio": None,
        "detrended_amplitude_deg": amplitude,
        "residual_deg": residual,
        "model": "offset_plus_linear_plus_sinusoid",
    }


def _classify_statistics(stats: dict[str, Any], config: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    primary = tuple(config.get("primary_channels", PRIMARY_CHANNELS))
    slope_threshold = float(config["tilt_slope_threshold_deg_per_frame"])
    min_change = float(config["tilt_min_change_deg"])
    min_r2 = float(config["tilt_min_r2"])
    amp_threshold = float(config["oscillation_amplitude_threshold_deg"])
    dominance_ratio = float(config.get("tilt_dominance_ratio", 1.85))
    min_period = float(config["min_oscillation_period_frames"])
    max_period = float(config["max_oscillation_period_frames"])

    tilt_evidence: list[dict[str, Any]] = []
    oscillation_evidence: list[dict[str, Any]] = []
    oscillation_by_channel: dict[str, dict[str, Any]] = {}
    for channel in primary:
        channel_stats = stats[channel]
        slope = channel_stats["slope_deg_per_frame"]
        change = channel_stats["total_change_deg"]
        r2 = channel_stats["fit_r2"]
        if abs(slope) >= slope_threshold and abs(change) >= min_change and r2 >= min_r2:
            tilt_evidence.append(
                {
                    "channel": channel,
                    "rule": "abs(slope)>=threshold AND abs(total_change)>=threshold AND fit_r2>=threshold",
                    "slope_deg_per_frame": slope,
                    "total_change_deg": change,
                    "fit_r2": r2,
                    "thresholds": {
                        "slope": slope_threshold,
                        "change": min_change,
                        "r2": min_r2,
                    },
                }
            )
        period = channel_stats["period_frames"]
        amplitude = channel_stats["detrended_amplitude_deg"]
        if amplitude >= amp_threshold and period is not None and min_period <= period <= max_period:
            item = {
                "channel": channel,
                "rule": "detrended_amplitude>=threshold AND min_period<=dominant_period<=max_period",
                "detrended_amplitude_deg": amplitude,
                "period_frames": period,
                "thresholds": {"amplitude": amp_threshold, "period_range": [min_period, max_period]},
            }
            oscillation_evidence.append(item)
            oscillation_by_channel[channel] = item

    if tilt_evidence:
        # A single half-cycle of a large oscillation also produces a positive
        # slope and high R².  Distinguish it by comparing the window's net
        # displacement with the channel's own oscillation amplitude.
        genuine_tilt = []
        for item in tilt_evidence:
            channel = item["channel"]
            oscillation = oscillation_by_channel.get(channel)
            amplitude = (
                float(oscillation["detrended_amplitude_deg"])
                if oscillation is not None
                else float(stats[channel]["detrended_amplitude_deg"])
            )
            change = abs(float(item["total_change_deg"]))
            if (
                amplitude >= amp_threshold
                and oscillation is not None
                and change < dominance_ratio * 2.0 * amplitude
            ):
                continue
            genuine_tilt.append(item)
        if genuine_tilt:
            return "tilting", genuine_tilt + oscillation_evidence
        if oscillation_evidence:
            return "oscillating", oscillation_evidence
        return "stable", []
    if oscillation_evidence:
        return "oscillating", oscillation_evidence
    return "stable", []


def analyze_window(values_by_channel: dict[str, np.ndarray], config: dict[str, Any]) -> dict[str, Any]:
    stats: dict[str, Any] = {}
    for channel, values in values_by_channel.items():
        fit = _joint_trend_fit(values, config) if values.size >= 6 else _linear_fit(values)
        fit.pop("residual_deg", None)
        fast_period = _dominant_period(values, values - np.mean(values))
        fit.setdefault("period_frames", fast_period.get("period_frames"))
        fit.setdefault("frequency_cycles_per_frame", fast_period.get("frequency_cycles_per_frame"))
        fit.setdefault("spectral_peak_ratio", fast_period.get("spectral_peak_ratio"))
        fit.setdefault("detrended_amplitude_deg", fast_period.get("detrended_amplitude_deg", 0.0))
        stats[channel] = fit
    label, evidence = _classify_statistics(stats, config)
    return {
        "label": label,
        "label_zh": LABEL_ZH[label],
        "channels": stats,
        "evidence": evidence,
    }


def build_trend_series(
    frame_records: list[dict[str, Any]],
    *,
    fps: float,
) -> dict[str, Any]:
    """Build interpolation records and per-frame trend flags."""

    raw: dict[str, list[float | None]] = {"roll": [], "pitch": [], "yaw": []}
    for record in frame_records:
        pose = record.get("pose")
        if pose and record.get("tracking_status") == "tracked":
            raw["roll"].append(float(pose["roll_deg"]))
            raw["pitch"].append(float(pose["pitch_deg"]))
            raw["yaw"].append(float(pose["yaw_deg"]))
        else:
            raw["roll"].append(None)
            raw["pitch"].append(None)
            raw["yaw"].append(None)

    # Yaw is unwrapped on the measured samples before interpolation, so a gap
    # spanning the ±180° seam cannot produce a 350° straight-line jump.
    unwrapped_yaw = unwrap_sequence(raw["yaw"])
    sources: dict[str, list[float | None]] = {
        "roll": raw["roll"],
        "pitch": raw["pitch"],
        "yaw": unwrapped_yaw,
    }
    interpolated: dict[str, list[float | None]] = {}
    interpolation_records: dict[str, list[dict[str, Any] | None]] = {}

    for channel, values in sources.items():
        filled: list[float | None] = list(values)
        records: list[dict[str, Any] | None] = [None] * len(values)
        good = [i for i, value in enumerate(values) if value is not None]
        for i, value in enumerate(values):
            if value is not None:
                records[i] = {
                    "method": "measured",
                    "interpolated": False,
                    "source_frames": [i],
                    "alert_eligible": bool(frame_records[i].get("tracking_status") == "tracked"),
                }
                continue
            previous = max((j for j in good if j < i), default=None)
            following = min((j for j in good if j > i), default=None)
            if previous is not None and following is not None:
                previous_value = values[previous]
                following_value = values[following]
                if previous_value is not None and following_value is not None:
                    ratio = (i - previous) / float(following - previous)
                    filled[i] = float(previous_value) + ratio * float(following_value - previous_value)
                    records[i] = {
                        "method": f"linear_between_{previous}_{following}",
                        "interpolated": True,
                        "source_frames": [previous, following],
                        "alert_eligible": False,
                    }
                    continue
            # End-of-sequence gaps may continue the nearest measured value, but
            # they are still explicitly flagged as interpolation placeholders.
            nearest = previous if previous is not None else following
            if nearest is not None and values[nearest] is not None:
                filled[i] = float(values[nearest])
                records[i] = {
                    "method": f"edge_hold_from_{nearest}",
                    "interpolated": True,
                    "source_frames": [nearest],
                    "alert_eligible": False,
                }
        interpolated[channel] = filled
        interpolation_records[channel] = records

    participation = []
    for i, record in enumerate(frame_records):
        included = all(interpolated[channel][i] is not None for channel in ("roll", "pitch"))
        interpolated_any = any(
            bool(interpolation_records[channel][i] and interpolation_records[channel][i]["interpolated"])
            for channel in ("roll", "pitch", "yaw")
        )
        participation.append(
            {
                "frame": i,
                "trend_included": included,
                "interpolated": interpolated_any,
                "alert_eligible": bool(frame_records[i].get("tracking_status") == "tracked"),
                "source_frames": sorted(
                    {
                        source
                        for channel in ("roll", "pitch", "yaw")
                        for source in (interpolation_records[channel][i] or {}).get("source_frames", [i])
                    }
                ),
                "method": (
                    interpolation_records["roll"][i]["method"]
                    if interpolation_records["roll"][i]
                    else "unavailable"
                ),
            }
        )

    return {
        "fps": fps,
        "channels": interpolated,
        "interpolation": interpolation_records,
        "participation": participation,
    }


def analyze_trends(
    frame_records: list[dict[str, Any]],
    *,
    fps: float,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = {**default_trend_config(), **(config or {})}
    window_size = int(cfg["window_size"])
    if window_size < 3:
        raise ValueError("trend window_size must be >= 3")
    series = build_trend_series(frame_records, fps=fps)
    frame_labels: list[dict[str, Any]] = []
    windows: list[dict[str, Any]] = []

    for i in range(len(frame_records)):
        start = max(0, i - window_size + 1)
        indices = list(range(start, i + 1))
        channels: dict[str, np.ndarray] = {}
        unavailable = False
        for channel in ("roll", "pitch", "yaw"):
            vals = [
                series["channels"][channel][j]
                for j in indices
                if series["channels"][channel][j] is not None
            ]
            if len(vals) < int(cfg["min_window_samples"]):
                unavailable = True
            channels[channel] = np.asarray(vals, dtype=np.float64)
        if unavailable or any(channels[c].size < int(cfg["min_window_samples"]) for c in channels):
            entry = {
                "frame": i,
                "window_start": start,
                "window_end": i,
                "label": "insufficient",
                "label_zh": LABEL_ZH["insufficient"],
                "channels": {},
                "evidence": [],
                "window_sample_count": int(channels["roll"].size),
                "interpolated_frames": [
                    j for j in indices if series["participation"][j]["interpolated"]
                ],
            }
        else:
            stats = analyze_window(channels, cfg)
            entry = {
                "frame": i,
                "window_start": start,
                "window_end": i,
                "label": stats["label"],
                "label_zh": stats["label_zh"],
                "channels": stats["channels"],
                "evidence": stats["evidence"],
                "window_sample_count": int(channels["roll"].size),
                "interpolated_frames": [
                    j for j in indices if series["participation"][j]["interpolated"]
                ],
            }
        frame_labels.append(entry)
        windows.append(
            {
                "frame": i,
                "start": start,
                "end": i,
                "label": entry["label"],
                "label_zh": entry["label_zh"],
            }
        )

    final = frame_labels[-1] if frame_labels else {
        "label": "insufficient",
        "label_zh": LABEL_ZH["insufficient"],
        "channels": {},
        "evidence": [],
        "window_start": 0,
        "window_end": -1,
    }
    counts = {label: 0 for label in LABEL_ZH}
    for entry in frame_labels:
        counts[entry["label"]] += 1
    transitions = []
    previous_label = None
    for entry in frame_labels:
        if entry["label"] != previous_label and entry["label"] != "insufficient":
            transitions.append(
                {
                    "frame": entry["frame"],
                    "from": previous_label,
                    "to": entry["label"],
                    "window_start": entry["window_start"],
                }
            )
            previous_label = entry["label"]

    return {
        "config": cfg,
        "frame_labels": frame_labels,
        "windows": windows,
        "participation": series["participation"],
        "series": {
            "roll_deg": series["channels"]["roll"],
            "pitch_deg": series["channels"]["pitch"],
            "yaw_deg": [None if value is None else float(wrap_deg(value)) for value in series["channels"]["yaw"]],
            "yaw_unwrapped_deg": series["channels"]["yaw"],
        },
        "interpolation_records": series["interpolation"],
        "overall": {
            "label": final["label"],
            "label_zh": final["label_zh"],
            "evaluation_window": {
                "start": final["window_start"],
                "end": final["window_end"],
                "frame_count": final.get("window_sample_count", 0),
            },
            "statistics": final.get("channels", {}),
            "basis": final.get("evidence", []),
        },
        "label_counts": counts,
        "label_transitions": transitions,
    }
