"""Configuration loading and validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from .defaults import (
    DEFAULT_ANALYSIS,
    DEFAULT_DURATION_SAMPLES,
    DEFAULT_EVENTS,
    DEFAULT_TEMPLATES,
    NOISE_TIERS,
    SAMPLE_RATE,
)
from .errors import BusinessError


MODULATION_BY_TYPE = {
    "start_stop": "transient",
    "door_chime": "transient",
    "motor_whine": "steady",
    "impact": "transient",
}


def default_config() -> dict:
    return {
        "seed": 42,
        "sample_rate": SAMPLE_RATE,
        "duration_samples": DEFAULT_DURATION_SAMPLES,
        "noise_tier": "medium",
        "calibration_noise_tiers": ["low", "medium", "high"],
        "outputs": {
            "samples_dir": "samples",
            "truth_dir": "truth",
            "results_dir": "results",
            "configs_dir": "configs",
        },
        "events": copy.deepcopy(DEFAULT_EVENTS),
        "analysis": copy.deepcopy(DEFAULT_ANALYSIS),
        "templates": copy.deepcopy(DEFAULT_TEMPLATES),
    }


def write_default_config(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = default_config()
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _expect_int(value, name: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise BusinessError("E_INVALID_CONFIG", f"{name} 必须为整数", {"field": name})
    if minimum is not None and value < minimum:
        raise BusinessError(
            "E_INVALID_CONFIG", f"{name} 不得小于 {minimum}", {"field": name, "value": value}
        )
    return value


def _expect_number(value, name: str, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BusinessError("E_INVALID_CONFIG", f"{name} 必须为数值", {"field": name})
    result = float(value)
    if minimum is not None and result < minimum:
        raise BusinessError(
            "E_INVALID_CONFIG", f"{name} 不得小于 {minimum}", {"field": name, "value": value}
        )
    return result


def load_config(path: Path | None) -> dict:
    config = default_config()
    if path is not None:
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BusinessError(
                "E_INVALID_CONFIG", f"无法读取配置文件: {exc}", {"path": str(path)}
            ) from exc
        if not isinstance(user, dict):
            raise BusinessError("E_INVALID_CONFIG", "配置文件顶层必须是对象")
        _deep_update(config, user)
    return validate_config(config)


def _deep_update(base: dict, override: dict) -> None:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = copy.deepcopy(value)


def validate_config(config: dict) -> dict:
    config["sample_rate"] = _expect_int(config.get("sample_rate"), "sample_rate", 1)
    config["duration_samples"] = _expect_int(
        config.get("duration_samples"), "duration_samples", 1
    )
    config["seed"] = _expect_int(config.get("seed"), "seed", 0)
    tier = config.get("noise_tier")
    if tier not in NOISE_TIERS:
        raise BusinessError(
            "E_INVALID_CONFIG",
            f"noise_tier 必须是 {sorted(NOISE_TIERS)} 之一",
            {"noise_tier": tier},
        )
    tiers = config.get("calibration_noise_tiers", [tier])
    if not isinstance(tiers, list) or not tiers or any(t not in NOISE_TIERS for t in tiers):
        raise BusinessError(
            "E_INVALID_CONFIG",
            "calibration_noise_tiers 必须是非空噪声档列表",
            {"calibration_noise_tiers": tiers},
        )
    if tier not in tiers:
        tiers.insert(0, tier)
    config["calibration_noise_tiers"] = list(dict.fromkeys(tiers))

    events = config.get("events")
    if not isinstance(events, list):
        raise BusinessError("E_INVALID_CONFIG", "events 必须为列表")
    previous_start = -1
    normalized_events = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise BusinessError(
                "E_INVALID_CONFIG", f"events[{index}] 必须为对象", {"index": index}
            )
        event_type = event.get("event_type")
        if event_type not in MODULATION_BY_TYPE:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"events[{index}].event_type 不受支持",
                {"index": index, "event_type": event_type},
            )
        start = _expect_int(event.get("start_sample"), f"events[{index}].start_sample", 0)
        end = _expect_int(event.get("end_sample"), f"events[{index}].end_sample", 0)
        if end <= start:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"events[{index}] 的 end_sample 必须大于 start_sample",
                {"index": index, "start_sample": start, "end_sample": end},
            )
        if end > config["duration_samples"]:
            raise BusinessError(
                "E_INVALID_CONFIG",
                f"events[{index}] 超出录音长度",
                {"index": index, "end_sample": end, "duration_samples": config["duration_samples"]},
            )
        if start < previous_start:
            raise BusinessError(
                "E_INVALID_CONFIG", "events 必须按 start_sample 升序排列", {"index": index}
            )
        previous_start = start
        base = _expect_number(
            event.get("base_frequency_hz"), f"events[{index}].base_frequency_hz", 1.0
        )
        rhythm = _expect_number(
            event.get("rhythm_period_s", 0.0), f"events[{index}].rhythm_period_s", 0.0
        )
        snr = _expect_number(event.get("snr_db"), f"events[{index}].snr_db")
        normalized_events.append(
            {
                **event,
                "start_sample": start,
                "end_sample": end,
                "base_frequency_hz": base,
                "rhythm_period_s": rhythm,
                "snr_db": snr,
                "modulation_type": MODULATION_BY_TYPE[event_type],
            }
        )
    config["events"] = normalized_events

    analysis = config.get("analysis")
    if not isinstance(analysis, dict):
        raise BusinessError("E_INVALID_CONFIG", "analysis 必须为对象")
    analysis["frame_length"] = _expect_int(
        analysis.get("frame_length"), "analysis.frame_length", 16
    )
    analysis["hop_length"] = _expect_int(
        analysis.get("hop_length"), "analysis.hop_length", 1
    )
    if analysis["hop_length"] > analysis["frame_length"]:
        raise BusinessError("E_INVALID_CONFIG", "帧移不得大于帧长")
    for key in ("noise_window_seconds", "noise_quantile", "onset_margin_db", "release_margin_db"):
        analysis[key] = _expect_number(analysis.get(key), f"analysis.{key}")
    if not 0.0 < analysis["noise_quantile"] < 1.0:
        raise BusinessError("E_INVALID_CONFIG", "analysis.noise_quantile 必须在 (0, 1)")
    for key in (
        "minimum_activity_db",
        "hangover_seconds",
        "event_gap_seconds",
        "flatness_gate",
        "harmonicity_gate",
        "high_energy_gate_db",
        "envelope_smooth_frames",
        "envelope_peak_prominence_db",
        "envelope_peak_min_distance_seconds",
        "transient_fluctuation_rate_hz",
        "steady_min_duration_seconds",
        "steady_max_envelope_span_db",
    ):
        if key not in analysis:
            raise BusinessError("E_INVALID_CONFIG", f"analysis.{key} 缺失")
    for key in (
        "minimum_activity_db",
        "hangover_seconds",
        "event_gap_seconds",
        "flatness_gate",
        "harmonicity_gate",
        "high_energy_gate_db",
        "envelope_peak_prominence_db",
        "envelope_peak_min_distance_seconds",
        "transient_fluctuation_rate_hz",
        "steady_min_duration_seconds",
        "steady_max_envelope_span_db",
    ):
        analysis[key] = _expect_number(analysis[key], f"analysis.{key}", 0.0)
    analysis["envelope_smooth_frames"] = _expect_int(
        analysis["envelope_smooth_frames"], "analysis.envelope_smooth_frames", 1
    )
    analysis["envelope_peak_min_distance_seconds"] = _expect_number(
        analysis["envelope_peak_min_distance_seconds"],
        "analysis.envelope_peak_min_distance_seconds",
        0.0,
    )

    templates = config.get("templates")
    if not isinstance(templates, list) or not templates:
        raise BusinessError("E_TEMPLATE_MISSING", "参考事件模板集合为空")
    seen = set()
    for index, template in enumerate(templates):
        if not isinstance(template, dict):
            raise BusinessError("E_TEMPLATE_INVALID", f"templates[{index}] 必须为对象")
        template_id = template.get("template_id")
        event_type = template.get("event_type")
        if not template_id or event_type not in MODULATION_BY_TYPE:
            raise BusinessError(
                "E_TEMPLATE_INVALID",
                f"templates[{index}] 缺少 template_id 或 event_type 无效",
            )
        if template_id in seen:
            raise BusinessError(
                "E_TEMPLATE_INVALID", f"template_id 重复: {template_id}"
            )
        seen.add(template_id)
        reference = template.get("reference")
        weights = template.get("weights")
        if not isinstance(reference, dict) or not isinstance(weights, dict):
            raise BusinessError(
                "E_TEMPLATE_INVALID", f"{template_id} 缺少 reference/weights"
            )
        bands = reference.get("band_profile")
        if not isinstance(bands, list) or len(bands) != 4:
            raise BusinessError(
                "E_TEMPLATE_INVALID", f"{template_id}.band_profile 必须为 4 段"
            )
        if sum(float(v) for v in bands) <= 0:
            raise BusinessError(
                "E_TEMPLATE_INVALID", f"{template_id}.band_profile 总和必须大于 0"
            )
    config["templates"] = templates
    return config

