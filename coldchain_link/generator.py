from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .common import write_json, write_jsonl

DEFAULT_SEED = 20261208
TIME_ORIGIN = "2026-12-08T08:00:00+08:00"


CABINS: list[dict[str, Any]] = [
    {
        "cabin_id": "C01",
        "cabin_name": "一号冷冻牛肉舱",
        "cargo_category": "frozen_beef",
        "temperature_setpoint_c": "-18.0",
        "capacity_teu": 12,
    },
    {
        "cabin_id": "C02",
        "cabin_name": "二号冷冻海鲜舱",
        "cargo_category": "frozen_seafood",
        "temperature_setpoint_c": "-22.0",
        "capacity_teu": 10,
    },
    {
        "cabin_id": "C03",
        "cabin_name": "三号冷藏水果舱",
        "cargo_category": "chilled_fruit",
        "temperature_setpoint_c": "2.0",
        "capacity_teu": 14,
    },
    {
        "cabin_id": "C04",
        "cabin_name": "四号乳品冷藏舱",
        "cargo_category": "dairy",
        "temperature_setpoint_c": "4.0",
        "capacity_teu": 9,
    },
    {
        "cabin_id": "C05",
        "cabin_name": "五号即食冷链舱",
        "cargo_category": "ready_to_eat",
        "temperature_setpoint_c": "0.0",
        "capacity_teu": 8,
    },
]


LINK_CONFIG: dict[str, Any] = {
    "schema": "coldchain-link-config/v1",
    "time_origin": TIME_ORIGIN,
    "simulation_end_at": "50.000",
    "contract_description": "令牌桶补充速率为持续上限；10 秒滑动核验窗口按入桶时刻归属。",
    "configs": [
        {
            "config_version": "LINK-CONTRACT-A-20261208",
            "effective_at": "0.000",
            "token_refill_rate": "2.000",
            "burst_capacity": "6.000",
            "token_cost_per_event": "1.000",
            "window_seconds": "10.000",
            "window_step_seconds": "10.000",
            "queue_capacity": 12,
            "one_way_delay_seconds": "1.500",
            "freshness_seconds": "16.000",
            "contract_average_rate": "2.000",
            "token_shortage_shed_min_queue": 3,
        },
        {
            "config_version": "LINK-CONTRACT-B-20261208",
            "effective_at": "20.000",
            "token_refill_rate": "1.000",
            "burst_capacity": "4.000",
            "token_cost_per_event": "1.000",
            "window_seconds": "10.000",
            "window_step_seconds": "10.000",
            "queue_capacity": 12,
            "one_way_delay_seconds": "1.500",
            "freshness_seconds": "14.000",
            "contract_average_rate": "1.000",
            "token_shortage_shed_min_queue": 99,
        },
    ],
}


