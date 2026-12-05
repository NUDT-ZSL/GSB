"""解析事件流、配额声明与设备规格台账，并建立训练步索引。"""

import json
from collections import defaultdict
from pathlib import Path

from .models import Contradiction, DeviceSpec, Event, Quota


def _read_jsonl(path: str | Path) -> list[dict]:
    rows: list[dict] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            row["_line_number"] = line_number
            rows.append(row)
    return rows


def parse_events(path: str | Path) -> list[Event]:
    """读取事件流 JSONL，保留文件行号作为原始证据。"""
    events = [
        Event.from_row(row, raw_index=row["_line_number"])
        for row in _read_jsonl(path)
    ]
    if not events:
        raise ValueError(f"事件流为空：{path}")
    return events


def parse_quotas(path: str | Path) -> dict[str, Quota]:
    """读取配额声明，按并行组标识索引。"""
    quotas: dict[str, Quota] = {}
    for row in _read_jsonl(path):
        quota = Quota.from_row(row)
        quotas[quota.group_id] = quota
    if not quotas:
        raise ValueError(f"配额声明为空：{path}")
    return quotas


def parse_device_specs(path: str | Path) -> dict[str, DeviceSpec]:
    """读取设备规格台账，按设备标识索引。"""
    specs: dict[str, DeviceSpec] = {}
    for row in _read_jsonl(path):
        spec = DeviceSpec.from_row(row)
        specs[spec.device_id] = spec
    return specs


def build_step_index(
    events: list[Event],
) -> tuple[
    dict[tuple[str, str], list[Event]],
    dict[str, set[str]],
    dict[str, set[str]],
]:
    """以 (并行组, 训练步) 为键建立索引，并记录组与设备集合。"""
    index: dict[tuple[str, str], list[Event]] = defaultdict(list)
    groups: dict[str, set[str]] = defaultdict(set)
    group_devices: dict[str, set[str]] = defaultdict(set)
    for event in events:
        key = (event.group_id, event.step_id)
        index[key].append(event)
        groups[event.group_id].add(event.step_id)
        group_devices[event.group_id].add(event.device_id)
    for events_in_step in index.values():
        events_in_step.sort(key=lambda item: (item.start, item.event_id))
    return index, groups, group_devices


def validate_events(
    index: dict[tuple[str, str], list[Event]],
) -> list[Contradiction]:
    """校验同一设备同一训练步的区间约束。

    校验项：
    1. 区间起止合法（end 不早于 start）；
    2. 同设备同训练步的区间两两不重叠（端点相接允许）；
    3. 通信区间起始不早于同设备同训练步的计算区间起始。
    """
    contradictions: list[Contradiction] = []
    for (group_id, step_id), step_events in sorted(index.items()):
        by_device: dict[str, list[Event]] = defaultdict(list)
        for event in step_events:
            by_device[event.device_id].append(event)

        for device_id in sorted(by_device):
            device_events = sorted(
                by_device[device_id], key=lambda item: (item.start, item.event_id)
            )
            evidence_base = [event.to_dict() for event in device_events]

            for event in device_events:
                if event.end < event.start:
                    contradictions.append(
                        Contradiction(
                            code="negative_interval",
                            message="区间结束时刻早于开始时刻",
                            step_id=step_id,
                            group_id=group_id,
                            device_id=device_id,
                            event_ids=[event.event_id],
                            evidence=[event.to_dict()],
                        )
                    )

            for earlier, later in zip(device_events, device_events[1:]):
                if later.start < earlier.end:
                    contradictions.append(
                        Contradiction(
                            code="overlapping_intervals",
                            message="同一设备同一训练步的区间发生重叠",
                            step_id=step_id,
                            group_id=group_id,
                            device_id=device_id,
                            event_ids=[earlier.event_id, later.event_id],
                            evidence=[earlier.to_dict(), later.to_dict()],
                        )
                    )

            compute_starts = [
                event.start
                for event in device_events
                if event.event_type == "compute"
            ]
            if compute_starts:
                first_compute_start = min(compute_starts)
                for event in device_events:
                    if (
                        event.event_type == "communication"
                        and event.start < first_compute_start
                    ):
                        contradictions.append(
                            Contradiction(
                                code="comm_before_compute",
                                message="通信起始早于所属计算区间起始",
                                step_id=step_id,
                                group_id=group_id,
                                device_id=device_id,
                                event_ids=[event.event_id],
                                evidence=[event.to_dict()],
                            )
                        )
    return contradictions
