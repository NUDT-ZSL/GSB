"""Deterministic local sample generator for the battery test lab demo."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any

from .features import FEATURE_NAMES


DEFAULT_SEED = 20261207

CHEMISTRY_SHAPES = {
    "NMC": {
        "nominal_platform_v": 3.68,
        "vmax_v": 4.20,
        "vmin_v": 3.00,
        "capacity_offset": 0.0,
    },
    "LFP": {
        "nominal_platform_v": 3.25,
        "vmax_v": 3.48,
        "vmin_v": 2.80,
        "capacity_offset": -1.0,
    },
    "LCO": {
        "nominal_platform_v": 3.72,
        "vmax_v": 4.18,
        "vmin_v": 3.05,
        "capacity_offset": -0.5,
    },
    "SIB": {
        "nominal_platform_v": 3.10,
        "vmax_v": 3.90,
        "vmin_v": 2.20,
        "capacity_offset": -2.0,
    },
}

PATTERN_FEATURES = {
    "baseline": {
        "platform_voltage_offset_mv": -8.0,
        "resistance_rise_rate_mohm_per_100_cycles": 0.55,
        "abnormal_spike_frequency_per_100_cycles": 2.5,
        "temperature_rise_rate_c_per_cycle": 4.5,
    },
    "capacity": {
        "platform_voltage_offset_mv": -54.0,
        "resistance_rise_rate_mohm_per_100_cycles": 1.15,
        "abnormal_spike_frequency_per_100_cycles": 4.5,
        "temperature_rise_rate_c_per_cycle": 7.0,
    },
    "plateau": {
        "platform_voltage_offset_mv": -78.0,
        "resistance_rise_rate_mohm_per_100_cycles": 1.35,
        "abnormal_spike_frequency_per_100_cycles": 5.5,
        "temperature_rise_rate_c_per_cycle": 7.5,
    },
    "resistance": {
        "platform_voltage_offset_mv": -19.0,
        "resistance_rise_rate_mohm_per_100_cycles": 3.75,
        "abnormal_spike_frequency_per_100_cycles": 8.5,
        "temperature_rise_rate_c_per_cycle": 11.0,
    },
    "thermal": {
        "platform_voltage_offset_mv": -24.0,
        "resistance_rise_rate_mohm_per_100_cycles": 2.65,
        "abnormal_spike_frequency_per_100_cycles": 12.0,
        "temperature_rise_rate_c_per_cycle": 18.0,
    },
    "spike": {
        "platform_voltage_offset_mv": -22.0,
        "resistance_rise_rate_mohm_per_100_cycles": 1.95,
        "abnormal_spike_frequency_per_100_cycles": 26.0,
        "temperature_rise_rate_c_per_cycle": 9.0,
    },
}

PATTERN_CYCLES = {
    "baseline": 110,
    "capacity": 720,
    "plateau": 620,
    "resistance": 340,
    "thermal": 220,
    "spike": 270,
}

PATTERN_RETENTION = {
    "baseline": 93.5,
    "capacity": 78.0,
    "plateau": 82.0,
    "resistance": 85.0,
    "thermal": 84.0,
    "spike": 87.5,
}

TEST_ITEMS = [
    {
        "test_item_id": "T-001",
        "test_item_name": "500次循环寿命试验",
        "station_type": "cycle",
        "estimated_hours": 720,
        "resource_cost": 0.62,
        "supported_failure_modes": ["FM-CAPACITY-FADE", "FM-PLATEAU-SHIFT"],
        "anomaly_features": [
            "platform_voltage_offset_mv",
            "resistance_rise_rate_mohm_per_100_cycles",
        ],
    },
    {
        "test_item_id": "T-002",
        "test_item_name": "1000次循环寿命试验",
        "station_type": "cycle",
        "estimated_hours": 1320,
        "resource_cost": 0.88,
        "supported_failure_modes": ["FM-PLATEAU-SHIFT", "FM-CAPACITY-FADE"],
        "anomaly_features": [
            "platform_voltage_offset_mv",
            "resistance_rise_rate_mohm_per_100_cycles",
        ],
    },
    {
        "test_item_id": "T-003",
        "test_item_name": "168h高温老化",
        "station_type": "high_temp",
        "estimated_hours": 168,
        "resource_cost": 0.96,
        "supported_failure_modes": ["FM-THERMAL-RUNAWAY", "FM-RESISTANCE-GROWTH"],
        "anomaly_features": [
            "temperature_rise_rate_c_per_cycle",
            "resistance_rise_rate_mohm_per_100_cycles",
        ],
    },
    {
        "test_item_id": "T-004",
        "test_item_name": "异常充放电复核",
        "station_type": "cycle",
        "estimated_hours": 216,
        "resource_cost": 0.48,
        "supported_failure_modes": ["FM-VOLTAGE-SPIKE", "FM-CHARGE-ANOMALY"],
        "anomaly_features": [
            "abnormal_spike_frequency_per_100_cycles",
            "platform_voltage_offset_mv",
        ],
    },
    {
        "test_item_id": "T-005",
        "test_item_name": "阻抗谱复核",
        "station_type": "cycle",
        "estimated_hours": 36,
        "resource_cost": 0.28,
        "supported_failure_modes": ["FM-RESISTANCE-GROWTH"],
        "anomaly_features": [
            "resistance_rise_rate_mohm_per_100_cycles",
        ],
    },
    {
        "test_item_id": "T-006",
        "test_item_name": "热箱热失控试验",
        "station_type": "high_temp",
        "estimated_hours": 96,
        "resource_cost": 1.0,
        "supported_failure_modes": ["FM-THERMAL-RUNAWAY"],
        "anomaly_features": [
            "temperature_rise_rate_c_per_cycle",
            "abnormal_spike_frequency_per_100_cycles",
        ],
    },
]

FAILURE_MODES = [
    {
        "failure_mode_id": "FM-CAPACITY-FADE",
        "failure_mode_label": "容量加速衰减",
        "associated_features": ["platform_voltage_offset_mv", "resistance_rise_rate_mohm_per_100_cycles"],
        "description": "容量保持率持续低于同类批次基线。",
    },
    {
        "failure_mode_id": "FM-RESISTANCE-GROWTH",
        "failure_mode_label": "内阻异常增长",
        "associated_features": ["resistance_rise_rate_mohm_per_100_cycles", "temperature_rise_rate_c_per_cycle"],
        "description": "内阻上升速率与温升同时偏高。",
    },
    {
        "failure_mode_id": "FM-PLATEAU-SHIFT",
        "failure_mode_label": "平台电压下移",
        "associated_features": ["platform_voltage_offset_mv", "resistance_rise_rate_mohm_per_100_cycles"],
        "description": "放电平台电压相对化学体系参考值明显下移。",
    },
    {
        "failure_mode_id": "FM-THERMAL-RUNAWAY",
        "failure_mode_label": "热失控前兆",
        "associated_features": ["temperature_rise_rate_c_per_cycle", "abnormal_spike_frequency_per_100_cycles"],
        "description": "循环内温升过快并伴随电压异常。",
    },
    {
        "failure_mode_id": "FM-VOLTAGE-SPIKE",
        "failure_mode_label": "异常电压尖峰",
        "associated_features": ["abnormal_spike_frequency_per_100_cycles", "platform_voltage_offset_mv"],
        "description": "充放电曲线中出现孤立、可重复的电压尖峰。",
    },
    {
        "failure_mode_id": "FM-CHARGE-ANOMALY",
        "failure_mode_label": "异常充放电",
        "associated_features": ["abnormal_spike_frequency_per_100_cycles", "temperature_rise_rate_c_per_cycle"],
        "description": "高倍率或脉冲工况下充放电波形异常。",
    },
]

TEST_RULE_CONFIG = {
    "T-001": {"allowed": ["NMC", "LFP", "LCO"], "range": [0, 800]},
    "T-002": {"allowed": ["NMC", "LFP", "LCO"], "range": [400, 2000]},
    "T-003": {"allowed": ["NMC", "LCO"], "range": [0, 600]},
    "T-004": {"allowed": ["NMC", "LFP", "LCO"], "range": [0, 1200]},
    "T-005": {"allowed": ["NMC", "LFP", "LCO"], "range": [0, 2000]},
    "T-006": {"allowed": ["NMC", "LFP", "LCO"], "range": [200, 2000]},
}

ITEM_CASE_PATTERNS = {
    "T-001": ["capacity", "plateau"],
    "T-002": ["plateau", "capacity"],
    "T-003": ["resistance", "thermal"],
    "T-004": ["spike", "thermal"],
    "T-005": ["resistance", "resistance"],
    "T-006": ["thermal", "thermal"],
}

ITEM_FAILURE_MODE = {
    "T-001": ["FM-CAPACITY-FADE", "FM-PLATEAU-SHIFT"],
    "T-002": ["FM-PLATEAU-SHIFT", "FM-CAPACITY-FADE"],
    "T-003": ["FM-RESISTANCE-GROWTH", "FM-THERMAL-RUNAWAY"],
    "T-004": ["FM-VOLTAGE-SPIKE", "FM-CHARGE-ANOMALY"],
    "T-005": ["FM-RESISTANCE-GROWTH", "FM-RESISTANCE-GROWTH"],
    "T-006": ["FM-THERMAL-RUNAWAY", "FM-THERMAL-RUNAWAY"],
}

ANOMALY_DESCRIPTIONS = {
    "baseline": [],
    "capacity": ["容量保持率偏低", "平台电压缓慢下移"],
    "plateau": ["平台电压下移", "循环中后段内阻上升"],
    "resistance": ["内阻上升速率偏高", "温升速率偏高"],
    "thermal": ["温升速率偏高", "异常电压尖峰"],
    "spike": ["异常尖峰频次偏高", "充放电曲线局部畸变"],
}


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")


def _jittered_features(pattern: str, rng: random.Random, factor: float = 0.08) -> dict[str, float]:
    base = PATTERN_FEATURES[pattern]
    result: dict[str, float] = {}
    for name in FEATURE_NAMES:
        value = float(base[name])
        if name == "platform_voltage_offset_mv":
            jittered = value + rng.uniform(-4.0, 4.0)
            result[name] = _round(jittered, 6)
        else:
            jittered = value * (1.0 + rng.uniform(-factor, factor))
            result[name] = _round(max(0.0, jittered), 6)
    return result


def _sample_cycle_numbers(cycle_count: int, limit: int = 12) -> list[int]:
    if cycle_count <= limit:
        return list(range(1, cycle_count + 1))
    positions = [1.0 + index * (cycle_count - 1) / float(limit - 1) for index in range(limit)]
    values = sorted({int(round(position)) for position in positions})
    if values[-1] != cycle_count:
        values[-1] = cycle_count
    return values


def _curve_for_cycle(
    chemistry: str,
    cycle: int,
    cycle_count: int,
    offset_mv: float,
    temperature_rise: float | None,
    spike_count: int,
    rng: random.Random,
    scale_time: float = 1.0,
) -> dict[str, Any]:
    shape = CHEMISTRY_SHAPES[chemistry]
    point_count = 41
    soc = [index / float(point_count - 1) for index in range(point_count)]
    platform = shape["nominal_platform_v"] + offset_mv / 1000.0
    vmax = shape["vmax_v"] + offset_mv / 1000.0
    vmin = shape["vmin_v"] + offset_mv / 1000.0

    voltage: list[float] = []
    for state in soc:
        if state < 0.16:
            value = vmax - (vmax - platform) * (state / 0.16)
        elif state <= 0.84:
            value = platform - 0.006 * (state - 0.50)
        else:
            value = platform - (platform - vmin) * ((state - 0.84) / 0.16)
        voltage.append(value)

    spike_total = max(0, int(spike_count))
    spike_indices: set[int] = set()
    if spike_total:
        candidates = list(range(8, 33))
        if spike_total <= len(candidates):
            chosen = rng.sample(candidates, spike_total)
        else:
            chosen = [rng.choice(candidates) for _ in range(spike_total)]
        spike_indices = set(chosen)
        for index in spike_indices:
            voltage[index] += rng.uniform(0.08, 0.22)

    duration = 3600.0 + 900.0 + rng.uniform(-120.0, 120.0)
    duration *= scale_time
    elapsed = [round(index * duration / float(point_count - 1), 3) for index in range(point_count)]

    result: dict[str, Any] = {
        "cycle": cycle,
        "soc_fraction": [_round(value, 6) for value in soc],
        "voltage_v": [_round(value, 6) for value in voltage],
        "elapsed_s": elapsed,
    }
    if temperature_rise is not None:
        start_temperature = 25.0 + rng.uniform(-0.6, 0.6)
        temperatures = [
            start_temperature
            + temperature_rise * (index / float(point_count - 1))
            + 0.15 * math.sin(index / 3.0)
            for index in range(point_count)
        ]
        result["temperature_c"] = [_round(value, 6) for value in temperatures]

    return result


def _make_curve_summary(
    chemistry: str,
    cycle_count: int,
    features: dict[str, float],
    rng: random.Random,
    *,
    temperature_missing: bool = False,
    incomplete: bool = False,
    scale_time: float = 1.0,
) -> dict[str, Any]:
    if incomplete:
        return {
            "curve_complete": False,
            "cycle_numbers": [],
            "discharge_curves": [],
            "resistance_mohm_by_cycle": [],
            "incomplete_reason": "discharge_curves_unavailable",
        }

    cycle_numbers = _sample_cycle_numbers(cycle_count)
    offset = features["platform_voltage_offset_mv"]
    temperature_rise = None if temperature_missing else features["temperature_rise_rate_c_per_cycle"]

    curves: list[dict[str, Any]] = []
    spike_total = max(0, int(round(features["abnormal_spike_frequency_per_100_cycles"] * len(cycle_numbers) / 100.0)))
    spike_budget = spike_total
    for index, cycle in enumerate(cycle_numbers):
        remaining_cycles = len(cycle_numbers) - index
        this_cycle_spikes = 0
        if spike_budget and remaining_cycles > 0:
            this_cycle_spikes = min(spike_budget, int(round(spike_budget / remaining_cycles)))
            spike_budget -= this_cycle_spikes
        elif spike_budget:
            this_cycle_spikes = 1
            spike_budget -= 1

        curve_offset = offset + rng.uniform(-1.5, 1.5)
        curves.append(
            _curve_for_cycle(
                chemistry,
                cycle,
                cycle_count,
                curve_offset,
                temperature_rise,
                this_cycle_spikes,
                rng,
                scale_time=scale_time,
            )
        )

    resistance: list[float] = []
    base_resistance = 13.5 + (0.01 * cycle_count)
    for cycle in cycle_numbers:
        value = (
            base_resistance
            + features["resistance_rise_rate_mohm_per_100_cycles"] * cycle / 100.0
            + rng.uniform(-0.08, 0.08)
        )
        resistance.append(_round(max(1.0, value), 6))

    return {
        "curve_complete": True,
        "cycle_numbers": cycle_numbers,
        "discharge_curves": curves,
        "resistance_mohm_by_cycle": resistance,
    }


def _batch_id(number: int) -> str:
    return f"B-2026-{number:03d}"


def _make_batches(rng: random.Random) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    chemistrys = ["NMC", "LFP", "LCO"]
    patterns = ["baseline", "capacity", "plateau", "resistance", "thermal", "spike"]
    batches: list[dict[str, Any]] = []
    labels: list[dict[str, Any]] = []
    number = 1

    for chemistry_index, chemistry in enumerate(chemistrys):
        for pattern_index, pattern in enumerate(patterns):
            batch_id = _batch_id(number)
            cycle_count = PATTERN_CYCLES[pattern] + chemistry_index * 20 - pattern_index * 5
            capacity_retention = (
                PATTERN_RETENTION[pattern] + CHEMISTRY_SHAPES[chemistry]["capacity_offset"] + rng.uniform(-0.8, 0.8)
            )
            features = _jittered_features(pattern, rng, factor=0.025)
            ambient = 35.0 if pattern == "thermal" else 25.0 - chemistry_index
            c_rate = 1.0 if pattern in ("spike", "thermal") else 0.5
            summary = _make_curve_summary(chemistry, cycle_count, features, rng)

            batches.append(
                {
                    "batch_id": batch_id,
                    "chemistry": chemistry,
                    "cycle_count": cycle_count,
                    "capacity_retention_pct": _round(capacity_retention, 4),
                    "internal_resistance_mohm": _round(13.2 + chemistry_index * 1.8 + rng.uniform(-0.4, 0.4), 4),
                    "c_rate": c_rate,
                    "ambient_temp_c": _round(ambient, 2),
                    "duty_regime": "高倍率脉冲" if pattern == "spike" else "标准充放电",
                    "curve_summary": summary,
                }
            )

            if pattern != "baseline":
                failure_mode = {
                    "capacity": "FM-CAPACITY-FADE",
                    "plateau": "FM-PLATEAU-SHIFT",
                    "resistance": "FM-RESISTANCE-GROWTH",
                    "thermal": "FM-THERMAL-RUNAWAY",
                    "spike": "FM-VOLTAGE-SPIKE",
                }[pattern]
                expected = {
                    "capacity": ["T-001"],
                    "plateau": ["T-002"],
                    "resistance": ["T-005", "T-003"],
                    "thermal": ["T-006"] if chemistry == "LFP" else ["T-003", "T-006"],
                    "spike": ["T-004"],
                }[pattern]
                labels.append(
                    {
                        "batch_id": batch_id,
                        "known_failure_mode": failure_mode,
                        "expected_test_items": expected,
                        "source": "人工批次标注",
                    }
                )
            number += 1

    extra_cases = [
        {
            "batch_id": "B-2026-019",
            "chemistry": "SIB",
            "pattern": "plateau",
            "cycle_count": 540,
            "capacity_retention_pct": 81.5,
            "temperature_missing": False,
            "incomplete": False,
        },
        {
            "batch_id": "B-2026-020",
            "chemistry": "NMC",
            "pattern": "plateau",
            "cycle_count": 650,
            "capacity_retention_pct": 79.8,
            "temperature_missing": True,
            "incomplete": False,
        },
        {
            "batch_id": "B-2026-021",
            "chemistry": "LFP",
            "pattern": "capacity",
            "cycle_count": 610,
            "capacity_retention_pct": 76.5,
            "temperature_missing": False,
            "incomplete": True,
        },
        {
            "batch_id": "B-2026-022",
            "chemistry": "NMC",
            "pattern": "plateau",
            "cycle_count": 2,
            "capacity_retention_pct": 80.2,
            "temperature_missing": False,
            "incomplete": False,
        },
    ]

    for extra in extra_cases:
        features = _jittered_features(extra["pattern"], rng, factor=0.03)
        summary = _make_curve_summary(
            extra["chemistry"],
            extra["cycle_count"],
            features,
            rng,
            temperature_missing=extra["temperature_missing"],
            incomplete=extra["incomplete"],
        )
        batches.append(
            {
                "batch_id": extra["batch_id"],
                "chemistry": extra["chemistry"],
                "cycle_count": extra["cycle_count"],
                "capacity_retention_pct": _round(extra["capacity_retention_pct"], 4),
                "internal_resistance_mohm": _round(14.8 + rng.uniform(-0.3, 0.3), 4),
                "c_rate": 0.5,
                "ambient_temp_c": 25.0,
                "duty_regime": "标准充放电",
                "curve_summary": summary,
            }
        )
        if extra["chemistry"] != "SIB" and not extra["incomplete"]:
            labels.append(
                {
                    "batch_id": extra["batch_id"],
                    "known_failure_mode": "FM-PLATEAU-SHIFT"
                    if extra["pattern"] == "plateau"
                    else "FM-CAPACITY-FADE",
                    "expected_test_items": ["T-001"],
                    "source": "人工批次标注",
                }
            )

    return batches, labels


def _history_cycle_range(test_item_id: str, variant: int, pattern: str) -> list[int]:
    ranges = {
        "T-001": [[1, 520], [80, 780]],
        "T-002": [[500, 1200], [420, 1800]],
        "T-003": [[1, 580], [40, 560]],
        "T-004": [[1, 1160], [60, 980]],
        "T-005": [[1, 1800], [90, 2000]],
        "T-006": [[250, 1700], [300, 1500]],
    }
    selected = ranges[test_item_id][variant]
    if pattern == "thermal" and test_item_id == "T-006":
        selected = [200, 1600 - variant * 80]
    return selected


def _make_history(rng: random.Random) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    chemistries = ["NMC", "LFP", "LCO"]
    for chemistry in chemistries:
        for item in TEST_ITEMS:
            test_item_id = item["test_item_id"]
            patterns = ITEM_CASE_PATTERNS[test_item_id]
            for variant, pattern in enumerate(patterns):
                case_number = len(records) + 1
                features = _jittered_features(pattern, rng, factor=0.12)
                failure_mode = ITEM_FAILURE_MODE[test_item_id][variant]
                c_rate = 1.0 if pattern in ("spike", "thermal") else 0.5
                ambient = 35.0 if pattern == "thermal" else 25.0
                records.append(
                    {
                        "case_id": f"CASE-{case_number:03d}-{chemistry}",
                        "chemistry": chemistry,
                        "test_item_id": test_item_id,
                        "failure_mode_id": failure_mode,
                        "cycle_range": _history_cycle_range(test_item_id, variant, pattern),
                        "conditions": {
                            "c_rate": c_rate,
                            "ambient_temp_c": ambient,
                            "duty_regime": "高倍率脉冲" if pattern == "spike" else "标准充放电",
                        },
                        "features": features,
                        "observed_anomalies": ANOMALY_DESCRIPTIONS[pattern],
                        "summary": f"{chemistry} 体系往期 {item['test_item_name']} 案例，模式 {pattern}。",
                    }
                )

    # A deliberately off-label historical LFP high-temperature case lets the
    # rule audit demonstrate chemistry-based candidate exclusion.
    conflict_features = _jittered_features("resistance", rng, factor=0.05)
    records.append(
        {
            "case_id": "CASE-019-LFP-OFFLABEL",
            "chemistry": "LFP",
            "test_item_id": "T-003",
            "failure_mode_id": "FM-RESISTANCE-GROWTH",
            "cycle_range": [30, 420],
            "conditions": {"c_rate": 0.5, "ambient_temp_c": 25.0, "duty_regime": "标准充放电"},
            "features": conflict_features,
            "observed_anomalies": ["内阻上升速率偏高", "LFP 批次曾误排高温老化"],
            "summary": "历史台账中的机型/工位误排案例，用于核查化学体系排除规则。",
        }
    )
    return records


def _make_rules() -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for item in TEST_ITEMS:
        test_item_id = item["test_item_id"]
        config = TEST_RULE_CONFIG[test_item_id]
        common = {
            "test_item_id": test_item_id,
            "failure_mode_ids": list(item["supported_failure_modes"]),
            "feature_names": list(item["anomaly_features"]),
        }
        rules.append(
            {
                **common,
                "rule_id": f"RULE-CHEM-{test_item_id}",
                "rule_type": "chemistry",
                "allowed_chemistries": list(config["allowed"]),
                "applicable_cycle_range": [0, 99999],
                "description": f"{item['test_item_name']} 仅适用于：{', '.join(config['allowed'])}。",
            }
        )
        rules.append(
            {
                **common,
                "rule_id": f"RULE-CYCLE-{test_item_id}",
                "rule_type": "cycle_range",
                "allowed_chemistries": ["*"],
                "applicable_cycle_range": list(config["range"]),
                "description": (
                    f"{item['test_item_name']} 适用循环区间 "
                    f"{config['range'][0]}-{config['range'][1]}。"
                ),
            }
        )
    return rules


def generate_samples(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    batches, labels = _make_batches(rng)
    history = _make_history(rng)
    rules = _make_rules()

    paths = {
        "batches": output / "batches.json",
        "history": output / "history.json",
        "test_items": output / "test_items.json",
        "failure_modes": output / "failure_modes.json",
        "association_rules": output / "association_rules.json",
        "known_failure_labels": output / "known_failure_labels.json",
    }
    _write_json(paths["batches"], {"batches": batches})
    _write_json(paths["history"], {"history": history})
    _write_json(paths["test_items"], {"test_items": TEST_ITEMS})
    _write_json(paths["failure_modes"], {"failure_modes": FAILURE_MODES})
    _write_json(paths["association_rules"], {"association_rules": rules})
    _write_json(
        paths["known_failure_labels"],
        {
            "description": "人工批次已知失效模式与建议核对试验项，仅用于验收，不参与推荐排序。",
            "labels": labels,
        },
    )
    return paths


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Generate deterministic battery lab samples.")
    parser.add_argument("--output-dir", default="data/samples")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    generated = generate_samples(args.output_dir, seed=args.seed)
    for name, path in generated.items():
        print(f"{name}: {path}")
