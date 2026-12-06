"""固定整数种子的确定性样本生成器。

生成监测点时序信号、告警规则、触发记录、设备状态标注，并内嵌手工核算的
真值（逐规则触发次数、覆盖率、误报率、冗余分组、失效与过度触发标记），
使分析内核可在同一份输入上被独立复核。
"""

import json
import os
import random
from typing import Any, Dict, List

from .models import ABNORMAL, NORMAL, Rule, Sample, StatusPeriod, Trigger, Window

SEED = 42
SCHEMA_VERSION = "1.0"
SAMPLE_INTERVAL = 300
WINDOW_SECONDS = 3600
WINDOW_COUNT = 2
TOTAL_SECONDS = WINDOW_SECONDS * WINDOW_COUNT
EXPECTED_SAMPLES_PER_WINDOW = WINDOW_SECONDS // SAMPLE_INTERVAL

POINT_IDS = ["P1", "P2", "P3", "P4", "P5"]
POINT_BASE = {"P1": 20.0, "P2": 50.0, "P3": 1.0, "P4": 80.0, "P5": 10.0}

# P5 在每个窗口缺失 3 个采样、另有 1 个无效采样，用于区分两类“从未触发”。
MISSING_TS_P5 = {1500, 1800, 2100, 5100, 5400, 5700}
INVALID_TS_P5 = {1200, 4800}

# 全局设备状态标注（左闭右开），覆盖整个分析时域。
STATUS_PERIODS = [
    StatusPeriod(ABNORMAL, 0, 1200),
    StatusPeriod(NORMAL, 1200, 3600),
    StatusPeriod(ABNORMAL, 3600, 4800),
    StatusPeriod(NORMAL, 4800, 7200),
]

# 四类规则样本：
# R1/R2 高重叠冗余对（R2 覆盖较低）；R3 低覆盖有效规则；
# R4 信号完整但从不触发（逻辑失效）；R5 信号缺失无法判定；
# R6 高频刷屏、过度触发。
RULE_DEFS = [
    ("R1", "P1", None, "顶盖振动越限（冗余对成员）"),
    ("R2", "P2", None, "机架振动越限（冗余对成员，覆盖较低）"),
    ("R3", "P3", None, "导叶开度异常（低覆盖有效规则）"),
    ("R4", "P4", None, "蜗壳压力越限（逻辑失效，从不触发）"),
    ("R5", "P5", None, "轴承温度越限（信号缺失，无法判定）"),
    ("R6", "P4", 4, "尾水管压力脉动越限（过度触发刷屏）"),
]

TRIGGER_DEFS = {
    "R1": [
        (300, 600), (600, 900), (900, 1200), (2400, 2700),
        (3900, 4200), (4200, 4500), (4500, 4800), (6000, 6300),
    ],
    "R2": [
        (300, 540), (600, 840), (900, 1140), (2400, 2580),
        (3900, 4140), (4200, 4440), (4500, 4740), (6000, 6180),
    ],
    "R3": [(300, 900), (3900, 4500)],
    "R4": [],
    "R5": [],
    "R6": [
        (1200, 1320), (1800, 1920), (2400, 2520), (3000, 3120),
        (3600, 3720), (4800, 4920), (5400, 5520), (6000, 6120),
        (6600, 6720), (7000, 7100),
    ],
}


def build_windows() -> List[Window]:
    return [
        Window(f"W{index}", index * WINDOW_SECONDS, (index + 1) * WINDOW_SECONDS)
        for index in range(WINDOW_COUNT)
    ]


def _is_abnormal(ts: int) -> bool:
    return any(period.start_ts <= ts < period.end_ts
               and period.label == ABNORMAL for period in STATUS_PERIODS)


def generate_signals() -> Dict[str, List[Sample]]:
    rng = random.Random(SEED)
    signals: Dict[str, List[Sample]] = {}
    timestamps = list(range(0, TOTAL_SECONDS, SAMPLE_INTERVAL))
    for point_id in POINT_IDS:
        samples: List[Sample] = []
        for ts in timestamps:
            if point_id == "P5" and ts in MISSING_TS_P5:
                continue
            noise = rng.gauss(0.0, 0.15)
            excursion = 3.0 if _is_abnormal(ts) and point_id != "P5" else 0.0
            value = round(POINT_BASE[point_id] + excursion + noise, 3)
            if point_id == "P5" and ts in INVALID_TS_P5:
                value = None
            samples.append(Sample(ts, value))
        signals[point_id] = samples
    return signals


def generate_rules() -> List[Rule]:
    return [Rule(rule_id, point_id, max_triggers, desc)
            for rule_id, point_id, max_triggers, desc in RULE_DEFS]


def generate_triggers() -> List[Trigger]:
    triggers: List[Trigger] = []
    serial = 1
    for rule_id, point_id, _, _ in RULE_DEFS:
        for start_ts, end_ts in TRIGGER_DEFS[rule_id]:
            triggers.append(
                Trigger(f"T{serial:03d}", rule_id, point_id, start_ts, end_ts)
            )
            serial += 1
    # 时间戳无法落入任何固定窗口的悬空触发记录。
    triggers.append(Trigger("T999", "R1", "P1", TOTAL_SECONDS,
                            TOTAL_SECONDS + 300))
    return triggers


