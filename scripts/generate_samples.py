#!/usr/bin/env python3
"""Generate the deterministic request/event/edit sample set.

Only the Python standard library is used.  Running this script rewrites the
three sample files under data/ with stable ordering and no wall-clock input.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


REQUESTS = [
    {
        "request_id": "REQ-0001",
        "transaction_id": "TX-0001",
        "department": "计算机学院",
        "resource_type": "GPU_LAB",
        "lab_id": "LAB-CS-GPU",
        "bench_id": "BENCH-CS-01",
        "device_id": "GPU-POOL-01",
        "door_id": "DOOR-CS-01",
        "billing_account": "BILL-CS",
        "fee_cents": 1200,
        "created_at": 1000,
    },
    {
        "request_id": "REQ-0002",
        "transaction_id": "TX-0002",
        "department": "物理学院",
        "resource_type": "OPTICS_LAB",
        "lab_id": "LAB-PHY-OPT",
        "bench_id": "BENCH-PHY-01",
        "device_id": "OPTICS-POOL-01",
        "door_id": "DOOR-PHY-01",
        "billing_account": "BILL-PHY",
        "fee_cents": 1800,
        "created_at": 1000,
    },
    {
        "request_id": "REQ-0003",
        "transaction_id": "TX-0003",
        "department": "化学学院",
        "resource_type": "CHEM_LAB",
        "lab_id": "LAB-CHEM-01",
        "bench_id": "BENCH-CHEM-01",
        "device_id": "SPECTRO-01",
        "door_id": "DOOR-CHEM-01",
        "billing_account": "BILL-CHEM",
        "fee_cents": 1500,
        "created_at": 1000,
    },
    {
        "request_id": "REQ-0004",
        "transaction_id": "TX-0004",
        "department": "计算机学院",
        "resource_type": "GPU_LAB",
        "lab_id": "LAB-CS-GPU",
        "bench_id": "BENCH-CS-02",
        "device_id": "GPU-POOL-01",
        "door_id": "DOOR-CS-01",
        "billing_account": "BILL-CS",
        "fee_cents": 900,
        "created_at": 1200,
    },
    {
        "request_id": "REQ-0005",
        "transaction_id": "TX-0005",
        "department": "生物学院",
        "resource_type": "BIO_LAB",
        "lab_id": "LAB-BIO-01",
        "bench_id": "BENCH-BIO-01",
        "device_id": "MICRO-01",
        "door_id": "DOOR-BIO-01",
        "billing_account": "BILL-BIO",
        "fee_cents": 700,
        "created_at": 1400,
    },
    {
        "request_id": "REQ-0006",
        "transaction_id": "TX-0006",
        "department": "电子工程学院",
        "resource_type": "CIRCUIT_LAB",
        "lab_id": "LAB-EE-01",
        "bench_id": "BENCH-EE-01",
        "device_id": "SCOPE-01",
        "door_id": "DOOR-EE-01",
        "billing_account": "BILL-EE",
        "fee_cents": 1100,
        "created_at": 1600,
    },
    {
        "request_id": "REQ-0007",
        "transaction_id": "TX-0007",
        "department": "计算机学院",
        "resource_type": "GPU_LAB",
        "lab_id": "LAB-CS-GPU",
        "bench_id": "BENCH-CS-03",
        "device_id": "GPU-POOL-01",
        "door_id": "DOOR-CS-01",
        "billing_account": "BILL-CS",
        "fee_cents": 1600,
        "created_at": 1800,
    },
    {
        "request_id": "REQ-0008",
        "transaction_id": "TX-0008",
        "department": "物理学院",
        "resource_type": "OPTICS_LAB",
        "lab_id": "LAB-PHY-OPT",
        "bench_id": "BENCH-PHY-02",
        "device_id": "OPTICS-POOL-01",
        "door_id": "DOOR-PHY-01",
        "billing_account": "BILL-PHY",
        "fee_cents": 2100,
        "created_at": 2000,
    },
    {
        "request_id": "REQ-0009",
        "transaction_id": "TX-0009",
        "department": "化学学院",
        "resource_type": "CHEM_LAB",
        "lab_id": "LAB-CHEM-01",
        "bench_id": "BENCH-CHEM-02",
        "device_id": "SPECTRO-01",
        "door_id": "DOOR-CHEM-01",
        "billing_account": "BILL-CHEM",
        "fee_cents": 1300,
        "created_at": 2200,
    },
    {
        "request_id": "REQ-0010",
        "transaction_id": "TX-0010",
        "department": "生物学院",
        "resource_type": "BIO_LAB",
        "lab_id": "LAB-BIO-01",
        "bench_id": "BENCH-BIO-02",
        "device_id": "MICRO-01",
        "door_id": "DOOR-BIO-01",
        "billing_account": "BILL-BIO",
        "fee_cents": 800,
        "created_at": 2400,
    },
    {
        "request_id": "REQ-0011",
        "transaction_id": "TX-0011",
        "department": "电子工程学院",
        "resource_type": "CIRCUIT_LAB",
        "lab_id": "LAB-EE-01",
        "bench_id": "BENCH-EE-02",
        "device_id": "SCOPE-01",
        "door_id": "DOOR-EE-01",
        "billing_account": "BILL-EE",
        "fee_cents": 1000,
        "created_at": 2600,
    },
    {
        "request_id": "REQ-0012",
        "transaction_id": "TX-0012",
        "department": "计算机学院",
        "resource_type": "GPU_LAB",
        "lab_id": "LAB-CS-GPU",
        "bench_id": "BENCH-CS-04",
        "device_id": "GPU-POOL-01",
        "door_id": "DOOR-CS-01",
        "billing_account": "BILL-CS",
        "fee_cents": 1400,
        "created_at": 2800,
    },
]


def step_event(
    event_id: str,
    position: int,
    transaction_id: str,
    logical_time: int,
    step_id: str,
    status: str,
    output: dict[str, object] | None = None,
    **extra: object,
) -> dict[str, object]:
    event: dict[str, object] = {
        "event_id": event_id,
        "position": position,
        "transaction_id": transaction_id,
        "logical_time": logical_time,
        "type": "step_result",
        "step_id": step_id,
        "status": status,
    }
    if output:
        event["output"] = output
    event.update(extra)
    return event


EVENTS = [
    step_event(
        "EV-0001",
        1,
        "TX-0001",
        1300,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0001", "bench_id": "BENCH-CS-01", "fee_cents": 1200, "billing_account": "BILL-CS"},
    ),
    step_event(
        "EV-0002",
        1,
        "TX-0002",
        1400,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0002", "bench_id": "BENCH-PHY-01", "fee_cents": 1800, "billing_account": "BILL-PHY"},
    ),
    step_event(
        "EV-0003",
        1,
        "TX-0003",
        1500,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0003", "bench_id": "BENCH-CHEM-01", "fee_cents": 1500, "billing_account": "BILL-CHEM"},
    ),
    step_event(
        "EV-0004",
        1,
        "TX-0004",
        1600,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0004", "bench_id": "BENCH-CS-02", "fee_cents": 900, "billing_account": "BILL-CS"},
    ),
    step_event(
        "EV-0005",
        1,
        "TX-0005",
        1700,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0005", "bench_id": "BENCH-BIO-01", "fee_cents": 700, "billing_account": "BILL-BIO"},
    ),
    step_event(
        "EV-0006",
        1,
        "TX-0006",
        1900,
        "accept_reservation",
        "failure",
        reason="booking_catalog_unavailable",
    ),
    step_event(
        "EV-0007",
        1,
        "TX-0007",
        2100,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0007", "bench_id": "BENCH-CS-03", "fee_cents": 1600, "billing_account": "BILL-CS"},
    ),
    step_event(
        "EV-0008",
        1,
        "TX-0008",
        2300,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0008", "bench_id": "BENCH-PHY-02", "fee_cents": 2100, "billing_account": "BILL-PHY"},
    ),
    {
        "event_id": "EV-0009",
        "position": 2,
        "transaction_id": "TX-0005",
        "logical_time": 2550,
        "type": "cancel",
        "cancel_mode": "graceful",
        "reason": "manual_abort_by_operator",
        "step_id": "allocate_device",
    },
    step_event(
        "EV-0010",
        1,
        "TX-0009",
        2700,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0009", "bench_id": "BENCH-CHEM-02", "fee_cents": 1300, "billing_account": "BILL-CHEM"},
    ),
    step_event(
        "EV-0011",
        1,
        "TX-0010",
        2900,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0010", "bench_id": "BENCH-BIO-02", "fee_cents": 800, "billing_account": "BILL-BIO"},
    ),
    step_event(
        "EV-0012",
        2,
        "TX-0001",
        3000,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0001", "device_id": "GPU-POOL-01"},
    ),
    step_event(
        "EV-0013",
        1,
        "TX-0011",
        3150,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0011", "bench_id": "BENCH-EE-02", "fee_cents": 1000, "billing_account": "BILL-EE"},
    ),
    step_event(
        "EV-0014",
        2,
        "TX-0002",
        3200,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0002", "device_id": "OPTICS-POOL-01"},
    ),
    step_event(
        "EV-0015",
        2,
        "TX-0003",
        3300,
        "allocate_device",
        "failure",
        reason="device_capacity_exhausted",
    ),
    step_event(
        "EV-0016",
        1,
        "TX-0012",
        3400,
        "accept_reservation",
        "success",
        {"booking_id": "BK-0012", "bench_id": "BENCH-CS-04", "fee_cents": 1400, "billing_account": "BILL-CS"},
    ),
    step_event(
        "EV-0017",
        2,
        "TX-0004",
        3500,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0004", "device_id": "GPU-POOL-01"},
    ),
    step_event(
        "EV-0018",
        2,
        "TX-0007",
        4200,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0007", "device_id": "GPU-POOL-01"},
    ),
    step_event(
        "EV-0019",
        2,
        "TX-0008",
        4600,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0008", "device_id": "OPTICS-POOL-01"},
    ),
    {
        "event_id": "EV-0019-DUP",
        "position": 2,
        "transaction_id": "TX-0008",
        "logical_time": 4700,
        "type": "step_result",
        "step_id": "allocate_device",
        "status": "success",
        "duplicate_of": "EV-0019",
        "output": {"lease_id": "LEASE-0008", "device_id": "OPTICS-POOL-01"},
    },
    step_event(
        "EV-0020",
        2,
        "TX-0009",
        5000,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0009", "device_id": "SPECTRO-01"},
    ),
    step_event(
        "EV-0021",
        3,
        "TX-0001",
        5000,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0001", "door_id": "DOOR-CS-01"},
    ),
    {
        "event_id": "EV-0020-OOO",
        "position": 99,
        "transaction_id": "TX-0009",
        "logical_time": 5050,
        "type": "step_result",
        "step_id": "authorize_access",
        "status": "success",
        "output": {"access_grant_id": "ACCESS-FUTURE", "door_id": "DOOR-CHEM-01"},
    },
    step_event(
        "EV-0022",
        3,
        "TX-0001",
        5100,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0001-RETRY", "door_id": "DOOR-CS-01"},
        duplicate_of="EV-0021",
    ),
    step_event(
        "EV-0023",
        3,
        "TX-0002",
        5200,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0002", "door_id": "DOOR-PHY-01"},
    ),
    step_event(
        "EV-0023",
        3,
        "TX-0002",
        5250,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0002", "door_id": "DOOR-PHY-01"},
        duplicate_of="EV-0023",
    ),
    {
        "event_id": "EV-0024",
        "position": 3,
        "transaction_id": "TX-0004",
        "logical_time": 5400,
        "type": "cancel",
        "cancel_mode": "graceful",
        "reason": "timeout",
        "step_id": "authorize_access",
    },
    step_event(
        "EV-0025",
        2,
        "TX-0010",
        5400,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0010", "device_id": "MICRO-01"},
    ),
    step_event(
        "EV-0026",
        2,
        "TX-0011",
        5800,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0011", "device_id": "SCOPE-01"},
    ),
    step_event(
        "EV-0027",
        2,
        "TX-0012",
        6000,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0012", "door_id": "DOOR-CS-01"},
    ),
    {
        "event_id": "EV-0028",
        "position": 3,
        "transaction_id": "TX-0007",
        "logical_time": 6200,
        "type": "forced_termination",
        "step_id": "authorize_access",
        "exit_record": False,
        "reason": "worker_killed_without_exit_record",
    },
    step_event(
        "EV-0029",
        3,
        "TX-0008",
        6800,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0008", "door_id": "DOOR-PHY-01"},
    ),
    step_event(
        "EV-0030",
        3,
        "TX-0009",
        7200,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0009", "door_id": "DOOR-CHEM-01"},
    ),
    step_event(
        "EV-0031",
        3,
        "TX-0010",
        7400,
        "authorize_access",
        "failure",
        reason="door_controller_rejected",
    ),
    step_event(
        "EV-0032",
        3,
        "TX-0011",
        7800,
        "authorize_access",
        "success",
        {"access_grant_id": "ACCESS-0011", "door_id": "DOOR-EE-01"},
    ),
    step_event(
        "EV-0033",
        3,
        "TX-0012",
        8000,
        "allocate_device",
        "success",
        {"lease_id": "LEASE-0012", "device_id": "GPU-POOL-01"},
    ),
]


EDITS = [
    {
        "edit_id": "EDIT-0001",
        "logical_time": 2500,
        "op": "update_timeout",
        "step_id": "allocate_device",
        "timeout_seconds": 45,
        "reason": "设备服务高峰期限流，放宽分配步骤超时阈值",
    },
    {
        "edit_id": "EDIT-0002",
        "logical_time": 3300,
        "op": "reorder",
        "new_order": [
            "accept_reservation",
            "authorize_access",
            "allocate_device",
        ],
        "new_depends_on": {
            "authorize_access": [
                "accept_reservation"
            ],
            "allocate_device": [
                "accept_reservation"
            ]
        },
        "reason": "先校验门禁资格，再分配实体设备；仅续算区间内事务",
    },
]


SCENARIO = {
    "scenario_id": "campus-lab-long-tx-v1",
    "logical_time_unit": "milliseconds",
    "description": "确定性预约、步骤结果、取消/强杀与局部流程编辑样本",
    "request_count": len(REQUESTS),
    "event_count": len(EVENTS),
    "edit_count": len(EDITS),
    "expected_terminal_counts": {
        "SUCCEEDED": 6,
        "COMPENSATED": 5,
        "NEEDS_REVIEW": 1,
    },
    "invalid_workflows": {
        "data/workflows/invalid_missing_compensation.json": "WF_MISSING_COMPENSATION",
        "data/workflows/invalid_cycle.json": "WF_CYCLE",
    },
}


def main() -> None:
    write_json(DATA / "requests.json", {"schema_version": 1, "requests": REQUESTS})
    events = sorted(
        EVENTS,
        key=lambda item: (int(item["logical_time"]), str(item["transaction_id"]), int(item["position"]), str(item["event_id"])),
    )
    write_json(DATA / "events.json", {"schema_version": 1, "events": events})
    writes = sorted(EDITS, key=lambda item: (int(item["logical_time"]), str(item["edit_id"])))
    write_json(DATA / "edits.json", {"schema_version": 1, "edits": writes})
    write_json(DATA / "scenario.json", SCENARIO)
    print(f"generated {len(REQUESTS)} requests, {len(EVENTS)} events, {len(EDITS)} edits under {DATA}")


if __name__ == "__main__":
    main()
