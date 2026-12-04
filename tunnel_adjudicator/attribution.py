"""尾请求归因、超时主导判定与容量调整建议。"""

from collections import defaultdict

from .percentile import select_tail

SEGMENT_KEYS = ("queue_ms", "exec_ms", "dependency_ms")
SEGMENT_NAMES = {
    "queue_ms": "queue",
    "exec_ms": "exec",
    "dependency_ms": "dependency",
}


def _round(value, digits=6):
    return round(float(value), digits)


def window_tail_attribution(decomposed, window_index, tail_percentile):
    """对单个窗口计算全局尾请求集合及接口/资源双维度归因。"""
    in_window = [item for item in decomposed if item.window_index == window_index]
    serializable = [item.to_dict() for item in in_window]
    tail = select_tail(serializable, tail_percentile)
    tail_ids = set(tail["tail_request_ids"])
    tail_items = [item for item in in_window if item.request_id in tail_ids]

    interface_table = _interface_dimension(in_window, tail_items)
    resource_table = _resource_dimension(in_window, tail_items)
    return {
        "window_index": window_index,
        "window_start_ms": in_window[0].window_start_ms if in_window else None,
        "window_end_ms": in_window[0].window_end_ms if in_window else None,
        "sample_count": len(in_window),
        "tail_selection": tail,
        "interface_dimension": interface_table,
        "resource_dimension": resource_table,
        "dominant_interface": interface_table[0]["group"] if interface_table else None,
        "dominant_resource": resource_table[0]["group"] if resource_table else None,
    }


def _mean(items, key):
    if not items:
        return 0.0
    return _round(sum(getattr(item, key) for item in items) / len(items))


def _interface_dimension(in_window, tail_items):
    groups_all = defaultdict(list)
    groups_tail = defaultdict(list)
    for item in in_window:
        groups_all[item.interface].append(item)
    for item in tail_items:
        groups_tail[item.interface].append(item)

    total_tail_latency = sum(item.end_to_end_ms for item in tail_items)
    rows = []
    for name, members in groups_all.items():
        tail_members = groups_tail.get(name, [])
        tail_latency = sum(item.end_to_end_ms for item in tail_members)
        rows.append(_row_payload(name, members, tail_members, tail_latency, total_tail_latency))
    rows.sort(key=lambda row: (-row["tail_latency_share"], row["group"]))
    _normalize(rows, "tail_latency_share")
    return rows


def _resource_dimension(in_window, tail_items):
    groups_all = defaultdict(list)
    groups_tail = defaultdict(list)
    for item in in_window:
        for resource in item.resource_split:
            groups_all[resource].append(item)
    for item in tail_items:
        for resource in item.resource_split:
            groups_tail[resource].append(item)

    # 资源维度的尾延迟按各资源占用比例分摊，重叠毫秒在 split_dependency_resources 已等权拆分。
    weighted_tail = defaultdict(float)
    weighted_segments = defaultdict(lambda: {"queue_ms": 0.0, "exec_ms": 0.0, "dependency_ms": 0.0})
    total_weighted = 0.0
    for item in tail_items:
        allocated = item.resource_split
        dep_total = sum(allocated.values()) or 0.0
        for resource, dep_share in allocated.items():
            factor = dep_share / item.dependency_ms if item.dependency_ms else 0.0
            latency_weight = item.queue_ms * factor + item.exec_ms * factor + dep_share
            weighted_tail[resource] += latency_weight
            weighted_segments[resource]["queue_ms"] += item.queue_ms * factor
            weighted_segments[resource]["exec_ms"] += item.exec_ms * factor
            weighted_segments[resource]["dependency_ms"] += dep_share
            total_weighted += latency_weight

    rows = []
    for resource, members in groups_all.items():
        tail_members = groups_tail.get(resource, [])
        rows.append(
            _resource_row(
                resource,
                members,
                tail_members,
                weighted_tail[resource],
                total_weighted,
                weighted_segments[resource],
            )
        )
    rows.sort(key=lambda row: (-row["tail_latency_share"], row["group"]))
    _normalize(rows, "tail_latency_share")
    return rows


