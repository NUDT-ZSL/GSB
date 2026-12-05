"""按并行组与设备两个维度做瓶颈判定、排序与证据挂载。"""

from collections import defaultdict
from statistics import median

from .models import (
    BOTTLENECK_COMM_SPIKE,
    BOTTLENECK_COMPUTE_TAIL,
    BOTTLENECK_HOTSPOT,
    BOTTLENECK_IDLE_WAIT,
    BOTTLENECK_QUOTA_CONTENTION,
    BOTTLENECK_QUOTA_OVER,
    COMM_SPIKE_RATIO_THRESHOLD,
    IDLE_RATIO_THRESHOLD,
    TAIL_RATIO_THRESHOLD,
    DeviceStep,
    Event,
    rounded,
)

TYPE_PRIORITY = (
    BOTTLENECK_COMPUTE_TAIL,
    BOTTLENECK_COMM_SPIKE,
    BOTTLENECK_IDLE_WAIT,
)


def _step_number(step_id: str) -> int:
    head = step_id.rsplit("-", 1)[-1]
    return int(head) if head.isdigit() else 0


def _ratios(compute: float, comm: float, idle: float, total: float) -> dict:
    if total <= 0:
        return {"compute_ratio": 0.0, "comm_ratio": 0.0, "idle_ratio": 0.0}
    return {
        "compute_ratio": rounded(compute / total),
        "comm_ratio": rounded(comm / total),
        "idle_ratio": rounded(idle / total),
    }


def flag_device_steps(
    breakdowns: list[DeviceStep],
) -> tuple[dict[str, dict], list[dict]]:
    """逐设备逐训练步判定拖尾、通信突增与空等。

    拖尾与突增的基线取同并行组同训练步所有有效设备的中位数，
    达到中位数的固定倍数即标记；空等按空等占比阈值标记。
    """
    grouped: dict[tuple[str, str], list[DeviceStep]] = defaultdict(list)
    for item in breakdowns:
        if item.valid:
            grouped[(item.group_id, item.step_id)].append(item)

    medians: dict[tuple[str, str], tuple[float, float]] = {}
    for key, items in grouped.items():
        medians[key] = (
            median(item.compute_sec for item in items),
            median(item.comm_sec for item in items),
        )

    flags: dict[str, dict] = {}
    flag_records: list[dict] = []
    for item in breakdowns:
        if not item.valid:
            continue
        key = (item.group_id, item.step_id)
        compute_median, comm_median = medians[key]
        step_flags: list[str] = []

        if (
            compute_median > 0
            and item.compute_sec >= TAIL_RATIO_THRESHOLD * compute_median
        ):
            step_flags.append(BOTTLENECK_COMPUTE_TAIL)
        if (
            comm_median > 0
            and item.comm_sec >= COMM_SPIKE_RATIO_THRESHOLD * comm_median
        ):
            step_flags.append(BOTTLENECK_COMM_SPIKE)
        if (
            item.total_sec > 0
            and item.idle_sec / item.total_sec >= IDLE_RATIO_THRESHOLD
        ):
            step_flags.append(BOTTLENECK_IDLE_WAIT)

        if not step_flags:
            continue

        record = {
            "step_id": item.step_id,
            "group_id": item.group_id,
            "device_id": item.device_id,
            "flags": step_flags,
            "compute_sec": rounded(item.compute_sec),
            "comm_sec": rounded(item.comm_sec),
            "idle_sec": rounded(item.idle_sec),
            "total_sec": rounded(item.total_sec),
            "baseline_compute_sec": rounded(compute_median),
            "baseline_comm_sec": rounded(comm_median),
            "evidence_events": [dict(row) for row in item.evidence],
        }
        flag_records.append(record)
        entry = flags.setdefault(
            item.device_id,
            {"group_id": item.group_id, "records": []},
        )
        entry["records"].append(record)

    flag_records.sort(
        key=lambda record: (
            record["device_id"],
            _step_number(record["step_id"]),
        )
    )
    return flags, flag_records


def build_hotspot_windows(
    flag_records: list[dict],
    index: dict[tuple[str, str], list[Event]],
) -> tuple[list[dict], dict[str, list[str]]]:
    """把存在通信突增设备的训练步合并为通信热点窗。"""
    spike_steps: dict[str, set[str]] = defaultdict(set)
    spike_detail: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in flag_records:
        if BOTTLENECK_COMM_SPIKE not in record["flags"]:
            continue
        group_id = record["group_id"]
        step_id = record["step_id"]
        spike_steps[group_id].add(step_id)
        spike_detail[(group_id, step_id)].append(record)

    group_hotspot_steps: dict[str, list[str]] = {}
    windows: list[dict] = []
    for group_id in sorted(spike_steps):
        ordered = sorted(spike_steps[group_id], key=_step_number)
        group_hotspot_steps[group_id] = ordered
        run: list[str] = []
        for step_id in ordered:
            if run and _step_number(step_id) != _step_number(run[-1]) + 1:
                windows.append(
                    _window_payload(group_id, run, spike_detail, index)
                )
                run = []
            run.append(step_id)
        if run:
            windows.append(
                _window_payload(group_id, run, spike_detail, index)
            )
    return windows, group_hotspot_steps


