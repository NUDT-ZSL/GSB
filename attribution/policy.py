"""配额阈值判定、通信热点归集与带证据的处置建议生成。"""

from .models import (
    ACTION_COMM_OPT,
    ACTION_PREEMPT,
    ACTION_SCALE_DOWN,
    BOTTLENECK_COMM_SPIKE,
    BOTTLENECK_COMPUTE_TAIL,
    BOTTLENECK_HOTSPOT,
    BOTTLENECK_QUOTA_CONTENTION,
    BOTTLENECK_QUOTA_OVER,
    LIMIT_EXACT,
    LIMIT_OVER,
    DeviceSpec,
    Quota,
)

GROUP_FLAG_ORDER = (
    BOTTLENECK_HOTSPOT,
    BOTTLENECK_QUOTA_OVER,
    BOTTLENECK_QUOTA_CONTENTION,
)


def evaluate_quotas(
    quotas: dict[str, Quota],
    group_device_counts: dict[str, set[str]],
    group_flags: dict[str, dict],
) -> list[dict]:
    """输出配额超限/临界清单，区分恰好等于阈值与超过阈值。"""
    violations: list[dict] = []
    for group_id in sorted(quotas):
        quota = quotas[group_id]
        used = len(group_device_counts.get(group_id, set()))
        if quota.device_quota < quota.quota_threshold:
            continue

        if quota.device_quota == quota.quota_threshold:
            status = LIMIT_EXACT
            flag_type = BOTTLENECK_QUOTA_CONTENTION
            message = "配额恰好等于阈值，存在配额争用风险"
            action = ACTION_PREEMPT
            target_quota = quota.quota_threshold - 1
        else:
            status = LIMIT_OVER
            flag_type = BOTTLENECK_QUOTA_OVER
            message = "配额超过平台阈值"
            action = ACTION_SCALE_DOWN
            target_quota = quota.quota_threshold

        entry = group_flags.setdefault(
            group_id,
            {
                "flag_counts": {
                    BOTTLENECK_HOTSPOT: 0,
                    BOTTLENECK_QUOTA_CONTENTION: 0,
                    BOTTLENECK_QUOTA_OVER: 0,
                }
            },
        )
        entry["flag_counts"][flag_type] = 1

        violations.append(
            {
                "group_id": group_id,
                "status": status,
                "device_quota": quota.device_quota,
                "quota_threshold": quota.quota_threshold,
                "devices_in_use": used,
                "recommended_action": action,
                "target_device_quota": target_quota,
                "message": message,
                "evidence": [quota.to_dict()],
            }
        )
    return violations


def dominant_group_type(flag_counts: dict[str, int]) -> str:
    """并行组主瓶颈：先取出现次数最多，同分按固定优先级。"""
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
    return active[0][0]


def build_suggestions(
    device_ranking: list[dict],
    group_ranking: list[dict],
    quota_violations: list[dict],
    hotspot_windows: list[dict],
    specs: dict[str, DeviceSpec],
) -> list[dict]:
    """为每个被标记瓶颈对象生成恰好一条建议，不新增未标记对象。"""
    suggestions: list[dict] = []

    quota_by_group = {
        item["group_id"]: item for item in quota_violations
    }
    hotspot_by_group: dict[str, dict] = {}
    for window in hotspot_windows:
        hotspot_by_group.setdefault(window["group_id"], window)

    for entry in device_ranking:
        bottleneck = entry["bottleneck_type"]
        if bottleneck == BOTTLENECK_COMPUTE_TAIL:
            action = ACTION_PREEMPT
            reason = "设备计算拖尾，优先抢占并重调度慢设备上的训练副本"
        elif bottleneck == BOTTLENECK_COMM_SPIKE:
            action = ACTION_COMM_OPT
            reason = "设备通信突增，启用梯度聚合或调整通信与计算重叠"
        else:
            action = ACTION_PREEMPT
            reason = "设备空等占比过高，抢占闲置资源以压缩配额占用"
        suggestions.append(
            {
                "scope": "device",
                "object_id": entry["object_id"],
                "group_id": entry["group_id"],
                "action": action,
                "bottleneck_type": bottleneck,
                "reason": reason,
                "device_spec": (
                    specs[entry["object_id"]].to_dict()
                    if entry["object_id"] in specs
                    else None
                ),
                "evidence": [
                    {
                        "step_id": item["step_id"],
                        "device_id": entry["object_id"],
                        "flags": list(item["flags"]),
                        "evidence_events": [
                            dict(row) for row in item["evidence_events"]
                        ],
                    }
                    for item in entry["evidence"]
                ],
            }
        )

    for entry in group_ranking:
        group_id = entry["object_id"]
        quota_item = quota_by_group.get(group_id)
        if quota_item is not None:
            action = quota_item["recommended_action"]
            reason = quota_item["message"]
        elif entry["bottleneck_type"] == BOTTLENECK_HOTSPOT:
            action = ACTION_COMM_OPT
            reason = "并行组出现连续通信热点窗，优先做通信拓扑优化"
        else:
            action = ACTION_COMM_OPT
            reason = "并行组通信等待偏高，建议先做通信优化再评估配额"

        window = hotspot_by_group.get(group_id)
        evidence: list[dict] = []
        if window is not None:
            evidence.append(
                {
                    "hotspot_window": dict(window),
                }
            )
        if quota_item is not None:
            evidence.append(
                {
                    "quota": dict(quota_item["evidence"][0]),
                    "status": quota_item["status"],
                }
            )
        suggestions.append(
            {
                "scope": "group",
                "object_id": group_id,
                "group_id": group_id,
                "action": action,
                "bottleneck_type": entry["bottleneck_type"],
                "reason": reason,
                "target_device_quota": (
                    quota_item["target_device_quota"]
                    if quota_item is not None
                    else None
                ),
                "evidence": evidence,
            }
        )

    suggestions.sort(
        key=lambda item: (
            0 if item["scope"] == "device" else 1,
            item["object_id"],
        )
    )
    for index, item in enumerate(suggestions, start=1):
        item["suggestion_id"] = f"SUG-{index:04d}"
    return suggestions
