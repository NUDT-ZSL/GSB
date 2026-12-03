"""按探测逻辑时刻推进的滑动窗口统计与阈值变更分段。"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .model import Observation
from .config import ThresholdConfig, Thresholds
from .timeutil import to_iso_cst


def compute_window_stats(observations: list[Observation]) -> dict[str, Any]:
    """统计一个窗口内的失败、连续失败、超时占比与响应码分布。"""
    count = len(observations)
    failure_count = sum(1 for o in observations if o.result != "success")
    timeout_count = sum(1 for o in observations if o.is_timeout)

    consecutive_failures = 0
    for obs in reversed(observations):
        if obs.result == "success":
            break
        consecutive_failures += 1

    code_counter = Counter(o.response_code for o in observations)
    code_distribution = {str(code): code_counter[code] for code in sorted(code_counter)}
    timeout_ratio = round(timeout_count / count, 6) if count else 0.0

    return {
        "obs_count": count,
        "failure_count": failure_count,
        "consecutive_failures": consecutive_failures,
        "timeout_count": timeout_count,
        "timeout_ratio": timeout_ratio,
        "code_distribution": code_distribution,
    }


def _segment_stats(segment: list[Observation], regime: Thresholds) -> dict[str, Any]:
    stats = compute_window_stats(segment)
    times = [o.logical_time for o in segment]
    return {
        "threshold_version": regime.version,
        "thresholds": regime.to_dict(),
        "time_range": [min(times), max(times)],
        "time_range_iso": [to_iso_cst(min(times)), to_iso_cst(max(times))],
        "stats": stats,
    }


def build_boundaries(window: list[Observation], config: ThresholdConfig,
                     eval_time: int) -> dict[str, Any]:
    """构造窗口边界，并在跨过阈值变更时刻时按变更前后参数分段。"""
    window_start = window[0].logical_time
    window_end = window[-1].logical_time
    active = config.resolve(eval_time)

    # 按每条观测所属的生效阈值版本切分连续段。
    segments: list[dict[str, Any]] = []
    current_regime: Thresholds | None = None
    current_obs: list[Observation] = []
    for obs in window:
        regime = config.resolve(obs.logical_time)
        if current_regime is None:
            current_regime = regime
            current_obs = [obs]
        elif regime.version == current_regime.version:
            current_obs.append(obs)
        else:
            segments.append(_segment_stats(current_obs, current_regime))
            current_regime = regime
            current_obs = [obs]
    if current_regime is not None:
        segments.append(_segment_stats(current_obs, current_regime))

    crossed_changes: list[dict[str, Any]] = []
    obs_times = [o.logical_time for o in window]
    for change in config.changes():
        eff = change.effective_time
        if eff is None:
            continue
        has_before = any(t < eff for t in obs_times)
        has_after = any(t >= eff for t in obs_times)
        if has_before and has_after:
            crossed_changes.append({
                "version": change.version,
                "effective_time": eff,
                "effective_iso": to_iso_cst(eff),
                "new_thresholds": change.to_dict(),
            })

    return {
        "window_size_config": config.window_size,
        "window_obs_count": len(window),
        "window_start": window_start,
        "window_start_iso": to_iso_cst(window_start),
        "window_end": window_end,
        "window_end_iso": to_iso_cst(window_end),
        "evaluated_at": eval_time,
        "evaluated_at_iso": to_iso_cst(eval_time),
        "active_threshold_version": active.version,
        "active_thresholds": active.to_dict(),
        "crossed_changes": crossed_changes,
        "segment_count": len(segments),
        "segments": segments,
    }


def compute_instance_windows(instance_id: str,
                             observations: list[Observation],
                             config: ThresholdConfig) -> list[dict[str, Any]]:
    """对单个实例按时刻推进，产出逐时刻窗口统计值与所用边界。"""
    ordered = sorted(observations, key=lambda o: (o.logical_time, o.row_no))
    results: list[dict[str, Any]] = []
    size = config.window_size
    for index, obs in enumerate(ordered):
        window = ordered[max(0, index - size + 1): index + 1]
        stats = compute_window_stats(window)
        boundaries = build_boundaries(window, config, obs.logical_time)
        results.append({
            "instance_id": instance_id,
            "eval_time": obs.logical_time,
            "eval_iso": to_iso_cst(obs.logical_time),
            "window": stats,
            "boundaries": boundaries,
        })
    return results


def compute_all_windows(kept: list[Observation],
                        config: ThresholdConfig) -> dict[str, list[dict[str, Any]]]:
    by_instance: dict[str, list[Observation]] = {}
    for obs in kept:
        by_instance.setdefault(obs.instance_id, []).append(obs)
    return {
        instance_id: compute_instance_windows(instance_id, obs_list, config)
        for instance_id, obs_list in sorted(by_instance.items())
    }