def _window_payload(
    group_id: str,
    run: list[str],
    spike_detail: dict[tuple[str, str], list[dict]],
    index: dict[tuple[str, str], list[Event]],
) -> dict:
    evidence: list[dict] = []
    for step_id in run:
        comm_events = [
            event.to_dict()
            for event in index[(group_id, step_id)]
            if event.event_type == "communication"
        ]
        evidence.append(
            {
                "step_id": step_id,
                "spiked_devices": sorted(
                    record["device_id"]
                    for record in spike_detail[(group_id, step_id)]
                ),
                "comm_events": comm_events,
            }
        )
    return {
        "group_id": group_id,
        "window_start_step": run[0],
        "window_end_step": run[-1],
        "step_ids": list(run),
        "evidence": evidence,
    }


def build_device_ranking(flags: dict[str, dict]) -> list[dict]:
    """设备维度瓶颈排序，同分按设备标识字典序。"""
    ranking: list[dict] = []
    for device_id, entry in flags.items():
        records = entry["records"]
        flag_counts = {flag_type: 0 for flag_type in TYPE_PRIORITY}
        compute = comm = idle = total = 0.0
        for record in records:
            for flag_type in record["flags"]:
                flag_counts[flag_type] += 1
            compute += record["compute_sec"]
            comm += record["comm_sec"]
            idle += record["idle_sec"]
            total += record["total_sec"]
        dominant = min(
            (flag_type for flag_type in TYPE_PRIORITY if flag_counts[flag_type]),
            key=lambda flag_type: TYPE_PRIORITY.index(flag_type),
        )
        ranking.append(
            {
                "scope": "device",
                "object_id": device_id,
                "group_id": entry["group_id"],
                "bottleneck_type": dominant,
                "score": len(records),
                "flag_counts": flag_counts,
                "ratios": _ratios(compute, comm, idle, total),
                "evidence": [
                    {
                        "step_id": record["step_id"],
                        "device_id": device_id,
                        "flags": list(record["flags"]),
                        "evidence_events": [
                            dict(row) for row in record["evidence_events"]
                        ],
                    }
                    for record in records
                ],
            }
        )
    ranking.sort(key=lambda item: (-item["score"], item["object_id"]))
    for rank, item in enumerate(ranking, start=1):
        item["rank"] = rank
    return ranking


GROUP_FLAG_ORDER = (
    BOTTLENECK_HOTSPOT,
    BOTTLENECK_QUOTA_OVER,
    BOTTLENECK_QUOTA_CONTENTION,
)


def build_group_ranking(
    breakdowns: list[DeviceStep],
    group_flags: dict[str, dict],
    hotspot_windows: list[dict],
) -> list[dict]:
    """并行组维度瓶颈排序，同分按并行组标识字典序。"""
    totals: dict[str, dict[str, float]] = defaultdict(
        lambda: {"compute": 0.0, "comm": 0.0, "idle": 0.0, "total": 0.0}
    )
    for item in breakdowns:
        if not item.valid:
            continue
        bucket = totals[item.group_id]
        bucket["compute"] += item.compute_sec
        bucket["comm"] += item.comm_sec
        bucket["idle"] += item.idle_sec
        bucket["total"] += item.total_sec

    window_by_group: dict[str, list[dict]] = defaultdict(list)
    for window in hotspot_windows:
        window_by_group[window["group_id"]].append(window)

    ranking: list[dict] = []
    for group_id, entry in group_flags.items():
        bucket = totals.get(
            group_id,
            {"compute": 0.0, "comm": 0.0, "idle": 0.0, "total": 0.0},
        )
        flag_counts = dict(entry["flag_counts"])
        active = [
            (flag_type, count)
            for flag_type, count in flag_counts.items()
            if count > 0
        ]
        active.sort(
            key=lambda pair: (
                -pair[1],
                GROUP_FLAG_ORDER.index(pair[0]),
            )
        )
        dominant = active[0][0]
        ranking.append(
            {
                "scope": "group",
                "object_id": group_id,
                "group_id": group_id,
                "bottleneck_type": dominant,
                "score": sum(flag_counts.values()),
                "flag_counts": flag_counts,
                "ratios": _ratios(
                    bucket["compute"],
                    bucket["comm"],
                    bucket["idle"],
                    bucket["total"],
                ),
                "evidence": [
                    {
                        "hotspot_windows": [
                            dict(window)
                            for window in window_by_group.get(group_id, [])
                        ]
                    }
                ],
            }
        )
    ranking.sort(key=lambda item: (-item["score"], item["object_id"]))
    for rank, item in enumerate(ranking, start=1):
        item["rank"] = rank
    return ranking


def initial_group_flags(
    hotspot_steps: dict[str, list[str]],
) -> dict[str, dict]:
    """由通信热点初始化并行组标记，配额标记随后并入。"""
    group_flags: dict[str, dict] = {}
    for group_id, steps in hotspot_steps.items():
        group_flags[group_id] = {
            "flag_counts": {
                BOTTLENECK_HOTSPOT: len(steps),
                BOTTLENECK_QUOTA_CONTENTION: 0,
                BOTTLENECK_QUOTA_OVER: 0,
            }
        }
    return group_flags
