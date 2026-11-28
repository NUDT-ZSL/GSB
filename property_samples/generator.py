from __future__ import annotations

import copy
import random
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .core import (
    HASH_SCHEMA,
    SORT_RULE,
    WINNER_RULE,
    build_full_samples,
    compute_window,
    find_ledger_version,
    format_timestamp,
    parse_timestamp,
)
from .io_utils import digest_named_files, read_json, write_json, write_jsonl
from .paths import PipelinePaths
from .reporting import build_batch_stats, traceability_rows


DEFAULT_SEED = 20251129
DEFAULT_BATCH_SIZE = 20

BUILDINGS = [
    ("BLD-A", "A"),
    ("BLD-B", "B"),
    ("BLD-C", "C"),
    ("BLD-D", "D"),
    ("BLD-E", "E"),
    ("BLD-F", "F"),
]

FACILITY_TYPES = [
    {
        "name": "elevator",
        "cycle": 30,
        "urgency": "high",
        "issues": [
            "电梯门反复开合",
            "轿厢运行异响",
            "楼层按钮无响应",
            "电梯停层位置偏移",
        ],
    },
    {
        "name": "water_pump",
        "cycle": 45,
        "urgency": "critical",
        "issues": [
            "生活水泵压力骤降",
            "泵体异常振动",
            "地下室积水报警",
            "供水管接头渗漏",
        ],
    },
    {
        "name": "fire_system",
        "cycle": 30,
        "urgency": "critical",
        "issues": [
            "消防主机故障灯常亮",
            "烟感探测器误报",
            "喷淋末端试水压力不足",
            "防火卷帘无法下降",
        ],
    },
    {
        "name": "hvac",
        "cycle": 60,
        "urgency": "medium",
        "issues": [
            "空调出风温度异常",
            "新风机组噪声偏大",
            "冷凝水管滴水",
            "空调控制面板离线",
        ],
    },
    {
        "name": "electrical",
        "cycle": 90,
        "urgency": "high",
        "issues": [
            "配电箱异味并有温升",
            "楼层照明频繁跳闸",
            "应急电源切换失败",
            "电缆桥架局部过热",
        ],
    },
    {
        "name": "plumbing",
        "cycle": 14,
        "urgency": "medium",
        "issues": [
            "卫生间下水返味",
            "厨房排水速度缓慢",
            "地漏周边渗水",
            "给水阀门关不严",
        ],
    },
    {
        "name": "access_control",
        "cycle": 30,
        "urgency": "low",
        "issues": [
            "门禁读卡器无法识别",
            "闭门器回弹过快",
            "访客二维码失效",
            "单元门磁吸失效",
        ],
    },
    {
        "name": "lighting",
        "cycle": 60,
        "urgency": "low",
        "issues": [
            "走廊灯带闪烁",
            "地下车库灯具不亮",
            "庭院灯定时失效",
            "应急照明指示牌熄灭",
        ],
    },
]

URGENCY_ORDER = ["low", "medium", "high", "critical"]


def _round_minute(value: datetime) -> datetime:
    return value.replace(second=0, microsecond=0)


def _random_datetime(
    rng: random.Random, start: datetime, end: datetime
) -> datetime:
    span_seconds = max(1, int((end - start).total_seconds()))
    return _round_minute(start + timedelta(seconds=rng.randrange(span_seconds)))