def build_truth() -> Dict[str, Any]:
    """手工核算并硬编码的真值，不经过分析内核计算，避免自证循环。"""
    trigger_counts = {
        "R1": {"W0": 4, "W1": 4, "total": 8},
        "R2": {"W0": 4, "W1": 4, "total": 8},
        "R3": {"W0": 1, "W1": 1, "total": 2},
        "R4": {"W0": 0, "W1": 0, "total": 0},
        "R5": {"W0": 0, "W1": 0, "total": 0},
        "R6": {"W0": 4, "W1": 6, "total": 10},
    }
    coverage = {
        "R1": {"abnormal_trigger_count": 6, "normal_trigger_count": 2,
               "coverage": 0.75, "false_alarm_rate": 0.25},
        "R2": {"abnormal_trigger_count": 6, "normal_trigger_count": 2,
               "coverage": 0.6, "false_alarm_rate": 0.2},
        "R3": {"abnormal_trigger_count": 2, "normal_trigger_count": 0,
               "coverage": 0.5, "false_alarm_rate": 0.0},
        "R4": {"abnormal_trigger_count": 0, "normal_trigger_count": 0,
               "coverage": 0.0, "false_alarm_rate": 0.0},
        "R5": {"abnormal_trigger_count": 0, "normal_trigger_count": 0,
               "coverage": 0.0, "false_alarm_rate": 0.0},
        "R6": {"abnormal_trigger_count": 1, "normal_trigger_count": 9,
               "coverage": 0.05, "false_alarm_rate": round(1060 / 1180, 6)},
    }
    signal_stats = {
        point_id: {
            "W0": {"expected_samples": 12, "actual_samples": 12, "valid_samples": 12},
            "W1": {"expected_samples": 12, "actual_samples": 12, "valid_samples": 12},
        }
        for point_id in ("P1", "P2", "P3", "P4")
    }
    signal_stats["P5"] = {
        "W0": {"expected_samples": 12, "actual_samples": 9, "valid_samples": 8},
        "W1": {"expected_samples": 12, "actual_samples": 9, "valid_samples": 8},
    }
    return {
        "seed": SEED,
        "trigger_counts": trigger_counts,
        "coverage": coverage,
        "redundant_pairs": [{"rules": ["R1", "R2"], "overlap": 0.75}],
        "redundant_groups": [
            {"member_ids": ["R1", "R2"], "low_coverage_members": ["R2"]}
        ],
        "dead_rules": {
            "R4": {"classification": "dead_logic"},
            "R5": {"classification": "undeterminable"},
        },
        "over_triggered": {
            "R6": {
                "max_triggers": 4,
                "counts": {"W0": 4, "W1": 6, "total": 10},
                "min_gap_seconds": 400,
            }
        },
        "signal_stats": signal_stats,
    }


def generate_dataset() -> Dict[str, Any]:
    signals = generate_signals()
    rules = generate_rules()
    triggers = generate_triggers()
    return {
        "schema_version": SCHEMA_VERSION,
        "seed": SEED,
        "sample_interval_seconds": SAMPLE_INTERVAL,
        "window_seconds": WINDOW_SECONDS,
        "declared_thresholds": {
            "overlap_threshold": 0.6,
            "max_trigger_frequency": 8,
            "completeness_threshold": 0.8,
            "valid_ratio_threshold": 0.8,
        },
        "points": [
            {"point_id": point_id, "base_value": POINT_BASE[point_id]}
            for point_id in POINT_IDS
        ],
        "signals": {
            point_id: [{"ts": sample.ts, "value": sample.value}
                       for sample in samples]
            for point_id, samples in signals.items()
        },
        "status_periods": [
            {"label": period.label, "start_ts": period.start_ts,
             "end_ts": period.end_ts}
            for period in STATUS_PERIODS
        ],
        "rules": [
            {"rule_id": rule.rule_id, "point_id": rule.point_id,
             "max_triggers": rule.max_triggers, "description": rule.description}
            for rule in rules
        ],
        "triggers": [
            {"trigger_id": trigger.trigger_id, "rule_id": trigger.rule_id,
             "point_id": trigger.point_id, "start_ts": trigger.start_ts,
             "end_ts": trigger.end_ts}
            for trigger in triggers
        ],
        "truth": build_truth(),
    }


def write_dataset(output_dir: str) -> str:
    """同时写出合并数据集与拆分文件，返回输出目录。"""
    os.makedirs(output_dir, exist_ok=True)
    dataset = generate_dataset()
    split_files = (
        ("signals.json", ["schema_version", "seed", "sample_interval_seconds",
                          "window_seconds", "points", "signals"]),
        ("status_periods.json", ["status_periods"]),
        ("rules.json", ["rules"]),
        ("triggers.json", ["triggers"]),
        ("truth.json", ["truth"]),
    )
    for filename, keys in split_files:
        payload = {key: dataset[key] for key in keys}
        with open(os.path.join(output_dir, filename), "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    with open(os.path.join(output_dir, "dataset.json"), "w", encoding="utf-8") as handle:
        json.dump(dataset, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return output_dir

