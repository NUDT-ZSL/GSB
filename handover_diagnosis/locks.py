from __future__ import annotations

from typing import Any

from .constants import ACTION_ABORT, ACTION_CONTINUE, ACTION_LABELS, ACTION_ROLLBACK
from .timeline import ParsedScenario


def _join_barcodes(values: list[str]) -> str:
    return "、".join(values) if values else "无"


def _hold_map(parsed: ParsedScenario, analysis_seq: int) -> dict[tuple[str, str], dict[str, Any]]:
    holds: dict[tuple[str, str], dict[str, Any]] = {}
    for txn in parsed.transactions.values():
        for event in txn["write_events"]:
            key = (txn["txn_id"], event["barcode"])
            acquired_seq = int(event["seq"])
            if key not in holds:
                holds[key] = {
                    "txn_id": txn["txn_id"],
                    "barcode": event["barcode"],
                    "acquired_seq": acquired_seq,
                    "released_seq": txn["commit_seq"] or txn["rollback_seq"],
                }
            else:
                holds[key]["acquired_seq"] = min(holds[key]["acquired_seq"], acquired_seq)

    for hold in holds.values():
        terminal_seq = hold["released_seq"]
        hold["hold_duration"] = int(
            (terminal_seq if terminal_seq is not None else analysis_seq) - hold["acquired_seq"]
        )
    return holds