def _maintenance_records(
    rng: random.Random,
    facility_id: str,
    version: int,
    start: datetime,
    end: datetime,
    count: int,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if end <= start:
        return records
    for index in range(count):
        performed_at = _random_datetime(rng, start, end)
        records.append(
            {
                "record_id": f"MR-{facility_id}-{version}-{index + 1:02d}",
                "performed_at": format_timestamp(performed_at),
                "result": rng.choice(
                    ["normal", "adjusted", "parts_replaced", "monitor"]
                ),
                "duration_minutes": rng.choice([25, 40, 55, 75, 90]),
            }
        )
    records.sort(key=lambda row: (row["performed_at"], row["record_id"]))
    return records


def _make_facility_ledger(rng: random.Random) -> list[dict[str, Any]]:
    ledger: list[dict[str, Any]] = []
    initial_start = datetime(2025, 1, 1)
    history_facilities = {4: 1, 11: 1, 17: 1, 21: 1}
    for index in range(1, 25):
        facility_id = f"FAC-{index:03d}"
        facility_type = FACILITY_TYPES[(index - 1) % len(FACILITY_TYPES)]
        building_base, building_letter = BUILDINGS[(index - 1) % len(BUILDINGS)]
        room_no = f"{building_letter}-{(index - 1) // len(BUILDINGS) + 1:02d}{(index - 1) % 10 + 1:02d}"
        cycle_days = int(facility_type["cycle"])
        if index == 7:
            cycle_days = 0

        change_count = history_facilities.get(index, 0)
        if change_count:
            change_at = initial_start + timedelta(days=75 + index * 3)
            first_end = format_timestamp(change_at)
            next_building, next_letter = BUILDINGS[
                ((index - 1) + 1) % len(BUILDINGS)
            ]
            next_room = f"{next_letter}-{(index - 1) // len(BUILDINGS) + 2:02d}{index % 10 + 1:02d}"
            ledger.append(
                {
                    "facility_id": facility_id,
                    "version": 1,
                    "effective_from": format_timestamp(initial_start),
                    "effective_to": first_end,
                    "building_id": building_base,
                    "room_no": room_no,
                    "facility_type": facility_type["name"],
                    "maintenance_cycle_days": cycle_days,
                    "maintenance_records": _maintenance_records(
                        rng,
                        facility_id,
                        1,
                        initial_start,
                        change_at,
                        3,
                    ),
                }
            )
            ledger.append(
                {
                    "facility_id": facility_id,
                    "version": 2,
                    "effective_from": first_end,
                    "effective_to": None,
                    "building_id": next_building,
                    "room_no": next_room,
                    "facility_type": facility_type["name"],
                    "maintenance_cycle_days": cycle_days,
                    "maintenance_records": _maintenance_records(
                        rng,
                        facility_id,
                        2,
                        change_at,
                        datetime(2025, 10, 1),
                        3,
                    ),
                }
            )
        else:
            ledger.append(
                {
                    "facility_id": facility_id,
                    "version": 1,
                    "effective_from": format_timestamp(initial_start),
                    "effective_to": None,
                    "building_id": building_base,
                    "room_no": room_no,
                    "facility_type": facility_type["name"],
                    "maintenance_cycle_days": cycle_days,
                    "maintenance_records": _maintenance_records(
                        rng,
                        facility_id,
                        1,
                        initial_start,
                        datetime(2025, 10, 1),
                        4,
                    ),
                }
            )
    ledger.sort(
        key=lambda row: (
            row["facility_id"],
            row["version"],
            row["effective_from"],
        )
    )
    return ledger


def _urgency_label(facility_type: dict[str, Any], rng: random.Random) -> str:
    current = URGENCY_ORDER.index(facility_type["urgency"])
    if rng.random() < 0.15 and current < len(URGENCY_ORDER) - 1:
        current += 1
    elif rng.random() < 0.10 and current > 0:
        current -= 1
    return URGENCY_ORDER[current]


def _make_tickets(
    rng: random.Random,
    ledger: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ledger_by_facility: dict[str, list[dict[str, Any]]] = {}
    for row in ledger:
        ledger_by_facility.setdefault(row["facility_id"], []).append(row)
    usable_facilities = [
        row
        for facility_id, rows in sorted(ledger_by_facility.items())
        if facility_id != "FAC-007"
        for row in [find_ledger_version(rows, datetime(2025, 5, 1)) or rows[-1]]
    ]

    start = datetime(2025, 1, 5, 7, 30)
    end = datetime(2025, 9, 20, 20, 30)
    tickets: list[dict[str, Any]] = []
    for index in range(1, 116):
        facility = rng.choice(usable_facilities)
        facility_id = facility["facility_id"]
        facility_type = next(
            item
            for item in FACILITY_TYPES
            if item["name"] == facility["facility_type"]
        )
        reported_at = _random_datetime(rng, start, end)
        version = find_ledger_version(
            ledger_by_facility[facility_id], reported_at
        )
        if version is None:
            version = ledger_by_facility[facility_id][-1]
        status_roll = rng.random()
        if status_roll < 0.72:
            status = "submitted"
            resolution = None
            duration_minutes = None
        elif status_roll < 0.90:
            status = "in_progress"
            resolution = None
            duration_minutes = None
        else:
            status = "closed"
            resolution = rng.choice(
                ["repaired", "adjusted", "parts_replaced", "false_alarm"]
            )
            duration_minutes = rng.choice([30, 45, 60, 90, 120, 180])
        ticket = {
            "ticket_no": f"WO-2025-{index:06d}",
            "report_seq": 1,
            "reported_at": format_timestamp(reported_at),
            "building_id": version["building_id"],
            "room_no": version["room_no"],
            "facility_id": facility_id,
            "facility_type": facility_type["name"],
            "description": rng.choice(facility_type["issues"]),
            "status": status,
            "resolution": resolution,
            "duration_minutes": duration_minutes,
            "urgency_label": _urgency_label(facility_type, rng),
        }
        tickets.append(ticket)

    rng.shuffle(tickets)

    for duplicate_index in (4, 19, 37):
        tickets.append(copy.deepcopy(tickets[duplicate_index]))

    supplement_bases = [tickets[8], tickets[26], tickets[44], tickets[61]]
    for supplement_index, base in enumerate(supplement_bases, start=1):
        versions = ledger_by_facility[base["facility_id"]]
        reported_at = datetime.fromisoformat(base["reported_at"])
        version = find_ledger_version(versions, reported_at) or versions[-1]
        window = compute_window(version, reported_at)
        if window is None:
            supplement_at = reported_at
        else:
            window_start = datetime.fromisoformat(window[0])
            window_end = datetime.fromisoformat(window[1])
            candidate_at = reported_at + timedelta(minutes=27)
            if candidate_at >= window_end:
                candidate_at = max(window_start, reported_at - timedelta(minutes=27))
            supplement_at = candidate_at
        supplement = copy.deepcopy(base)
        supplement["ticket_no"] = (
            base["ticket_no"]
            if supplement_index == 2
            else f"{base['ticket_no']}-R{supplement_index}"
        )
        supplement["report_seq"] = 2
        supplement["reported_at"] = format_timestamp(supplement_at)
        supplement["description"] = f"补报：{base['description']}"
        supplement["status"] = "submitted"
        supplement["resolution"] = None
        supplement["duration_minutes"] = None
        tickets.append(supplement)

    invalid_templates = [
        {
            "suffix": "900001",
            "reported_at": None,
            "facility_id": "FAC-001",
        },
        {
            "suffix": "900002",
            "reported_at": "",
            "facility_id": "FAC-002",
        },
        {
            "suffix": "900003",
            "reported_at": "not-a-timestamp",
            "facility_id": "FAC-003",
        },
        {
            "suffix": "900004",
            "reported_at": "2025-05-01T09:00:00",
            "facility_id": "FAC-999",
        },
        {
            "suffix": "900005",
            "reported_at": "2025-05-02T11:00:00",
            "facility_id": "FAC-007",
        },
    ]
    template = {
        "report_seq": 1,
        "building_id": "BLD-A",
        "room_no": "A-0101",
        "facility_type": "elevator",
        "description": "异常工单样本",
        "status": "submitted",
        "resolution": None,
        "duration_minutes": None,
        "urgency_label": "medium",
    }
    for invalid in invalid_templates:
        row = copy.deepcopy(template)
        row["ticket_no"] = f"WO-2025-{invalid['suffix']}"
        row["reported_at"] = invalid["reported_at"]
        row["facility_id"] = invalid["facility_id"]
        tickets.append(row)

    return tickets


def _split_time_between_reports(
    tickets: list[dict[str, Any]],
    ledger_by_facility: dict[str, list[dict[str, Any]]],
    facility_id: str,
) -> datetime | None:
    groups: dict[tuple[str, str], list[datetime]] = {}
    for ticket in tickets:
        if ticket.get("facility_id") != facility_id:
            continue
        reported_at = parse_timestamp(ticket.get("reported_at"))
        if reported_at is None:
            continue
        version = find_ledger_version(ledger_by_facility[facility_id], reported_at)
        if version is None:
            continue
        window = compute_window(version, reported_at)
        if window is None:
            continue
        groups.setdefault((window[0], window[1]), []).append(reported_at)
    for window_key in sorted(groups):
        times = sorted(set(groups[window_key]))
        for before, after in zip(times, times[1:]):
            if after - before >= timedelta(seconds=2):
                return before + (after - before) / 2
    return None


def _make_events(
    rng: random.Random,
    tickets: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    initial_samples: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    selected: list[dict[str, Any]] = []
    seen_facilities: set[str] = set()
    for sample in initial_samples:
        if sample["status"] == "closed":
            continue
        if sample["facility_id"] in seen_facilities:
            continue
        seen_facilities.add(sample["facility_id"])
        selected.append(sample)
        if len(selected) == 3:
            break

    for index, sample in enumerate(selected, start=1):
        events.append(
            {
                "event_id": f"EVT-STATUS-{index:04d}",
                "kind": "ticket_status",
                "effective_at": f"2025-10-0{index}T10:00:00",
                "ticket_no": sample["source_ticket_no"],
                "report_seq": sample["source_report_seq"],
                "patch": {
                    "status": "closed",
                    "resolution": "feedback_backfilled",
                    "duration_minutes": 35 + index * 20,
                },
            }
        )

    by_facility: dict[str, list[dict[str, Any]]] = {}
    for row in ledger:
        by_facility.setdefault(row["facility_id"], []).append(row)

    ledger_targets = [
        ("FAC-003", False, 45),
        ("FAC-011", True, 20),
    ]
    for index, (facility_id, move_building, next_cycle) in enumerate(
        ledger_targets, start=1
    ):
        versions = by_facility[facility_id]
        valid_times = sorted(
            datetime.fromisoformat(ticket["reported_at"])
            for ticket in tickets
            if ticket.get("facility_id") == facility_id
            and isinstance(ticket.get("reported_at"), str)
            and ticket.get("reported_at", "").strip()
            and ticket.get("reported_at")[0].isdigit()
        )
        latest = max(versions, key=lambda row: row["effective_from"])
        latest_from = datetime.fromisoformat(latest["effective_from"])
        split_at = _split_time_between_reports(
            tickets, by_facility, facility_id
        )
        if split_at is not None:
            event_at = split_at
        else:
            candidates = [value for value in valid_times if value > latest_from]
            if candidates:
                event_at = candidates[len(candidates) // 2]
            else:
                event_at = latest_from + timedelta(days=30)
            event_at = event_at.replace(minute=0, second=0, microsecond=0)
        if event_at <= latest_from:
            event_at = latest_from + timedelta(hours=1)

        old_building = latest["building_id"]
        old_letter = old_building.split("-")[-1]
        old_room = latest["room_no"]
        if move_building:
            new_building = BUILDINGS[index % len(BUILDINGS)][0]
            new_letter = new_building.split("-")[-1]
            room_suffix = old_room.split("-")[-1]
            new_room = f"{new_letter}-{room_suffix}"
        else:
            new_building = old_building
            new_room = old_room
        new_version_number = int(latest["version"]) + 1
        new_version = {
            "version": new_version_number,
            "effective_from": format_timestamp(event_at),
            "effective_to": None,
            "building_id": new_building,
            "room_no": new_room,
            "facility_type": latest["facility_type"],
            "maintenance_cycle_days": next_cycle,
            "maintenance_records": _maintenance_records(
                rng,
                facility_id,
                new_version_number,
                event_at,
                datetime(2025, 10, 1),
                2,
            ),
        }
        events.append(
            {
                "event_id": f"EVT-LEDGER-{index:04d}",
                "kind": "ledger_version",
                "effective_at": format_timestamp(event_at),
                "facility_id": facility_id,
                "old_building_id": old_building,
                "new_version": new_version,
            }
        )

    events.sort(key=lambda event: (event["effective_at"], event["event_id"]))
    return events


def _state_payload(
    seed: int,
    revision: int,
    input_digest: str,
    batch_size: int,
    applied_event_ids: list[str],
    samples: list[dict[str, Any]],
    errors: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "seed": seed,
        "revision": revision,
        "input_digest": input_digest,
        "batch_size": batch_size,
        "applied_event_ids": applied_event_ids,
        "samples": samples,
        "errors": errors,
    }


def generate_workspace(
    root: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    batch_size: int = DEFAULT_BATCH_SIZE,
    force: bool = False,
) -> dict[str, Any]:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    paths = PipelinePaths.from_root(root)
    if paths.root.exists() and any(paths.root.iterdir()):
        replaceable = False
        if paths.manifest.exists():
            try:
                marker = read_json(paths.manifest)
                replaceable = (
                    marker.get("generator") == "deterministic-property-repair-v1"
                )
            except (OSError, ValueError):
                replaceable = False
        if force or replaceable:
            shutil.rmtree(paths.root)
        else:
            raise FileExistsError(
                f"{paths.root} is not empty and is not a generated pipeline; "
                "pass --force to replace it"
            )
    paths.prepare()

    rng = random.Random(seed)
    ledger = _make_facility_ledger(rng)
    tickets = _make_tickets(rng, ledger)
    initial = build_full_samples(tickets, ledger)
    events = _make_events(rng, tickets, ledger, initial["samples"])

    write_jsonl(paths.tickets, tickets)
    write_jsonl(paths.ledger, ledger)
    write_jsonl(paths.events, events)
    input_digest = digest_named_files(
        [
            ("tickets.jsonl", paths.tickets),
            ("ledger.jsonl", paths.ledger),
            ("events.jsonl", paths.events),
        ]
    )
    facility_count = len({row["facility_id"] for row in ledger})
    stats = build_batch_stats(initial["samples"], batch_size, facility_count)
    state = _state_payload(
        seed,
        0,
        input_digest,
        batch_size,
        [],
        initial["samples"],
        initial["errors"],
    )
    manifest = {
        "schema_version": 1,
        "generator": "deterministic-property-repair-v1",
        "seed": seed,
        "input_digest": input_digest,
        "ticket_count": len(tickets),
        "facility_count": facility_count,
        "ledger_version_count": len(ledger),
        "event_count": len(events),
        "event_ids": [event["event_id"] for event in events],
        "files": {
            "tickets": "tickets.jsonl",
            "ledger": "ledger.jsonl",
            "events": "events.jsonl",
        },
    }
    report = {
        "schema_version": 1,
        "kind": "generation",
        "seed": seed,
        "revision": 0,
        "input_digest": input_digest,
        "ticket_count": len(tickets),
        "ledger_version_count": len(ledger),
        "facility_count": facility_count,
        "event_count": len(events),
        "sample_count": len(initial["samples"]),
        "error_count": len(initial["errors"]),
        "errors": initial["errors"],
        "batch_size": batch_size,
        "batches": stats,
        "sort_rule": SORT_RULE,
        "hash_schema": HASH_SCHEMA,
        "winner_rule": WINNER_RULE,
        "event_ids": [event["event_id"] for event in events],
    }

    write_json(paths.manifest, manifest)
    write_jsonl(paths.revision_batch(0), initial["samples"])
    write_jsonl(paths.latest_batch, initial["samples"])
    write_jsonl(
        paths.traceability,
        traceability_rows(
            initial["samples"],
            batch_size,
            revision=0,
            applied_event_ids=[],
        ),
    )
    write_json(paths.revision_state(0), state)
    write_json(paths.initial_state, state)
    write_json(paths.current_state, state)
    write_json(paths.generation_report, report)
    return {
        "root": str(paths.root),
        "revision": 0,
        "seed": seed,
        "sample_count": len(initial["samples"]),
        "error_count": len(initial["errors"]),
        "event_count": len(events),
        "sample_ids": [sample["sample_id"] for sample in initial["samples"]],
    }