def _row_payload(name, members, tail_members, tail_latency, total_tail_latency):
    means = {key: _mean(members, key) for key in SEGMENT_KEYS}
    tail_means = {key: _mean(tail_members, key) for key in SEGMENT_KEYS}
    tail_segment_sum = sum(tail_means.values()) or 1.0
    return {
        "group": name,
        "request_count": len(members),
        "tail_request_count": len(tail_members),
        "tail_latency_share": _round(tail_latency / total_tail_latency) if total_tail_latency else 0.0,
        "segment_means_ms": means,
        "tail_segment_means_ms": tail_means,
        "tail_segment_shares": {
            key: _round(tail_means[key] / tail_segment_sum) for key in SEGMENT_KEYS
        },
    }


def _resource_row(resource, members, tail_members, weighted_latency, total_weighted, weighted_segments):
    means = {key: _mean(members, key) for key in SEGMENT_KEYS}
    denom = len(tail_members) or 1
    tail_means = {key: _round(weighted_segments[key] / denom) for key in SEGMENT_KEYS}
    tail_segment_sum = sum(tail_means.values()) or 1.0
    return {
        "group": resource,
        "request_count": len(members),
        "tail_request_count": len(tail_members),
        "tail_latency_share": _round(weighted_latency / total_weighted) if total_weighted else 0.0,
        "segment_means_ms": means,
        "tail_segment_means_ms": tail_means,
        "tail_segment_shares": {
            key: _round(tail_means[key] / tail_segment_sum) for key in SEGMENT_KEYS
        },
    }


def _normalize(rows, key):
    if not rows:
        return
    total = sum(row[key] for row in rows)
    if total <= 0:
        return
    for row in rows:
        row[key] = _round(row[key] / total)
    drift = _round(1.0 - sum(row[key] for row in rows))
    if rows and abs(drift) >= 1e-9:
        rows[0][key] = _round(rows[0][key] + drift)


def dominant_switches(window_reports):
    """跨窗口比较两个维度的主导分组是否切换。"""
    switches = []
    previous = None
    for report in window_reports:
        current = {
            "window_index": report["window_index"],
            "dominant_interface": report["dominant_interface"],
            "dominant_resource": report["dominant_resource"],
        }
        if previous is not None:
            switches.append(
                {
                    "from_window": previous["window_index"],
                    "to_window": current["window_index"],
                    "interface_switched": previous["dominant_interface"] != current["dominant_interface"],
                    "resource_switched": previous["dominant_resource"] != current["dominant_resource"],
                    "previous": previous,
                    "current": current,
                }
            )
        previous = current
    return switches


def attribute_timeout(request, tie_precision):
    """为单条超时请求给出唯一主导归因或并列待复核结论。"""
    shares = {
        "queue_ms": _round(request.queue_ms / request.end_to_end_ms),
        "exec_ms": _round(request.exec_ms / request.end_to_end_ms),
        "dependency_ms": _round(request.dependency_ms / request.end_to_end_ms),
    }
    ordered = sorted(SEGMENT_KEYS, key=lambda key: (-shares[key], key))
    first, second = ordered[0], ordered[1]
    gap = shares[first] - shares[second]
    needs_review = gap < tie_precision
    tied = [SEGMENT_NAMES[key] for key in SEGMENT_KEYS if abs(shares[key] - shares[first]) < tie_precision]
    dominant = "review" if needs_review else SEGMENT_NAMES[first]

    evidence = {
        "arrival_to_process": [request.arrival_ms, request.process_start_ms],
        "process_interval": [request.process_start_ms, request.process_end_ms],
        "dependency_intervals": request.dependencies,
        "queue_ms": request.queue_ms,
        "exec_ms": request.exec_ms,
        "dependency_ms": request.dependency_ms,
        "segment_shares": {SEGMENT_NAMES[key]: shares[key] for key in SEGMENT_KEYS},
        "top_two_gap": _round(gap),
        "tie_precision": tie_precision,
    }
    return {
        "request_id": request.request_id,
        "interface": request.interface,
        "window_index": request.window_index,
        "end_to_end_ms": request.end_to_end_ms,
        "queue_ms": request.queue_ms,
        "exec_ms": request.exec_ms,
        "dependency_ms": request.dependency_ms,
        "queue_share": shares["queue_ms"],
        "exec_share": shares["exec_ms"],
        "dependency_share": shares["dependency_ms"],
        "dominant": dominant,
        "tied_segments": tied,
        "needs_review": needs_review,
        "evidence": evidence,
    }