# Each row is (sequence_no, cabin_id, priority, collected_at).
# Groups are ordered by ship-send logical time; collected times are deliberately
# non-decreasing in file order except for the explicit invalid reversal record.
SCENARIO_GROUPS: list[dict[str, Any]] = [
    {
        "sent_at": "0.500",
        "rows": [(1, "C01", "HIGH", "0.200")],
    },
    {
        "sent_at": "1.000",
        "rows": [(2, "C02", "MEDIUM", "0.250")],
    },
    {
        "sent_at": "1.500",
        "rows": [(3, "C03", "LOW", "0.400")],
    },
    {
        "sent_at": "2.000",
        "rows": [
            (101, "C01", "HIGH", "0.500"),
            (102, "C02", "HIGH", "0.590"),
            (103, "C04", "HIGH", "0.680"),
            (104, "C05", "HIGH", "0.770"),
            (105, "C01", "MEDIUM", "0.860"),
            (106, "C02", "MEDIUM", "0.950"),
            (107, "C03", "MEDIUM", "1.040"),
            (108, "C04", "MEDIUM", "1.130"),
            (109, "C05", "MEDIUM", "1.220"),
            (110, "C01", "MEDIUM", "1.310"),
            (111, "C02", "LOW", "1.400"),
            (112, "C03", "LOW", "1.490"),
            (113, "C04", "LOW", "1.580"),
            (114, "C05", "LOW", "1.670"),
            (115, "C01", "LOW", "1.760"),
            (116, "C02", "LOW", "1.850"),
            (117, "C03", "LOW", "1.940"),
            (118, "C04", "LOW", "2.030"),
            (119, "C05", "LOW", "2.120"),
            (120, "C01", "LOW", "2.210"),
        ],
    },
    {
        "sent_at": "5.000",
        "rows": [
            (201, "C01", "HIGH", "2.500"),
            (202, "C02", "HIGH", "2.800"),
            (203, "C03", "MEDIUM", "3.100"),
            (204, "C04", "MEDIUM", "3.400"),
            (205, "C05", "MEDIUM", "3.700"),
            (206, "C01", "LOW", "4.000"),
            (207, "C02", "LOW", "4.300"),
            (208, "C03", "LOW", "4.600"),
        ],
    },
    {
        "sent_at": "10.000",
        "rows": [(301, "C04", "HIGH", "9.000"), (302, "C05", "MEDIUM", "9.200")],
    },
    {
        "sent_at": "11.000",
        "rows": [(303, "C01", "MEDIUM", "9.400"), (304, "C02", "MEDIUM", "9.600")],
    },
    {
        "sent_at": "12.000",
        "rows": [
            (401, "C01", "HIGH", "9.800"),
            (402, "C02", "HIGH", "9.920"),
            (403, "C03", "MEDIUM", "10.040"),
            (404, "C04", "MEDIUM", "10.160"),
            (405, "C05", "MEDIUM", "10.280"),
            (406, "C01", "MEDIUM", "10.400"),
            (407, "C02", "LOW", "10.520"),
            (408, "C03", "LOW", "10.640"),
            (409, "C04", "LOW", "10.760"),
            (410, "C05", "LOW", "10.880"),
            (411, "C01", "LOW", "11.000"),
            (412, "C02", "LOW", "11.120"),
            (413, "C03", "LOW", "11.240"),
            (414, "C04", "LOW", "11.360"),
            (415, "C05", "LOW", "11.480"),
            (416, "C01", "LOW", "11.600"),
        ],
    },
    {
        "sent_at": "14.000",
        "rows": [
            (501, "C01", "HIGH", "11.800"),
            (502, "C02", "HIGH", "11.950"),
            (503, "C04", "HIGH", "12.100"),
        ],
    },
    {
        "sent_at": "16.000",
        "rows": [
            (601, "C03", "HIGH", "12.300"),
            (602, "C05", "HIGH", "12.450"),
            (603, "C01", "MEDIUM", "12.600"),
            (604, "C02", "MEDIUM", "12.750"),
        ],
    },
    {
        "sent_at": "18.000",
        "rows": [
            (701, "C04", "HIGH", "12.900"),
            (702, "C05", "MEDIUM", "13.050"),
        ],
    },
    {
        "sent_at": "22.000",
        "rows": [
            (801, "C01", "HIGH", "13.100"),
            (802, "C02", "HIGH", "13.200"),
            (803, "C03", "MEDIUM", "13.300"),
            (804, "C04", "MEDIUM", "13.400"),
            (805, "C05", "MEDIUM", "13.500"),
            (806, "C01", "MEDIUM", "13.600"),
            (807, "C02", "MEDIUM", "13.700"),
            (808, "C03", "MEDIUM", "13.800"),
            (809, "C04", "LOW", "13.900"),
            (810, "C05", "LOW", "14.000"),
            (811, "C01", "LOW", "14.100"),
            (812, "C02", "LOW", "14.200"),
            (813, "C03", "LOW", "14.300"),
            (814, "C04", "LOW", "14.400"),
        ],
    },
    {
        "sent_at": "28.000",
        "rows": [
            (1001, "C01", "HIGH", "27.100"),
            (1002, "C02", "HIGH", "27.300"),
            (1003, "C03", "MEDIUM", "27.500"),
            (1004, "C04", "MEDIUM", "27.700"),
            (1005, "C05", "LOW", "27.900"),
            (1006, "C01", "LOW", "28.000"),
        ],
    },
    {
        "sent_at": "34.000",
        "rows": [
            (1101, "C01", "HIGH", "34.200"),
            (1102, "C02", "HIGH", "34.500"),
            (1103, "C03", "MEDIUM", "34.700"),
            (1104, "C04", "MEDIUM", "34.900"),
            (1105, "C05", "LOW", "35.100"),
            (1106, "C01", "LOW", "35.300"),
        ],
    },
]


INVALID_EVENTS: list[dict[str, Any]] = [
    {
        "event_id": "EVT-9001",
        "cargo_key": "HC-C99-UNKNOWN-9001",
        "cabin_id": "C99",
        "sequence_no": 9001,
        "collected_at": "40.000",
        "sent_at": "40.000",
        "priority": "HIGH",
    },
    {
        "event_id": "EVT-9002",
        "cargo_key": "HC-C01-REVERSE-9002",
        "cabin_id": "C01",
        "sequence_no": 9002,
        "collected_at": "0.100",
        "sent_at": "40.100",
        "priority": "LOW",
    },
    {
        "event_id": "EVT-DUP-107",
        "cargo_key": "HC-C01-DUPLICATE-107",
        "cabin_id": "C01",
        "sequence_no": 107,
        "collected_at": "40.200",
        "sent_at": "40.200",
        "priority": "HIGH",
    },
    {
        "event_id": "EVT-9003",
        "cabin_id": "C02",
        "sequence_no": 9003,
        "collected_at": "40.300",
        "sent_at": "40.300",
        "priority": "MEDIUM",
    },
    {
        "event_id": "EVT-9004",
        "cargo_key": "HC-C03-BADSEQ-9004",
        "cabin_id": "C03",
        "sequence_no": "SEQ-BAD",
        "collected_at": "40.400",
        "sent_at": "40.400",
        "priority": "LOW",
    },
]


