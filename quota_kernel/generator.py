from __future__ import annotations

from typing import Any

from .engine import ReplayEngine
from .jsonio import canonical_sha256
from .model import load_scenario


_MASK64 = (1 << 64) - 1


class SplitMix64:
    """Small cross-version deterministic PRNG used only by sample generation."""

    def __init__(self, seed: int):
        self.state = seed & _MASK64

    def next_u64(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & _MASK64
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK64
        return (value ^ (value >> 31)) & _MASK64

    def randint(self, low: int, high: int) -> int:
        if high < low:
            raise ValueError("empty integer range")
        return low + self.next_u64() % (high - low + 1)

    def split_positive(self, total: int, parts: int, minimum: int) -> list[int]:
        if parts <= 0 or total < parts * minimum:
            raise ValueError("cannot split total with requested minimum")
        remaining = total - parts * minimum
        cuts = sorted(
            self.randint(0, remaining) for _ in range(parts - 1)
        )
        values: list[int] = []
        previous = 0
        for cut in cuts:
            values.append(cut - previous)
            previous = cut
        values.append(remaining - previous)
        return [value + minimum for value in values]


def _report(
    event_id: str,
    at: int,
    group_id: str,
    messages: int,
    cycle_id: str,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "at": at,
        "type": "report",
        "cycle_id": cycle_id,
        "group_id": group_id,
        "messages": messages,
    }


def _borrow_apply(
    event_id: str,
    at: int,
    cycle_id: str,
    application_id: str,
    loan_id: str,
    lender_id: str,
    borrower_id: str,
    amount: int,
    guarantee_return: int,
    priority: int,
    start_at: int,
    end_at: int,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "at": at,
        "type": "borrow_apply",
        "cycle_id": cycle_id,
        "application_id": application_id,
        "loan_id": loan_id,
        "lender_id": lender_id,
        "borrower_id": borrower_id,
        "amount": amount,
        "guarantee_return": guarantee_return,
        "priority": priority,
        "start_at": start_at,
        "end_at": end_at,
    }


def build_sample_scenario(seed: int = 20261129) -> dict[str, Any]:
    rng = SplitMix64(seed)
    b_parts = rng.split_positive(260, 3, minimum=40)
    c_parts = rng.split_positive(540, 2, minimum=120)

    events: list[dict[str, Any]] = [
        _report("E-A-C1-1", 10, "group-a-1", 30, "C1"),
        _report("E-A-C1-2", 20, "group-a-1", 30, "C1"),
        _report("E-B-C1-1", 50, "group-b-1", b_parts[0], "C1"),
        _report("E-C-C1-1", 60, "group-c-1", c_parts[0], "C1"),
        _report("E-D-C1-1", 80, "group-d-1", 100, "C1"),
        _borrow_apply(
            "E-APP-C1-1",
            100,
            "C1",
            "APP-C1-AB-1",
            "LOAN-C1-AB-1",
            "tenant-a",
            "tenant-b",
            220,
            220,
            2,
            100,
            320,
        ),
        _borrow_apply(
            "E-APP-C1-2",
            130,
            "C1",
            "APP-C1-AC-1",
            "LOAN-C1-AC-1",
            "tenant-a",
            "tenant-c",
            120,
            120,
            1,
            130,
            380,
        ),
        _borrow_apply(
            "E-APP-C1-3",
            160,
            "C1",
            "APP-C1-AB-2",
            "LOAN-C1-AB-2",
            "tenant-a",
            "tenant-b",
            50,
            50,
            3,
            160,
            300,
        ),
        _borrow_apply(
            "E-APP-C1-4",
            170,
            "C1",
            "APP-C1-AC-LONG",
            "LOAN-C1-AC-LONG",
            "tenant-a",
            "tenant-c",
            60,
            60,
            4,
            170,
            600,
        ),
        _borrow_apply(
            "E-APP-C1-5",
            180,
            "C1",
            "APP-C1-AC-OVER",
            "LOAN-C1-AC-OVER",
            "tenant-a",
            "tenant-c",
            70,
            70,
            5,
            180,
            400,
        ),
        _report("E-B-C1-2", 190, "group-b-1", b_parts[1], "C1"),
        _report("E-C-C1-2", 200, "group-c-1", c_parts[1], "C1"),
        {
            "event_id": "E-RET-C1-1",
            "at": 300,
            "type": "borrow_return",
            "cycle_id": "C1",
            "loan_id": "LOAN-C1-AB-1",
            "amount": 20,
        },
        _report("E-A-C1-BURST", 340, "group-a-1", 190, "C1"),
        _report("E-B-C1-3", 360, "group-b-1", b_parts[2], "C1"),
        _report("E-A-C2-1", 1010, "group-a-2", 80, "C2"),
        _borrow_apply(
            "E-APP-C2-1",
            1050,
            "C2",
            "APP-C2-AC-1",
            "LOAN-C2-AC-1",
            "tenant-a",
            "tenant-c",
            150,
            150,
            1,
            1050,
            1300,
        ),
        _borrow_apply(
            "E-APP-C2-2",
            1060,
            "C2",
            "APP-C2-AB-1",
            "LOAN-C2-AB-1",
            "tenant-a",
            "tenant-b",
            200,
            200,
            2,
            1060,
            1400,
        ),
        _report("E-B-C2-1", 1150, "group-b-1", 240, "C2"),
        _report("E-C-C2-1", 1200, "group-c-1", 520, "C2"),
        _report("E-D-C2-1", 1220, "group-d-1", 120, "C2"),
    ]
    events.sort(key=lambda item: item["at"])
    for index, event in enumerate(events, 1):
        event["seq"] = index

    scenario = {
        "schema_version": 1,
        "scenario_id": f"telemetry-quota-sample-{seed}",
        "seed": seed,
        "max_lease": 350,
        "cycles": [
            {"cycle_id": "C1", "start_at": 0, "end_at": 1000},
            {"cycle_id": "C2", "start_at": 1000, "end_at": 2000},
        ],
        "tenants": [
            {
                "tenant_id": "tenant-a",
                "base_quota": 1000,
                "borrow_limit": 120,
                "guarantee_min": 200,
            },
            {
                "tenant_id": "tenant-b",
                "base_quota": 700,
                "borrow_limit": 260,
                "guarantee_min": 100,
            },
            {
                "tenant_id": "tenant-c",
                "base_quota": 500,
                "borrow_limit": 180,
                "guarantee_min": 80,
            },
            {
                "tenant_id": "tenant-d",
                "base_quota": 400,
                "borrow_limit": 100,
                "guarantee_min": 50,
            },
        ],
        "device_groups": [
            {
                "group_id": "group-a-1",
                "tenant_id": "tenant-a",
                "channel_id": "channel-a-1",
                "channel_capacity": 900,
                "unit": {"name": "decau", "units_per_message": 2},
            },
            {
                "group_id": "group-a-2",
                "tenant_id": "tenant-a",
                "channel_id": "channel-a-2",
                "channel_capacity": 500,
                "unit": {"name": "unit", "units_per_message": 1},
            },
            {
                "group_id": "group-b-1",
                "tenant_id": "tenant-b",
                "channel_id": "channel-b-1",
                "channel_capacity": 1000,
                "unit": {"name": "triplet", "units_per_message": 3},
            },
            {
                "group_id": "group-c-1",
                "tenant_id": "tenant-c",
                "channel_id": "channel-c-1",
                "channel_capacity": 700,
                "unit": {"name": "unit", "units_per_message": 1},
            },
            {
                "group_id": "group-d-1",
                "tenant_id": "tenant-d",
                "channel_id": "channel-d-1",
                "channel_capacity": 300,
                "unit": {"name": "unit", "units_per_message": 1},
            },
        ],
        "events": events,
    }
    return scenario


def build_truth(scenario: dict[str, Any]) -> dict[str, Any]:
    parsed = load_scenario(scenario)
    result = ReplayEngine(parsed).run()
    account_checks = [
        {
            "cycle_id": account["cycle_id"],
            "tenant_id": account["tenant_id"],
            "reported_units": account["reported_units"],
            "admitted_usage_units": account["admitted_usage_units"],
            "suppressed_units": account["suppressed_units"],
            "available_quota_units": account["available_quota_units"],
            "lendable_upper_units": account["lendable_upper_units"],
            "lendable_binding_constraint": account[
                "lendable_binding_constraint"
            ],
            "borrowable_remaining_units": account[
                "borrowable_remaining_units"
            ],
            "suppression_status": account["suppression_status"],
        }
        for account in result["accounts"]
    ]
    return {
        "schema_version": 1,
        "scenario_id": scenario["scenario_id"],
        "seed": scenario["seed"],
        "input_sha256": canonical_sha256(scenario),
        "generated_by": "quota-kernel.generator",
        "deterministic": True,
        "expected_checks": {
            "accounts": account_checks,
            "borrow_grants": result["borrow_grants"],
            "borrow_rejections": result["borrow_rejections"],
            "recoveries": result["recoveries"],
            "guarantee_checks": result["guarantee_checks"],
            "suppression": result["suppression"],
            "conservation": result["conservation"],
            "summary": result["summary"],
        },
        "result": result,
    }
