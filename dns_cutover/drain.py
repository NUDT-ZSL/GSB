"""旧后端排空时序、滞留清单与回滚建议（业务要求 3/4/5/8）。"""

from __future__ import annotations

from .models import NEW, OLD, backends_by_id
from .rng import fnv1a_64
from .simulator import Connection


def _snapshot_active_ends(project: dict) -> dict[str, list[int]]:
    """快照在途请求的派生结束时刻（仅用于轨迹分析，不进入仿真状态机）。"""
    snapshot_time = project["meta"]["snapshot_time"]
    ends: dict[str, list[int]] = {}
    for terminal in project["terminals"]:
        for conn in terminal["pool"]:
            ends[conn["connection_id"]] = [
                snapshot_time + 5 + (fnv1a_64(f"{conn['connection_id']}:snap:{idx}") % 10)
                for idx in range(conn["active_requests"])
            ]
    return ends


def connection_counts_at(conns: list[Connection], at_time: int,
                         snapshot_ends: dict[str, list[int]] | None = None) -> dict:
    """在给定逻辑时刻统计连接：active / idle / total / 各连接请求结束时刻。

    与仿真器一致采用惰性空闲回收：无活跃请求且空闲跨度达到 idle_timeout
    即视为已关闭；仍有未结束请求的连接保持 active，不受空闲超时影响。
    """
    active = idle = 0
    rows = []
    for conn in conns:
        seeded = (snapshot_ends or {}).get(conn.connection_id, [])
        active_ends = sorted(
            {end for end in [*getattr(conn, "all_request_ends", conn.request_ends), *seeded] if end > at_time}
        )
        if active_ends:
            state = "active"
            active += 1
        elif at_time - conn.last_used_time >= conn.idle_timeout:
            state = "idle_closed"
        else:
            state = "idle"
            idle += 1
        rows.append(
            {
                "connection_id": conn.connection_id,
                "state": state,
                "active_requests": len(active_ends),
                "unfinished_ends": sorted(active_ends),
                "last_used_time": conn.last_used_time,
                "idle_timeout": conn.idle_timeout,
            }
        )
    return {"active": active, "idle": idle, "total": active + idle, "connections": rows}


def _terminal_request_map(project: dict) -> dict[str, dict]:
    return {request["request_id"]: request for request in project["requests"]}


