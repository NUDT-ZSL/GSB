"""采样下采样、窗口对齐、阶段-资源整型账目与守恒校验。"""

from __future__ import annotations

from collections import defaultdict

from .common import (
    RESOURCE_TYPES,
    AlignParams,
    BusinessError,
    E_DOWNSAMPLE_INVALID,
    E_WINDOW_INVALID,
    Sample,
    Stage,
    byte_key,
    is_plain_int,
)


def validate_params(params: AlignParams) -> None:
    if not is_plain_int(params.window_width) or params.window_width <= 0:
        raise BusinessError(E_WINDOW_INVALID, f"对齐窗口宽度必须为正整数，实际为 {params.window_width!r}")
    if not is_plain_int(params.downsample_step) or params.downsample_step <= 0:
        raise BusinessError(E_DOWNSAMPLE_INVALID, f"下采样步长必须为正整数，实际为 {params.downsample_step!r}")


def downsample(samples: list[Sample], step: int) -> list[Sample]:
    """按步长保留采样：序列按逻辑时刻排序后保留序号能被步长整除的采样点。

    步长为 1 时原样返回（排序后的副本）。缺口本就不在序列中，无需特殊处理。
    """
    if step <= 0:
        raise BusinessError(E_DOWNSAMPLE_INVALID, f"下采样步长必须为正整数，实际为 {step!r}")
    ordered = sorted(samples, key=lambda sample: (sample.t, byte_key(sample.node_id)))
    if step == 1:
        return ordered
    return [sample for index, sample in enumerate(ordered) if index % step == 0]


def _window_index(timestamp: int, width: int, origin: int) -> int:
    return (timestamp - origin) // width


def _window_bounds(index: int, width: int, origin: int) -> tuple[int, int]:
    start = origin + index * width
    return start, start + width


def _attributed_stage(stages_on_node: list[Stage], timestamp: int) -> Stage | None:
    """采样点 t 落在 [start, end) 内才计入；同刻多阶段按阶段标识字节序定序。

    因此同一节点同一时刻的采样最多计入一个阶段。
    """
    owners = [
        stage
        for stage in stages_on_node
        if stage.is_valid_interval and stage.start <= timestamp < stage.end
    ]
    if not owners:
        return None
    owners.sort(key=lambda stage: (byte_key(stage.stage_id), byte_key(stage.job_id)))
    return owners[0]


def _empty_node_account(node_id: str, params: AlignParams, stage_keys: list[str]) -> dict:
    zero = {resource: 0 for resource in RESOURCE_TYPES}
    return {
        "node_id": node_id,
        "params": {"window_width": params.window_width, "downsample_step": params.downsample_step},
        "sample_total": 0,
        "expected_slot_total": 0,
        "gap_slot_total": 0,
        "idle_sample_total": 0,
        "missing_sample_total": 0,
        "node_totals": dict(zero),
        "missing_values": dict(zero),
        "idle_values": dict(zero),
        "missing_windows": [],
        "windows": [],
        "stage_accounts": [
            {
                "node_id": node_id,
                "stage_key": key,
                "job_id": key.split("/", 1)[0],
                "stage_id": key.split("/", 1)[1],
                "values": dict(zero),
            }
            for key in stage_keys
        ],
        "stage_sums": {key: dict(zero) for key in stage_keys},
        "identity_checks": [
            {
                "node_id": node_id,
                "resource": resource,
                "attributed_value": 0,
                "missing_value": 0,
                "idle_value": 0,
                "sample_total_value": 0,
                "balanced": True,
            }
            for resource in RESOURCE_TYPES
        ],
        "value_balanced": True,
        "count_balanced": True,
        "time_origin": None,
        "time_last": None,
    }


