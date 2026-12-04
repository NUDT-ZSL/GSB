"""最长前缀匹配、等长候选裁决与封装冲突检测。"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Iterable

from .model import Conflict, MatchResult, Policy, Request


def _policy_sort_key(policy: Policy) -> tuple[int, int, int, str]:
    return (
        -policy.prefix.prefix_length,
        -policy.team_priority,
        policy.sequence,
        policy.policy_id,
    )


def _candidate(policy: Policy) -> dict[str, Any]:
    return {
        "policy_id": policy.policy_id,
        "team": policy.team,
        "priority": policy.team_priority,
        "sequence": policy.sequence,
        "prefix_original": policy.prefix.original,
        "prefix_normalized": policy.prefix.normalized,
        "prefix_length": policy.prefix.prefix_length,
        "encapsulation": policy.encapsulation,
        "ingress_gateway_id": policy.ingress_gateway_id,
        "route_state": policy.route_state,
    }


def find_longest_prefix(
    request: Request,
    policies: Iterable[Policy],
) -> MatchResult:
    """在请求时刻生效的前缀集合上执行最长前缀匹配。"""

    if isinstance(policies, dict):
        policies = policies.values()
    address = request.destination_normalized.network.network_address
    matches = [
        policy
        for policy in policies
        if policy.active_at(request.requested_at_us)
        and address in policy.prefix.network
    ]
    all_candidates = sorted(matches, key=_policy_sort_key)
    if not all_candidates:
        return MatchResult(
            matched=False,
            rationale=(
                f"目的地址 {request.destination_normalized.address_expanded} "
                "在请求时刻的有效策略前缀集合中无命中"
            ),
        )

    max_length = all_candidates[0].prefix.prefix_length
    same_length = [
        policy
        for policy in all_candidates
        if policy.prefix.prefix_length == max_length
    ]
    winner = same_length[0]
    if len(same_length) == 1:
        rationale = (
            f"最长前缀 /{max_length} 唯一命中策略 {winner.policy_id}；"
            f"救援队 {winner.team} 优先级 {winner.team_priority}，"
            f"策略序号 {winner.sequence}"
        )
    else:
        candidates_text = "，".join(
            f"{policy.policy_id}[队={policy.team},优先级={policy.team_priority},序号={policy.sequence}]"
            for policy in same_length
        )
        rationale = (
            f"最长前缀 /{max_length} 有 {len(same_length)} 条等长候选："
            f"{candidates_text}。按救援队优先级降序、策略序号升序裁定，"
            f"胜出 {winner.policy_id}。"
        )
        if any(
            policy.team_priority == winner.team_priority
            and policy.sequence == winner.sequence
            and policy.policy_id != winner.policy_id
            for policy in same_length
        ):
            rationale += "优先级与序号仍相同，最终按策略标识升序打破平局。"

    next_hop = (
        winner.ingress_gateway_id
        if winner.route_state != "blackhole"
        else None
    )
    return MatchResult(
        matched=True,
        winner=winner,
        all_candidates=[
            _candidate(policy) for policy in all_candidates
        ],
        same_length_candidates=[
            _candidate(policy) for policy in same_length
        ],
        rationale=rationale,
        next_hop=next_hop,
    )


def detect_conflicts(policies: Iterable[Policy]) -> list[Conflict]:
    """检测不同救援队对同一中继写入互斥封装方式且生效区间重叠。"""

    if isinstance(policies, dict):
        policies = policies.values()
    by_relay: dict[str, list[Policy]] = {}
    for policy in policies:
        for relay_id in policy.path_relays:
            by_relay.setdefault(relay_id, []).append(policy)

    conflicts: list[Conflict] = []
    for relay_id, entries in sorted(by_relay.items()):
        entries = sorted(entries, key=lambda item: item.policy_id)
        for left, right in combinations(entries, 2):
            if left.team == right.team:
                continue
            if left.encapsulation == right.encapsulation:
                continue
            overlap_from = max(left.effective_from_us, right.effective_from_us)
            overlap_to = min(left.effective_to_us, right.effective_to_us)
            if overlap_from >= overlap_to:
                continue
            conflicts.append(
                Conflict(
                    conflict_id=f"CF-{relay_id}-{left.policy_id}-{right.policy_id}",
                    relay_id=relay_id,
                    source_a={
                        "policy_id": left.policy_id,
                        "team": left.team,
                        "priority": left.team_priority,
                        "sequence": left.sequence,
                        "encapsulation": left.encapsulation,
                        "prefix_original": left.prefix.original,
                        "prefix_normalized": left.prefix.normalized,
                        "scope": left.scope_dict(),
                    },
                    source_b={
                        "policy_id": right.policy_id,
                        "team": right.team,
                        "priority": right.team_priority,
                        "sequence": right.sequence,
                        "encapsulation": right.encapsulation,
                        "prefix_original": right.prefix.original,
                        "prefix_normalized": right.prefix.normalized,
                        "scope": right.scope_dict(),
                    },
                    overlap_from_us=overlap_from,
                    overlap_to_us=overlap_to,
                )
            )
    return conflicts


def active_conflicts_for_route(
    conflicts: Iterable[Conflict], route_relays: Iterable[str], at_us: int
) -> list[Conflict]:
    relays = set(route_relays)
    return [
        conflict
        for conflict in conflicts
        if conflict.relay_id in relays
        and conflict.overlap_from_us <= at_us < conflict.overlap_to_us
    ]