def build_drain_plan(project: dict, cutover_result, resolution_rows: dict[str, dict]) -> dict:
    snapshot_ends = _snapshot_active_ends(project)
    drain_cfg = project["drain"]
    start = drain_cfg["start_time"]
    step = drain_cfg["step_seconds"]
    timeout = drain_cfg["timeout_seconds"]
    timeout_time = start + timeout
    backend_map = backends_by_id(project)
    old_backends = [b for b in project["backends"] if b["version"] == OLD]
    request_meta = _terminal_request_map(project)

    # 仅统计旧后端上的连接（快照连接 + 仿真期新建到旧侧的连接）。
    old_conns: dict[str, list[Connection]] = {b["backend_id"]: [] for b in old_backends}
    initial_counts: dict[str, int] = {}
    for tid, conns in cutover_result.pools.items():
        for conn in conns:
            if backend_map[conn.backend_id]["version"] == OLD:
                old_conns[conn.backend_id].append(conn)
    for backend_id, conns in old_conns.items():
        # 初始连接 = 排空窗口开始时刻仍存活的旧连接。
        initial_counts[backend_id] = connection_counts_at(conns, start, snapshot_ends)["total"]

    decisions = cutover_result.decisions
    # 等待队列请求数：排空开始后，发往该旧后端所属终端、但解析已切到 new
    # 版本而落到新后端的请求累计数（按终端关联回其原旧后端），反映“本该
    # 走旧后端、实际尚未落入新后端”的迁移压力。
    terminal_old_backend: dict[str, str] = {}
    for tid, conns in cutover_result.pools.items():
        for conn in conns:
            if backend_map[conn.backend_id]["version"] == OLD:
                terminal_old_backend.setdefault(tid, conn.backend_id)
    new_arrival_by_step: dict[str, list[int]] = {b["backend_id"]: [] for b in old_backends}
    for decision in decisions:
        if decision["arrival_time"] < start or decision["effective_version"] != NEW:
            continue
        owner = terminal_old_backend.get(decision["terminal_id"])
        if owner:
            new_arrival_by_step[owner].append(decision["arrival_time"])
    requests_by_connection: dict[str, list[dict]] = {}
    for decision in decisions:
        requests_by_connection.setdefault(decision["chosen_connection_id"], []).append(decision)

    plans: dict[str, list[dict]] = {}
    for backend in old_backends:
        bid = backend["backend_id"]
        conns = old_conns[bid]
        steps = []
        for schedule_row in drain_cfg["weight_schedule"]:
            index = schedule_row["step"]
            tick = start + index * step
            counts = connection_counts_at(conns, tick, snapshot_ends)
            queued = sum(1 for arrival in new_arrival_by_step[bid] if arrival <= tick)
            retained_weight = schedule_row["weights"][bid]
            steps.append(
                {
                    "backend_id": bid,
                    "step": index,
                    "time": tick,
                    "retained_weight": retained_weight,
                    "base_weight": backend["weight"],
                    "expected_active_connections": counts["active"],
                    "expected_idle_connections": counts["idle"],
                    "total_connections": counts["total"],
                    "waiting_queue_requests": queued,
                    "not_on_new_backend_requests": counts["active"] + queued,
                    "count_source": (
                        f"active/idle 来自 {bid} 上 {len(conns)} 条连接在 tick={tick} 的"
                        " request_ends 与 last_used_time+idle_timeout 解析"
                    ),
                }
            )
        plans[bid] = steps

    # 预计完成时刻：所有旧连接自然消失（active 结束且 idle 超时）的最早 tick。
    completion: dict[str, dict] = {}
    for backend in old_backends:
        bid = backend["backend_id"]
        conns = old_conns[bid]
        natural_end = 0
        for conn in conns:
            all_ends = [*getattr(conn, "all_request_ends", conn.request_ends),
                        *snapshot_ends.get(conn.connection_id, [])]
            last_active_end = max(all_ends, default=conn.last_used_time)
            natural_end = max(natural_end, last_active_end + conn.idle_timeout)
        meets_timeout = natural_end <= timeout_time
        completion[bid] = {
            "backend_id": bid,
            "estimated_completion_time": natural_end,
            "timeout_time": timeout_time,
            "within_drain_timeout": meets_timeout,
            "deadline_step_index": timeout // step,
        }

    # 滞留清单：超时时刻仍 active 或 idle 保持的连接。
    stranded: list[dict] = []
    for backend in old_backends:
        bid = backend["backend_id"]
        counts = connection_counts_at(old_conns[bid], timeout_time, snapshot_ends)
        for row in counts["connections"]:
            if row["state"] not in ("active", "idle"):
                continue
            conn = next(c for c in old_conns[bid] if c.connection_id == row["connection_id"])
            related_decisions = requests_by_connection.get(conn.connection_id, [])
            unfinished = sorted(
                decision["request_id"]
                for decision in related_decisions
                if decision["arrival_time"] <= timeout_time
                < decision["arrival_time"] + request_meta[decision["request_id"]]["duration"]
            )
            if not unfinished and row["active_requests"]:
                # 快照在途请求没有独立 request_id，用合成标识保持可回溯。
                unfinished = [
                    f"snap-request:{conn.connection_id}:{idx + 1}"
                    for idx in range(row["active_requests"])
                ]
            unfinished_count = len(unfinished) or row["active_requests"]
            cost = _cost_assessment(row["state"], unfinished_count, drain_cfg)
            stranded.append(
                {
                    "backend_id": bid,
                    "connection_id": row["connection_id"],
                    "terminal_id": conn.terminal_id,
                    "state": row["state"],
                    "active_requests": row["active_requests"],
                    "unfinished_requests": unfinished,
                    "unfinished_request_count": unfinished_count,
                    "idle_hold_at_timeout": timeout_time - conn.last_used_time,
                    "max_idle_hold": drain_cfg["max_idle_hold"],
                    "violates_keepalive_constraint": (
                        timeout_time - conn.last_used_time > drain_cfg["max_idle_hold"]
                    ),
                    "forced_disconnect_cost": cost,
                    "evidence": {
                        "last_used_time": conn.last_used_time,
                        "idle_timeout": conn.idle_timeout,
                        "request_ends": getattr(conn, "all_request_ends", conn.request_ends),
                        "terminal_issues": resolution_rows.get(conn.terminal_id, {}).get("issues", []),
                    },
                }
            )

    rollback = _rollback_decisions(project, stranded, initial_counts)
    return {
        "start_time": start,
        "step_seconds": step,
        "timeout_time": timeout_time,
        "plans": plans,
        "completion": completion,
        "initial_connection_counts": initial_counts,
        "stranded": stranded,
        "rollback": rollback,
    }