EXPECTED_TRUTH: dict[str, Any] = {
    "schema": "coldchain-ground-truth/v1",
    "seed": DEFAULT_SEED,
    "time_origin": TIME_ORIGIN,
    "rejected_event_ids": [
        "EVT-9001",
        "EVT-9002",
        "EVT-DUP-107",
        "EVT-9003",
        "EVT-9004",
    ],
    "rejection_reason_codes": {
        "EVT-9001": "unknown_cabin",
        "EVT-9002": "logical_time_reversed",
        "EVT-DUP-107": "duplicate_sequence_no",
        "EVT-9003": "missing_cargo_key",
        "EVT-9004": "invalid_sequence_no",
    },
    "clock_skew_event_ids": [
        "EVT-0118",
        "EVT-0119",
        "EVT-0120",
        "EVT-1101",
        "EVT-1102",
        "EVT-1103",
        "EVT-1104",
        "EVT-1105",
        "EVT-1106",
    ],
    "queue_full_drop_event_ids": [
        "EVT-0111", "EVT-0112", "EVT-0113", "EVT-0114",
        "EVT-0115", "EVT-0116", "EVT-0117", "EVT-0118",
        "EVT-0407", "EVT-0408", "EVT-0409", "EVT-0410",
        "EVT-0809", "EVT-0810",
    ],
    "token_insufficient_drop_event_ids": [
        "EVT-0119",
        "EVT-0206",
        "EVT-0411",
        "EVT-0414",
        "EVT-0416",
    ],
    "timeout_event_ids": ["EVT-0811", "EVT-0812", "EVT-0813", "EVT-0814"],
    "timeout_deadline_at": {
        "EVT-0811": "26.600",
        "EVT-0812": "26.700",
        "EVT-0813": "26.800",
        "EVT-0814": "26.900",
    },
    "expected_window_accounts": [
        {"window_id": "W01", "successful_event_count": 21, "token_consumed": "21.000", "verdict": "OVER_LIMIT"},
        {"window_id": "W02", "successful_event_count": 22, "token_consumed": "22.000", "verdict": "OVER_LIMIT"},
        {"window_id": "W03", "successful_event_count": 11, "token_consumed": "11.000", "verdict": "OVER_LIMIT"},
        {"window_id": "W04", "successful_event_count": 9, "token_consumed": "9.000", "verdict": "WITHIN_LIMIT"},
        {"window_id": "W05", "successful_event_count": 0, "token_consumed": "0.000", "verdict": "WITHIN_LIMIT"},
    ],
    "burst_truth": [
        {"at": "2.000", "sequence_nos": list(range(101, 121)), "description": "首个冷藏突发，触发队列上限与令牌不足丢弃"},
        {"at": "12.000", "sequence_nos": list(range(401, 417)), "description": "第二个低温舱突发，跨 A 配置窗口前积压"},
        {"at": "22.000", "sequence_nos": list(range(801, 815)), "description": "配置 B 下老龄低优先级事件超时真值"},
    ],
}


def build_event_records(seed: int = DEFAULT_SEED) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    for group in SCENARIO_GROUPS:
        sent_at = group["sent_at"]
        for sequence_no, cabin_id, priority, collected_at in group["rows"]:
            event_id = f"EVT-{sequence_no:04d}"
            records.append(
                {
                    "event_id": event_id,
                    "cargo_key": f"HC-{cabin_id}-CARGO-{sequence_no:04d}",
                    "cabin_id": cabin_id,
                    "sequence_no": sequence_no,
                    "collected_at": collected_at,
                    "sent_at": sent_at,
                    "priority": priority,
                    "cargo_batch": f"BATCH-{seed}-{rng.randrange(100000, 999999)}",
                }
            )
    records.extend(INVALID_EVENTS)
    return records


def generate_samples(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    events = build_event_records(seed)
    truth = dict(EXPECTED_TRUTH)
    truth["seed"] = seed
    if seed != DEFAULT_SEED:
        truth["note"] = "Non-default seed changes cargo batch labels; scenario timings remain the embedded acceptance scenario."

    paths = {
        "cabins": write_json(output / "cabins.json", {"schema": "coldchain-cabins/v1", "seed": seed, "cabins": CABINS}),
        "config": write_json(output / "link_config.json", LINK_CONFIG),
        "events": write_jsonl(output / "events.jsonl", events),
        "truth": write_json(output / "ground_truth.json", truth),
        "manifest": write_json(
            output / "generator_manifest.json",
            {
                "schema": "coldchain-generator-manifest/v1",
                "generator": "coldchain_link.generator.generate_samples",
                "seed": seed,
                "event_record_count": len(events),
                "valid_scenario_event_count": len(events) - len(INVALID_EVENTS),
                "invalid_event_count": len(INVALID_EVENTS),
                "files": ["cabins.json", "link_config.json", "events.jsonl", "ground_truth.json"],
            },
        ),
    }
    return paths