def build_recommendations(timeout_attributions, decomposed, window_count):
    """按接口×主导段汇总调整建议，证据不足的分组仅给观察结论。"""
    grouped = defaultdict(list)
    for item in timeout_attributions:
        if not item["needs_review"]:
            grouped[(item["interface"], item["dominant"])].append(item)

    interface_volumes = defaultdict(int)
    for item in decomposed:
        interface_volumes[item.interface] += 1

    recommendations = []
    for (interface, dominant), members in sorted(grouped.items()):
        total = interface_volumes[interface]
        timeout_count = len(members)
        timeout_rate = timeout_count / total if total else 0.0
        avg_gap = sum(item["evidence"]["top_two_gap"] for item in members) / timeout_count
        windows_hit = len({item["window_index"] for item in members})
        action = _action_for(dominant)
        strength, rationale = _strength(avg_gap, timeout_rate, windows_hit, window_count)
        recommendations.append(
            {
                "interface": interface,
                "attribution_group": dominant,
                "action": action,
                "evidence_strength": strength,
                "rationale": rationale,
                "quant_basis": {
                    "timeout_request_count": timeout_count,
                    "interface_request_count": total,
                    "timeout_rate": _round(timeout_rate),
                    "average_lead_gap": _round(avg_gap),
                    "windows_hit": windows_hit,
                    "example_request_ids": [item["request_id"] for item in members[:5]],
                },
                "expected_impact": _impact(interface, dominant, timeout_count, timeout_rate),
            }
        )

    review_groups = defaultdict(list)
    for item in timeout_attributions:
        if item["needs_review"]:
            review_groups[item["interface"]].append(item)
    for interface, members in sorted(review_groups.items()):
        recommendations.append(
            {
                "interface": interface,
                "attribution_group": "review",
                "action": "observe_only",
                "evidence_strength": "insufficient",
                "rationale": "主导段差距低于比较精度，证据不足以支撑配额变更",
                "quant_basis": {
                    "review_request_count": len(members),
                    "request_ids": [item["request_id"] for item in members],
                },
                "expected_impact": "保持现有阈值与并发配额，补充下一时段样本后复核",
            }
        )

    strength_rank = {"strong": 0, "medium": 1, "weak": 2, "insufficient": 3}
    recommendations.sort(
        key=lambda item: (strength_rank[item["evidence_strength"]], item["interface"], item["attribution_group"])
    )
    return recommendations


def _action_for(dominant):
    if dominant == "queue":
        return "lower_rate_limit_or_raise_concurrency"
    if dominant == "dependency":
        return "raise_dependency_concurrency_and_throttle_ingress"
    return "throttle_ingress_and_scale_execution_workers"


def _strength(avg_gap, timeout_rate, windows_hit, window_count):
    if avg_gap >= 0.20 and timeout_rate >= 0.10 and windows_hit >= max(2, window_count // 2):
        return "strong", "主导段领先差距大、超时占比高且跨多个窗口复现"
    if avg_gap >= 0.10 and timeout_rate >= 0.05 and windows_hit >= 2:
        return "medium", "主导段领先且在两个及以上窗口出现"
    return "weak", "样本较少或领先差距有限，建议小步调整并回看效果"


def _impact(interface, dominant, timeout_count, timeout_rate):
    return (
        f"预计覆盖接口 {interface} 约 {_round(timeout_rate * 100, 2)}% 的请求，"
        f"直接关联 {timeout_count} 条主导归因为 {dominant} 的超时请求"
    )
