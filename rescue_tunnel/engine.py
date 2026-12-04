"""回传请求运行期裁决、分片、链路事件推进与诊断。"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any

from .matcher import (
    active_conflicts_for_route,
    detect_conflicts,
    find_longest_prefix,
)
from .model import (
    DIAG_FRAGMENT_OVER_CAPACITY,
    DIAG_POLICY_CONFLICT,
    DIAG_PREFIX_NO_MATCH,
    DIAG_RETRY_LIMIT,
    DIAG_SUSTAINED_DEGRADATION,
    ENCAPSULATION_LABELS,
    EngineeringData,
    Link,
    LinkInterval,
    Policy,
    Request,
    RequestResult,
)


@dataclass
class RunOutput:
    results: list[RequestResult] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    gateway_available_us: dict[str, int] = field(default_factory=dict)


def split_payload(payload_bytes: int, max_payload_bytes: int) -> list[int]:
    if payload_bytes <= 0:
        return []
    if max_payload_bytes <= 0:
        return []
    if payload_bytes <= max_payload_bytes:
        return [payload_bytes]
    count = math.ceil(payload_bytes / max_payload_bytes)
    base, remainder = divmod(payload_bytes, count)
    return [base + (1 if index < remainder else 0) for index in range(count)]


def _route_links(policy: Policy, data: EngineeringData) -> list[dict[str, Any]]:
    if policy.route_state == "blackhole" or not policy.ingress_gateway_id:
        return []
    nodes = (
        [policy.ingress_gateway_id]
        + list(policy.path_relays)
        + [data.dispatch_node_id]
    )
    hops: list[dict[str, Any]] = []
    for hop_index, (left, right) in enumerate(zip(nodes, nodes[1:])):
        link = next(
            (
                candidate
                for candidate in data.links.values()
                if candidate.from_node == left and candidate.to_node == right
            ),
            None,
        )
        if link is None:
            raise ValueError(f"缺少路由链路 {left} -> {right}")
        hops.append(
            {
                "hop_index": hop_index,
                "from_node": left,
                "to_node": right,
                "link_id": link.link_id,
                "base_latency_us": link.base_latency_us,
                "bytes_per_us": link.bytes_per_us,
            }
        )
    return hops


def _transit_latency(link: Link, payload_bytes: int, multiplier: int) -> int:
    serialization_us = math.ceil(payload_bytes / link.bytes_per_us)
    return max(1, (link.base_latency_us + serialization_us) * multiplier)


def _overlapping_outage(
    intervals: list[LinkInterval],
    link_id: str,
    start_us: int,
    end_us: int,
) -> LinkInterval | None:
    matches = [
        interval
        for interval in intervals
        if interval.link_id == link_id
        and interval.interval_type == "outage"
        and interval.start_us < end_us
        and interval.end_us > start_us
    ]
    if not matches:
        return None
    return max(matches, key=lambda interval: (interval.end_us, interval.start_us))


def _active_degrade(
    intervals: list[LinkInterval],
    link_id: str,
    at_us: int,
) -> LinkInterval | None:
    matches = [
        interval
        for interval in intervals
        if interval.link_id == link_id
        and interval.interval_type == "degrade"
        and interval.start_us <= at_us < interval.end_us
    ]
    if not matches:
        return None
    return max(matches, key=lambda interval: interval.start_us)


def _suggest_bypass(
    data: EngineeringData,
    ingress_gateway_id: str | None,
    avoid_nodes: set[str] | None = None,
    avoid_links: set[str] | None = None,
) -> dict[str, Any] | None:
    if not ingress_gateway_id:
        return None
    avoid_nodes = set(avoid_nodes or set())
    avoid_links = set(avoid_links or set())
    start = ingress_gateway_id
    target = data.dispatch_node_id
    if start in avoid_nodes or target in avoid_nodes:
        return None
    distances: dict[str, int] = {start: 0}
    previous: dict[str, tuple[str, str]] = {}
    queue: list[tuple[int, str]] = [(0, start)]
    while queue:
        distance, node = heapq.heappop(queue)
        if distance != distances.get(node):
            continue
        if node == target:
            break
        for link in data.links.values():
            if link.link_id in avoid_links:
                continue
            if link.from_node != node:
                continue
            if link.to_node in avoid_nodes:
                continue
            next_distance = distance + link.base_latency_us
            if next_distance < distances.get(link.to_node, 10**18):
                distances[link.to_node] = next_distance
                previous[link.to_node] = (node, link.link_id)
                heapq.heappush(queue, (next_distance, link.to_node))
    if target not in distances:
        return None
    path: list[str] = [target]
    link_path: list[str] = []
    while path[-1] != start:
        source, link_id = previous[path[-1]]
        path.append(source)
        link_path.append(link_id)
    path.reverse()
    link_path.reverse()
    basis_parts: list[str] = []
    if avoid_nodes:
        basis_parts.append("避开节点 " + ",".join(sorted(avoid_nodes)))
    if avoid_links:
        basis_parts.append("避开链路 " + ",".join(sorted(avoid_links)))
    basis = "；".join(basis_parts) if basis_parts else "原路径不可用"
    return {
        "suggested_path": path,
        "suggested_relays": path[1:-1],
        "links": link_path,
        "base_latency_us": distances[target],
        "basis": basis + "，按基础时延选择最短可用绕行路径",
    }


def _apply_match_fields(result: RequestResult, match) -> None:
    result.matched_policy_id = match.winner.policy_id if match.winner else None
    result.matched_prefix_original = (
        match.winner.prefix.original if match.winner else None
    )
    result.matched_prefix_normalized = (
        match.winner.prefix.normalized if match.winner else None
    )
    result.prefix_length = (
        match.winner.prefix.prefix_length if match.winner else None
    )
    result.same_length_candidates = match.same_length_candidates
    result.all_candidates = match.all_candidates
    result.winner_rationale = match.rationale
    result.next_hop = match.next_hop


def _apply_policy_fields(result: RequestResult, policy: Policy) -> None:
    result.encapsulation = policy.encapsulation
    result.overhead_bytes = policy.overhead_bytes
    result.mtu_bytes = policy.mtu_bytes
    result.max_payload_bytes = policy.max_payload_bytes
    result.max_fragments = policy.max_fragments
    result.retry_limit = policy.max_retries


def _finish_totals(result: RequestResult) -> None:
    result.component_sum_us = (
        result.queue_us
        + result.encapsulation_us
        + result.hop_transmission_us
        + result.retrans_wait_us
    )
    result.total_us = result.component_sum_us


def _diagnose_conflict_with_data(
    result: RequestResult, conflicts: list, data: EngineeringData
) -> None:
    result.status = "rejected"
    result.diagnosis = DIAG_POLICY_CONFLICT
    result.diagnosis_detail = (
        "请求路径经过存在跨队互斥封装要求的中继；拒绝静默采用任一策略。涉及："
        + "；".join(
            f"{conflict.relay_id}: {conflict.source_a['policy_id']}"
            f"({conflict.source_a['team']}/{ENCAPSULATION_LABELS[conflict.source_a['encapsulation']]})"
            f" vs {conflict.source_b['policy_id']}"
            f"({conflict.source_b['team']}/{ENCAPSULATION_LABELS[conflict.source_b['encapsulation']]})"
            for conflict in conflicts
        )
    )
    result.conflict_sources = [conflict.to_dict() for conflict in conflicts]
    relays = sorted({conflict.relay_id for conflict in conflicts})
    result.suggestion = _suggest_bypass(
        data,
        result.next_hop,
        avoid_nodes=set(relays),
    )


def run_engine(data: EngineeringData) -> RunOutput:
    conflicts = detect_conflicts(data.policies)
    output = RunOutput(conflicts=[conflict.to_dict() for conflict in conflicts])
    gateway_free_us: dict[str, int] = {}

    for request in sorted(
        data.requests, key=lambda item: (item.requested_at_us, item.request_id)
    ):
        terminal = data.terminals[request.terminal_id]
        result = RequestResult(
            request_id=request.request_id,
            terminal_id=request.terminal_id,
            terminal_team=terminal.team,
            material_type=request.material_type,
            destination_original=request.destination_original,
            destination_normalized=request.destination_normalized.address_expanded,
            payload_bytes=request.payload_bytes,
            requested_at_us=request.requested_at_us,
            status="rejected",
            diagnosis=None,
            diagnosis_detail="",
        )
        match = find_longest_prefix(request, data.policies)
        _apply_match_fields(result, match)

        if not match.matched or match.winner is None:
            result.status = "rejected"
            result.diagnosis = DIAG_PREFIX_NO_MATCH
            result.diagnosis_detail = (
                "目的地址在请求时刻的有效策略前缀集合中无匹配；未进入隧道。"
            )
            output.results.append(result)
            continue

        policy = match.winner
        _apply_policy_fields(result, policy)
        if policy.route_state == "blackhole":
            result.status = "rejected"
            result.diagnosis = DIAG_PREFIX_NO_MATCH
            result.diagnosis_detail = (
                f"命中显式黑洞前缀 {policy.prefix.original} "
                f"（归一 {policy.prefix.normalized}），无可用下一跳。"
            )
            output.results.append(result)
            continue

        route_conflicts = active_conflicts_for_route(
            conflicts, policy.path_relays, request.requested_at_us
        )
        if route_conflicts:
            _diagnose_conflict_with_data(result, route_conflicts, data)
            _finish_totals(result)
            output.results.append(result)
            continue

        if policy.encapsulation == "reject":
            result.status = "rejected"
            result.diagnosis = DIAG_POLICY_CONFLICT
            result.diagnosis_detail = (
                f"策略 {policy.policy_id} 明确要求拒绝转发，未进入隧道。"
            )
            output.results.append(result)
            continue

        fragment_payloads = split_payload(
            request.payload_bytes, policy.max_payload_bytes
        )
        result.fragment_payloads = fragment_payloads
        result.fragment_count = len(fragment_payloads)
        result.needs_split = len(fragment_payloads) > 1
        if policy.max_payload_bytes <= 0:
            result.status = "rejected"
            result.diagnosis = DIAG_FRAGMENT_OVER_CAPACITY
            result.diagnosis_detail = (
                f"封装方式 {ENCAPSULATION_LABELS[policy.encapsulation]} 开销 "
                f"{policy.overhead_bytes} 字节不小于隧道 MTU {policy.mtu_bytes}，"
                "最大分片载荷为 0。"
            )
            output.results.append(result)
            continue
        if result.fragment_count > policy.max_fragments:
            result.status = "rejected"
            result.diagnosis = DIAG_FRAGMENT_OVER_CAPACITY
            result.diagnosis_detail = (
                f"载荷 {request.payload_bytes} 字节需拆分为 {result.fragment_count} 片，"
                f"超过策略 {policy.policy_id} 的单请求上限 {policy.max_fragments} 片；"
                f"封装开销 {policy.overhead_bytes} 字节，最大分片载荷 "
                f"{policy.max_payload_bytes} 字节。"
            )
            output.results.append(result)
            continue

        try:
            route_hops = _route_links(policy, data)
        except ValueError as exc:
            result.status = "rejected"
            result.diagnosis = DIAG_PREFIX_NO_MATCH
            result.diagnosis_detail = f"匹配策略路由不可用: {exc}"
            output.results.append(result)
            continue

        route_nodes = [hop["from_node"] for hop in route_hops] + [
            route_hops[-1]["to_node"]
        ] if route_hops else []
        result.route_nodes = route_nodes
        result.route_hops = route_hops

        gateway_id = policy.ingress_gateway_id or ""
        queue_us = max(
            0, gateway_free_us.get(gateway_id, 0) - request.requested_at_us
        )
        cursor_us = request.requested_at_us + queue_us
        result.queue_us = queue_us
        retry_count = 0
        failed = False
        success_fragments = 0
        transferred_bytes = 0
        last_failure: dict[str, Any] | None = None

        for fragment_index, fragment_bytes in enumerate(fragment_payloads):
            fragment_start = cursor_us
            cursor_us += policy.encap_us_per_fragment
            result.encapsulation_us += policy.encap_us_per_fragment
            fragment_ok = True
            for hop in route_hops:
                link = data.links[hop["link_id"]]
                hop_ok = False
                attempt_number = retry_count + 1
                while not hop_ok:
                    nominal_latency = _transit_latency(link, fragment_bytes, 1)
                    outage = _overlapping_outage(
                        data.intervals,
                        link.link_id,
                        cursor_us,
                        cursor_us + nominal_latency,
                    )
                    if outage is not None:
                        next_retry_count = retry_count + 1
                        wait_us = (
                            max(0, outage.end_us - cursor_us)
                            + policy.retry_backoff_us
                        )
                        result.retrans_wait_us += wait_us
                        result.per_hop.append(
                            {
                                "fragment_index": fragment_index,
                                "hop_index": hop["hop_index"],
                                "attempt": attempt_number,
                                "link_id": link.link_id,
                                "from_node": link.from_node,
                                "to_node": link.to_node,
                                "latency_us": 0,
                                "outage_wait_us": wait_us,
                                "degraded": False,
                                "status": "outage",
                                "event_id": outage.event_id,
                            }
                        )
                        cursor_us = outage.end_us + policy.retry_backoff_us
                        retry_count = next_retry_count
                        if retry_count > policy.max_retries:
                            last_failure = {
                                "fragment_index": fragment_index,
                                "hop_index": hop["hop_index"],
                                "from_node": link.from_node,
                                "to_node": link.to_node,
                                "link_id": link.link_id,
                                "attempt": attempt_number,
                                "reason": (
                                    f"链路瞬断 {outage.event_id} 触发重传，"
                                    f"重传次数 {retry_count} 超过策略上限 "
                                    f"{policy.max_retries}"
                                ),
                            }
                            result.retransmissions = retry_count
                            fragment_ok = False
                            failed = True
                            break
                        attempt_number += 1
                        continue

                    degrade = _active_degrade(
                        data.intervals, link.link_id, cursor_us
                    )
                    multiplier = degrade.latency_multiplier if degrade else 1
                    latency_us = _transit_latency(
                        link, fragment_bytes, multiplier
                    )
                    result.hop_transmission_us += latency_us
                    result.per_hop.append(
                        {
                            "fragment_index": fragment_index,
                            "hop_index": hop["hop_index"],
                            "attempt": attempt_number,
                            "link_id": link.link_id,
                            "from_node": link.from_node,
                            "to_node": link.to_node,
                            "latency_us": latency_us,
                            "outage_wait_us": 0,
                            "degraded": bool(degrade),
                            "status": (
                                "degraded" if degrade else "ok"
                            ),
                            "event_id": degrade.event_id if degrade else None,
                            "latency_multiplier": multiplier,
                        }
                    )
                    cursor_us += latency_us
                    if cursor_us - request.requested_at_us > policy.request_timeout_us:
                        last_failure = {
                            "fragment_index": fragment_index,
                            "hop_index": hop["hop_index"],
                            "from_node": link.from_node,
                            "to_node": link.to_node,
                            "link_id": link.link_id,
                            "attempt": attempt_number,
                            "reason": (
                                f"链路 {link.link_id} 处于持续降级 "
                                f"{degrade.event_id if degrade else '未知事件'}，"
                                f"累计时延超过请求超时 {policy.request_timeout_us}µs"
                            ),
                        }
                        fragment_ok = False
                        failed = True
                        result.timed_out = True
                        break
                    hop_ok = True
                if failed:
                    break
            if fragment_ok:
                success_fragments += 1
                transferred_bytes += fragment_bytes
                result.fragment_details.append(
                    {
                        "fragment_index": fragment_index,
                        "payload_bytes": fragment_bytes,
                        "status": "success",
                        "start_us": fragment_start,
                        "end_us": cursor_us,
                    }
                )
            else:
                result.fragment_details.append(
                    {
                        "fragment_index": fragment_index,
                        "payload_bytes": fragment_bytes,
                        "status": "failed",
                        "start_us": fragment_start,
                        "end_us": cursor_us,
                    }
                )
                break

        result.retransmissions = retry_count
        result.success_fragments = success_fragments
        result.transferred_bytes = transferred_bytes
        result.last_failure_hop = last_failure
        gateway_free_us[gateway_id] = max(
            gateway_free_us.get(gateway_id, 0), cursor_us
        )
        if failed:
            if result.timed_out:
                result.status = "timeout"
                result.diagnosis = DIAG_SUSTAINED_DEGRADATION
                result.diagnosis_detail = (
                    f"链路持续降级导致请求超过 {policy.request_timeout_us}µs 超时；"
                    f"最后失败跳 {last_failure['from_node']} -> {last_failure['to_node']}。"
                )
                result.suggestion = _suggest_bypass(
                    data,
                    gateway_id,
                    avoid_links={last_failure["link_id"]},
                )
            else:
                result.status = "failed"
                result.diagnosis = DIAG_RETRY_LIMIT
                result.diagnosis_detail = (
                    f"重传次数 {retry_count} 超过策略上限 {policy.max_retries}；"
                    f"最后失败跳 {last_failure['from_node']} -> {last_failure['to_node']}。"
                )
                result.suggestion = _suggest_bypass(
                    data,
                    gateway_id,
                    avoid_links={last_failure["link_id"]},
                )
        else:
            result.status = "success"
            result.diagnosis = None
            result.diagnosis_detail = "全部分片成功送达调度中心。"
        _finish_totals(result)
        output.results.append(result)

    output.gateway_available_us = gateway_free_us
    return output