def _detect_cycles(
    node_ids: list[str],
    adjacency: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[list[str]] = []
    counter = 0

    def strong_connect(node: str) -> None:
        nonlocal counter
        indices[node] = counter
        low[node] = counter
        counter += 1
        stack.append(node)
        on_stack.add(node)

        for edge in adjacency.get(node, []):
            neighbor = edge["holder_txn_id"]
            if neighbor not in indices:
                strong_connect(neighbor)
                low[node] = min(low[node], low[neighbor])
            elif neighbor in on_stack:
                low[node] = min(low[node], indices[neighbor])

        if low[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            sccs.append(component)

    for node in sorted(node_ids):
        if node not in indices:
            strong_connect(node)

    cycles: list[dict[str, Any]] = []
    for component in sorted(sccs, key=lambda members: sorted(members)):
        member_set = set(component)
        has_self_loop = any(
            edge["holder_txn_id"] == node
            for node in component
            for edge in adjacency.get(node, [])
        )
        if len(component) <= 1 and not has_self_loop:
            continue

        start = min(component)
        path = [start]
        cycle_edges: list[dict[str, Any]] = []
        current = start
        while True:
            candidates = [
                edge for edge in adjacency.get(current, [])
                if edge["holder_txn_id"] in member_set
            ]
            candidates.sort(key=lambda edge: (int(edge["seq"]), edge.get("wait_id", "")))
            if not candidates:
                break
            edge = candidates[0]
            cycle_edges.append(edge)
            next_node = edge["holder_txn_id"]
            if next_node == start:
                path.append(start)
                break
            if next_node in path:
                path.append(next_node)
                break
            path.append(next_node)
            current = next_node

        cycles.append({
            "cycle_id": f"CYCLE-{len(cycles) + 1:02d}",
            "member_ids": sorted(component),
            "path": path,
            "edge_ids": [edge["conflict_id"] for edge in cycle_edges],
            "barcodes": sorted({edge["barcode"] for edge in cycle_edges}),
            "edges": cycle_edges,
            "victim_txn_id": None,
            "victim_score": None,
            "victim_score_breakdown": None,
        })
    return cycles


def _build_chains(
    blocked_txns: list[str],
    adjacency: dict[str, list[dict[str, Any]]],
    hold_map: dict[tuple[str, str], dict[str, Any]],
    cycles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    chains: list[dict[str, Any]] = []
    cycle_by_txn = {
        txn_id: cycle["cycle_id"]
        for cycle in cycles
        for txn_id in cycle["member_ids"]
    }

    for blocked_txn in blocked_txns:
        paths: list[tuple[list[str], list[dict[str, Any]]]] = []

        def walk(current: str, path: list[str], edges: list[dict[str, Any]], visited: set[str]) -> None:
            outgoing = sorted(adjacency.get(current, []), key=lambda edge: (int(edge["seq"]), edge.get("wait_id", "")))
            if not outgoing:
                paths.append((path, edges))
                return
            for edge in outgoing:
                next_node = edge["holder_txn_id"]
                next_edges = edges + [edge]
                if next_node in visited:
                    paths.append((path + [next_node], next_edges))
                else:
                    walk(next_node, path + [next_node], next_edges, visited | {next_node})

        walk(blocked_txn, [blocked_txn], [], {blocked_txn})

        for path_index, (path, edges) in enumerate(paths, start=1):
            holders = []
            for edge in edges:
                hold = hold_map.get((edge["holder_txn_id"], edge["barcode"]), {})
                holders.append({
                    "txn_id": edge["holder_txn_id"],
                    "barcode": edge["barcode"],
                    "conflict_id": edge["conflict_id"],
                    "acquired_seq": hold.get("acquired_seq"),
                    "released_seq": hold.get("released_seq"),
                    "hold_duration": hold.get("hold_duration"),
                    "is_direct_holder": holders == [],
                    "is_root_holder": False,
                })
            if holders:
                holders[0]["is_direct_holder"] = True
                if path[-1] != blocked_txn:
                    holders[-1]["is_root_holder"] = True

            is_cycle_chain = len(path) > 1 and path[-1] == blocked_txn
            chain_text_parts = [blocked_txn]
            for holder in holders:
                duration = holder["hold_duration"]
                chain_text_parts.append(
                    f"→ {holder['txn_id']}({holder['barcode']}, 持锁 {duration} 逻辑拍)"
                )
            chains.append({
                "chain_id": f"CHAIN-{blocked_txn}-{path_index:02d}",
                "blocked_txn_id": blocked_txn,
                "path": path,
                "edge_ids": [edge["conflict_id"] for edge in edges],
                "barcodes": [edge["barcode"] for edge in edges],
                "holders": holders,
                "first_holder_id": path[1] if len(path) > 1 else None,
                "first_holder_barcode": holders[0]["barcode"] if holders else None,
                "root_holder_id": None if is_cycle_chain else (path[-1] if len(path) > 1 else None),
                "cycle_id": cycle_by_txn.get(blocked_txn) if is_cycle_chain else None,
                "blocked_wait_duration": int(edges[0]["wait_duration"]) if edges else 0,
                "chain_text": " ".join(chain_text_parts),
            })
    return chains


def _decide(
    parsed: ParsedScenario,
    edges: list[dict[str, Any]],
    adjacency: dict[str, list[dict[str, Any]]],
    hold_map: dict[tuple[str, str], dict[str, Any]],
    cycles: list[dict[str, Any]],
    chains: list[dict[str, Any]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    policy = config.get("lock_policy", {})
    timeout = int(policy.get("wait_timeout_ticks", 6))
    long_hold_threshold = int(policy.get("holder_long_hold_ticks", 10))
    priority_weight = float(policy.get("victim_score_weights", {}).get("priority", 100))
    hold_weight = float(policy.get("victim_score_weights", {}).get("hold_duration", 1))

    for cycle in cycles:
        scores = {}
        for txn_id in cycle["member_ids"]:
            txn = parsed.transactions[txn_id]
            max_hold = max(
                (hold["hold_duration"] for key, hold in hold_map.items() if key[0] == txn_id),
                default=0,
            )
            score = txn["priority_rank"] * priority_weight + max_hold * hold_weight
            scores[txn_id] = {
                "priority_rank": txn["priority_rank"],
                "max_hold_duration": int(max_hold),
                "score": round(score, 3),
            }
        victim = max(cycle["member_ids"], key=lambda txn_id: (scores[txn_id]["score"], txn_id))
        cycle["victim_txn_id"] = victim
        cycle["victim_score"] = scores[victim]["score"]
        cycle["victim_score_breakdown"] = scores

    cycle_by_txn = {
        txn_id: cycle
        for cycle in cycles
        for txn_id in cycle["member_ids"]
    }
    chains_by_txn: dict[str, list[dict[str, Any]]] = {}
    for chain in chains:
        chains_by_txn.setdefault(chain["blocked_txn_id"], []).append(chain)

    decisions = []
    for txn_id in sorted(adjacency.keys()):
        txn = parsed.transactions[txn_id]
        outgoing = adjacency[txn_id]
        max_wait = max(int(edge["wait_duration"]) for edge in outgoing)
        timeout_exceeded = max_wait >= timeout
        locked_barcodes = sorted({
            hold["barcode"]
            for key, hold in hold_map.items()
            if key[0] == txn_id and hold["released_seq"] is None
        })
        waiting_barcodes = sorted({edge["barcode"] for edge in outgoing})
        affected_barcodes = sorted(set(locked_barcodes) | set(waiting_barcodes))
        cycle = cycle_by_txn.get(txn_id)
        related_chains = chains_by_txn.get(txn_id, [])
        upstream_hold_durations = [
            holder["hold_duration"]
            for chain in related_chains
            for holder in chain["holders"]
            if holder["txn_id"] != txn_id and holder["hold_duration"] is not None
        ]
        max_upstream_hold = max(upstream_hold_durations, default=0)

        basis = {
            "analysis_seq": edges[0]["analysis_seq"] if edges else parsed.analysis_seq,
            "wait_timeout_ticks": timeout,
            "holder_long_hold_ticks": long_hold_threshold,
            "max_wait_duration": max_wait,
            "timeout_exceeded": timeout_exceeded,
            "priority": txn["priority"],
            "priority_rank": txn["priority_rank"],
            "locked_barcodes": locked_barcodes,
            "waiting_barcodes": waiting_barcodes,
            "max_chain_holder_hold_duration": max_upstream_hold,
            "cycle_id": cycle["cycle_id"] if cycle else None,
            "cycle_victim_txn_id": cycle["victim_txn_id"] if cycle else None,
        }

        if cycle is not None:
            cycle_barcodes = cycle["barcodes"]
            affected_barcodes = sorted(set(affected_barcodes) | set(cycle_barcodes))
            if txn_id == cycle["victim_txn_id"]:
                action = ACTION_ROLLBACK
                action_label = ACTION_LABELS[action]
                victim_breakdown = cycle["victim_score_breakdown"][txn_id]
                reason = (
                    f"检测到等待环 {cycle['cycle_id']}（链条 {' → '.join(cycle['path'])}）；"
                    f"按确定性受害者评分 `priority_rank×{priority_weight:g} + 最长持锁×{hold_weight:g}` "
                    f"选择最高分事务，{txn_id} 得分为 {cycle['victim_score']}"
                    f"（优先级 rank={victim_breakdown['priority_rank']}，最长持锁 "
                    f"{victim_breakdown['max_hold_duration']} 逻辑拍），为环内最高，因此选为受害者。"
                    f"其最大等待 {max_wait} 逻辑拍，超时阈值 {timeout} 逻辑拍，"
                    f"回滚该事务可释放 {_join_barcodes(locked_barcodes)}，"
                    f"并取消对 {_join_barcodes(waiting_barcodes)} 的等待，"
                    f"从而断开环 {_join_barcodes(cycle_barcodes)}。"
                )
            else:
                action = ACTION_CONTINUE
                action_label = ACTION_LABELS[action]
                reason = (
                    f"该事务位于等待环 {cycle['cycle_id']}，环内已选定 {cycle['victim_txn_id']} 为回滚受害者；"
                    f"本事务优先级 {txn['priority']}（rank={txn['priority_rank']}），最大等待 {max_wait} "
                    f"逻辑拍（阈值 {timeout}）。协调裁决要求等待受害者回滚后沿链条释放锁，"
                    "不对环内其他事务分别回滚，以避免级联中止。"
                )
        elif max_wait < timeout:
            action = ACTION_CONTINUE
            action_label = ACTION_LABELS[action]
            reason = (
                f"最大等待 {max_wait} 逻辑拍，低于等待超时阈值 {timeout} 逻辑拍；"
                f"等待链首个直接持有者为 {related_chains[0]['first_holder_id'] if related_chains else '未知'}，"
                f"链上最大持锁时长 {max_upstream_hold} 逻辑拍，未达到需要强制裁决的超时条件。"
            )
        elif txn["priority_rank"] >= 3:
            action = ACTION_ROLLBACK
            action_label = ACTION_LABELS[action]
            reason = (
                f"低优先级事务 {txn_id}（{txn['priority']}，rank={txn['priority_rank']}）等待 "
                f"{max_wait} 逻辑拍，已达到/超过超时阈值 {timeout}；上游链最长持锁 "
                    f"{max_upstream_hold} 逻辑拍，存在长事务阻塞。回滚整个事务以释放 {_join_barcodes(locked_barcodes)} "
                    f"并取消对 {_join_barcodes(waiting_barcodes)} 的行锁等待（本事务持有："
                    f"{_join_barcodes(locked_barcodes)}）。"
            )
        else:
            action = ACTION_ABORT
            action_label = ACTION_LABELS[action]
            reason = (
                f"事务 {txn_id}（{txn['priority']}，rank={txn['priority_rank']}）等待 "
                f"{max_wait} 逻辑拍，超过超时阈值 {timeout}；等待链上游最长持锁 "
                    f"{max_upstream_hold} 逻辑拍。先中止针对 {_join_barcodes(waiting_barcodes)} 的冲突写语句并安排重试；"
                    f"保留事务内其他已写内容与 "
                    f"{_join_barcodes(locked_barcodes)} 锁，避免直接回滚高/中优先级事务。"
            )

        decisions.append({
            "decision_id": f"DEC-{txn_id}",
            "txn_id": txn_id,
            "action": action,
            "action_label": action_label,
            "reason": reason,
            "basis": basis,
            "affected_barcodes": affected_barcodes,
            "locked_barcodes": locked_barcodes,
            "waiting_barcodes": waiting_barcodes,
        })
    return decisions


def analyze_locks(parsed: ParsedScenario, config: dict[str, Any] | None = None) -> dict[str, Any]:
    config = config or {}
    analysis_seq = int(config.get("lock_assessment_seq") or parsed.analysis_seq)
    policy = config.get("lock_policy", {})
    timeout = int(policy.get("wait_timeout_ticks", 6))
    long_hold_threshold = int(policy.get("holder_long_hold_ticks", 10))

    hold_map = _hold_map(parsed, analysis_seq)
    edges: list[dict[str, Any]] = []
    adjacency: dict[str, list[dict[str, Any]]] = {}
    participant_ids: set[str] = set()

    for event in parsed.events:
        if event["type"] != "lock_wait":
            continue
        wait_seq = int(event["seq"])
        granted_seq = event.get("granted_seq")
        wait_end = int(granted_seq) if granted_seq is not None else analysis_seq
        holder_id = event["holder_txn_id"]
        barcode = event["barcode"]
        hold = hold_map.get((holder_id, barcode), {})
        edge = {
            "conflict_id": event.get("wait_id", f"LW-{wait_seq:04d}"),
            "seq": wait_seq,
            "waiting_txn_id": event["waiting_txn_id"],
            "holder_txn_id": holder_id,
            "barcode": barcode,
            "op_id": event.get("op_id"),
            "requested_change": event.get("requested_change", "update"),
            "wait_start_seq": wait_seq,
            "granted_seq": granted_seq,
            "wait_end_seq": wait_end,
            "wait_duration": max(0, wait_end - wait_seq),
            "status": "granted" if granted_seq is not None else "active",
            "holder_acquired_seq": hold.get("acquired_seq"),
            "holder_released_seq": hold.get("released_seq"),
            "holder_hold_duration": hold.get("hold_duration"),
            "analysis_seq": analysis_seq,
        }
        edges.append(edge)
        adjacency.setdefault(event["waiting_txn_id"], []).append(edge)
        participant_ids.add(event["waiting_txn_id"])
        participant_ids.add(holder_id)

    for outgoing in adjacency.values():
        outgoing.sort(key=lambda edge: (int(edge["seq"]), edge["conflict_id"]))

    nodes = []
    for txn_id in sorted(participant_ids):
        txn = parsed.transactions.get(txn_id, {})
        active_holds = [
            hold for key, hold in hold_map.items()
            if key[0] == txn_id and hold["released_seq"] is None
        ]
        nodes.append({
            "txn_id": txn_id,
            "priority": txn.get("priority", "UNKNOWN"),
            "priority_rank": txn.get("priority_rank", 2),
            "outcome": txn.get("outcome", "unknown"),
            "begin_seq": txn.get("begin_seq"),
            "is_blocked": txn_id in adjacency,
            "active_held_barcodes": sorted({hold["barcode"] for hold in active_holds}),
            "max_hold_duration": max((int(hold["hold_duration"]) for hold in active_holds), default=0),
        })

    cycles = _detect_cycles(sorted(participant_ids), adjacency)
    blocked_txns = sorted(adjacency.keys())
    chains = _build_chains(blocked_txns, adjacency, hold_map, cycles)
    decisions = _decide(parsed, edges, adjacency, hold_map, cycles, chains, config)
    long_holders = [
        {
            "txn_id": hold["txn_id"],
            "barcode": hold["barcode"],
            "acquired_seq": hold["acquired_seq"],
            "released_seq": hold["released_seq"],
            "hold_duration": hold["hold_duration"],
            "is_blocked": hold["txn_id"] in adjacency,
        }
        for hold in sorted(
            hold_map.values(),
            key=lambda item: (-int(item["hold_duration"]), item["txn_id"], item["barcode"]),
        )
        if int(hold["hold_duration"]) >= long_hold_threshold
    ]

    return {
        "analysis_seq": analysis_seq,
        "wait_timeout_ticks": timeout,
        "holder_long_hold_ticks": long_hold_threshold,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "cycle_count": len(cycles),
        "chain_count": len(chains),
        "decision_count": len(decisions),
        "nodes": nodes,
        "edges": edges,
        "cycles": cycles,
        "wait_chains": chains,
        "long_holders": long_holders,
        "decisions": decisions,
    }