def _cost_assessment(state: str, unfinished_count: int, drain_cfg: dict) -> dict:
    if state == "active":
        severity = "high" if unfinished_count >= 2 else "medium"
        description = "强制断开将中断在途请求，需重试并可能产生重复提交"
    else:
        severity = "low"
        description = "空闲保持连接，强制断开不影响在途请求，仅损失连接复用"
    if drain_cfg["max_idle_hold"]:
        description += f"；保持约束上限 {drain_cfg['max_idle_hold']} ticks"
    return {"severity": severity, "business_cost": description, "retry_requests": unfinished_count}


def _rollback_decisions(project: dict, stranded: list[dict], initial_counts: dict[str, int]) -> dict:
    thresholds = project["drain"]["rollback_thresholds"]
    by_backend: dict[str, list[dict]] = {}
    for item in stranded:
        by_backend.setdefault(item["backend_id"], []).append(item)

    entries = []
    overall_trigger = False
    for backend_id, items in by_backend.items():
        initial = max(1, initial_counts.get(backend_id, 0))
        ratio = len(items) / initial
        unfinished = sum(item["unfinished_request_count"] for item in items)
        keepalive_violation = any(item["violates_keepalive_constraint"] for item in items)
        trigger = (
            ratio >= thresholds["stranded_ratio"]
            or unfinished >= thresholds["max_unfinished"]
            or keepalive_violation
        )
        overall_trigger = overall_trigger or trigger
        entries.append(
            {
                "backend_id": backend_id,
                "trigger_rollback": trigger,
                "stranded_ratio": round(ratio, 4),
                "threshold_ratio": thresholds["stranded_ratio"],
                "unfinished_requests": unfinished,
                "threshold_unfinished": thresholds["max_unfinished"],
                "keepalive_violation": keepalive_violation,
                "initial_connections": initial_counts.get(backend_id, 0),
                "stranded_connections": len(items),
                "terminal_evidence": sorted({item["terminal_id"] for item in items}),
                "connection_evidence": [item["connection_id"] for item in items],
            }
        )

    cutover_time = project["meta"]["cutover_time"]
    recovery_sequence = []
    if overall_trigger:
        recovery_sequence = [
            {
                "order": 1,
                "time": cutover_time,
                "action": "restore_dns_record",
                "detail": "解析记录回退到 evt-old（旧 TTL），并将 new 记录标记为 suspended，禁止终端继续取得新解析",
            },
            {
                "order": 2,
                "time": cutover_time + project["drain"]["step_seconds"],
                "action": "restore_old_weights",
                "detail": "旧后端权重按 weight_schedule 反向恢复到基础权重，新后端权重置 0",
            },
            {
                "order": 3,
                "time": cutover_time + 2 * project["drain"]["step_seconds"],
                "action": "reconcile_stranded",
                "detail": "对滞留连接所属终端下发重试引导，待未完成请求收敛后再评估重新切换",
            },
        ]

    return {
        "trigger_rollback": overall_trigger,
        "per_backend": entries,
        "recovery_sequence": recovery_sequence,
    }