def align_node(
    node_id: str,
    samples: list[Sample],
    stages: list[Stage],
    params: AlignParams,
    time_range: tuple[int, int] | None = None,
) -> dict:
    """对单个节点执行窗口对齐并生成阶段-资源账目。

    网格取节点有效阶段时间跨度 [origin, horizon)；time_range 给定时进一步裁剪。
    每个期望槽位分三类：
    - 采样缺口：期望槽位上没有采样点，计入缺失窗（不计任何阶段）；
    - 阶段归属：有采样且落在某阶段区间内，按字节序归属唯一阶段；
    - 阶段外空闲：有采样但不落在任何阶段内，单列 idle，不计阶段。
    """
    validate_params(params)
    width = params.window_width
    picked = downsample([s for s in samples if s.node_id == node_id], params.downsample_step)

    stages_on_node = [stage for stage in stages if stage.node_id == node_id and stage.is_valid_interval]
    stage_keys = sorted({stage.key for stage in stages if stage.node_id == node_id}, key=byte_key)
    if not stages_on_node:
        return _empty_node_account(node_id, params, stage_keys)

    origin = min(stage.start for stage in stages_on_node)
    horizon = max(stage.end for stage in stages_on_node)
    if time_range is not None:
        lo, hi = time_range
        origin = max(origin, lo)
        horizon = min(horizon, hi)
    if horizon <= origin:
        return _empty_node_account(node_id, params, stage_keys)

    observed = {sample.t: sample for sample in picked if origin <= sample.t < horizon}

    stage_sums: dict[str, dict[str, int]] = {
        key: {resource: 0 for resource in RESOURCE_TYPES} for key in stage_keys
    }
    node_totals = {resource: 0 for resource in RESOURCE_TYPES}
    missing_values = {resource: 0 for resource in RESOURCE_TYPES}
    idle_values = {resource: 0 for resource in RESOURCE_TYPES}
    missing_windows: list[dict] = []
    window_rows: list[dict] = []
    sample_total = 0
    gap_slot_total = 0
    idle_sample_total = 0

    first_index = _window_index(origin, width, origin)
    last_index = _window_index(horizon - 1, width, origin)

    for win_index in range(first_index, last_index + 1):
        win_start, win_end = _window_bounds(win_index, width, origin)
        clip_start = max(win_start, origin)
        clip_end = min(win_end, horizon)
        win_owner_sums: dict[str, dict[str, int]] = defaultdict(
            lambda: {resource: 0 for resource in RESOURCE_TYPES}
        )
        win_owner_counts: dict[str, int] = defaultdict(int)
        win_missing = {resource: 0 for resource in RESOURCE_TYPES}
        win_idle = {resource: 0 for resource in RESOURCE_TYPES}
        win_gap_slots: list[int] = []
        win_idle_slots: list[int] = []
        win_sample_count = 0
        win_gap_count = 0
        win_idle_count = 0

        for timestamp in range(clip_start, clip_end):
            sample = observed.get(timestamp)
            if sample is None:
                # 采样缺口：无值可累加，只记缺失槽位
                win_gap_slots.append(timestamp)
                win_gap_count += 1
                gap_slot_total += 1
                continue

            win_sample_count += 1
            sample_total += 1
            for resource in RESOURCE_TYPES:
                value = sample.values.get(resource, 0)
                node_totals[resource] += value
            owner = _attributed_stage(stages_on_node, timestamp)
            if owner is None:
                win_idle_slots.append(timestamp)
                win_idle_count += 1
                idle_sample_total += 1
                for resource in RESOURCE_TYPES:
                    value = sample.values.get(resource, 0)
                    win_idle[resource] += value
                    idle_values[resource] += value
            else:
                win_owner_counts[owner.key] += 1
                for resource in RESOURCE_TYPES:
                    value = sample.values.get(resource, 0)
                    win_owner_sums[owner.key][resource] += value
                    stage_sums[owner.key][resource] += value

        if win_gap_count:
            missing_windows.append(
                {
                    "node_id": node_id,
                    "window_index": win_index,
                    "window_start": win_start,
                    "window_end": win_end,
                    "gap_slots": win_gap_slots,
                    "missing_sample_count": win_gap_count,
                    "missing_values": dict(win_missing),
                }
            )

        owners_payload = [
            {
                "stage_key": key,
                "values": dict(win_owner_sums[key]),
                "sample_count": win_owner_counts[key],
            }
            for key in sorted(win_owner_sums, key=byte_key)
        ]
        window_rows.append(
            {
                "node_id": node_id,
                "window_index": win_index,
                "window_start": win_start,
                "window_end": win_end,
                "expected_slot_count": clip_end - clip_start,
                "sample_count": win_sample_count,
                "gap_slot_count": win_gap_count,
                "idle_sample_count": win_idle_count,
                "idle_slots": win_idle_slots,
                "idle_values": dict(win_idle),
                "stage_values": owners_payload,
            }
        )

    missing_sample_total = gap_slot_total
    accounts = [
        {
            "node_id": node_id,
            "stage_key": key,
            "job_id": key.split("/", 1)[0],
            "stage_id": key.split("/", 1)[1],
            "values": dict(stage_sums[key]),
        }
        for key in stage_keys
        if any(stage_sums[key][resource] != 0 for resource in RESOURCE_TYPES)
    ]
    accounts.sort(key=lambda row: byte_key(row["stage_key"]))

    identity_checks = []
    balanced = True
    for resource in RESOURCE_TYPES:
        attributed = sum(stage_sums[key][resource] for key in stage_keys)
        total = node_totals[resource]
        ok = attributed + idle_values[resource] == total and missing_values[resource] == 0
        balanced = balanced and ok
        identity_checks.append(
            {
                "node_id": node_id,
                "resource": resource,
                "attributed_value": attributed,
                "missing_value": missing_values[resource],
                "idle_value": idle_values[resource],
                "sample_total_value": total,
                "balanced": ok,
            }
        )
    expected_slot_total = horizon - origin
    count_balanced = (
        sample_total + gap_slot_total == expected_slot_total
        and sum(row["sample_count"] for row in window_rows) == sample_total
    )

    return {
        "node_id": node_id,
        "params": {"window_width": width, "downsample_step": params.downsample_step},
        "sample_total": sample_total,
        "expected_slot_total": expected_slot_total,
        "gap_slot_total": gap_slot_total,
        "idle_sample_total": idle_sample_total,
        "missing_sample_total": missing_sample_total,
        "node_totals": node_totals,
        "missing_values": missing_values,
        "idle_values": idle_values,
        "missing_windows": missing_windows,
        "windows": window_rows,
        "stage_accounts": accounts,
        "stage_sums": stage_sums,
        "identity_checks": identity_checks,
        "value_balanced": balanced,
        "count_balanced": count_balanced,
        "time_origin": origin,
        "time_last": horizon - 1,
    }


def align_all(samples: list[Sample], stages: list[Stage], params: AlignParams,
              node_ids: list[str], time_ranges: dict[str, tuple[int, int]] | None = None) -> dict:
    validate_params(params)
    time_ranges = time_ranges or {}
    node_accounts = {}
    for node_id in sorted(node_ids, key=byte_key):
        node_accounts[node_id] = align_node(
            node_id, samples, stages, params, time_ranges.get(node_id)
        )
    return node_accounts
