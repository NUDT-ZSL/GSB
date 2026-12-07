"""恢复步骤时间线调度（业务要求 6）。

同节点步骤串行执行，时间区间不冲突；多步争用同一节点且合并后超容量时，
按资料关键度调整步骤先后并记录调整理由。
"""
from __future__ import annotations

from datetime import datetime, timedelta


def _iso(base, seconds):
    return (base + timedelta(seconds=int(seconds))).strftime("%Y-%m-%dT%H:%M:%SZ")


def schedule(order, steps_by_id, shards_by_id, config, decisions, nodes):
    """返回 (时间线条目, 顺序调整记录, 被拒绝步骤)。"""
    crit_cfg = config["criticality"]
    default_rate = int(config["default_write_bandwidth_bps"])
    dec_by_step = {d["step_id"]: d for d in decisions}
    rate = {}
    for sid in order:
        dec = dec_by_step.get(sid)
        rate[sid] = dec["throttle_bps"] if dec and dec.get("throttle_bps") else default_rate

    deps = {sid: set(steps_by_id[sid].get("depends_on", [])) for sid in order}
    crit = {
        sid: int(crit_cfg[shards_by_id[steps_by_id[sid]["shard_id"]]["data_type"]])
        for sid in order
    }
    capacity = {n["node_id"]: int(n["capacity_bytes"]) for n in nodes}
    occupancy = {n["node_id"]: int(n["used_bytes"]) for n in nodes}
    load = {n["node_id"]: int(n["read_load"]) for n in nodes}
    online = {n["node_id"]: bool(n["online"]) for n in nodes}
    node_free = {n["node_id"]: 0 for n in nodes}
    base = datetime.fromisoformat(config["recovery_start"].replace("Z", "+00:00"))

    remaining = list(order)
    done = {}
    timeline, adjustments, rejected = [], [], []
    while remaining:
        ready = [sid for sid in remaining if deps[sid] <= set(done)]
        if not ready:
            for sid in remaining:
                rejected.append({"step_id": sid, "reason": "前置步骤被拒绝，无法执行"})
            break
        sid = ready[0]
        step = steps_by_id[sid]
        node = step["target_node"]
        if occupancy[node] + int(step["write_bytes"]) <= capacity[node]:
            # 前瞻：同节点更高关键度的就绪步骤是否会因本步骤而超容量
            blocker = None
            for other in ready[1:]:
                ostep = steps_by_id[other]
                if ostep["target_node"] != node or crit[other] <= crit[sid]:
                    continue
                if (occupancy[node] + int(ostep["write_bytes"]) <= capacity[node]
                        and occupancy[node] + int(step["write_bytes"]) + int(ostep["write_bytes"])
                        > capacity[node]):
                    blocker = other
                    break
            if blocker is not None:
                adjustments.append({
                    "step_id": blocker,
                    "reason": (
                        f"节点 {node} 容量有限，关键度更高的步骤 {blocker} "
                        f"优先于 {sid} 执行"
                    ),
                })
                sid, step = blocker, steps_by_id[blocker]
        else:
            # 本步骤已放不进去：让位于同节点可放入的就绪步骤（按关键度降序）
            alt = None
            for other in sorted(ready[1:], key=lambda x: (-crit[x], x)):
                ostep = steps_by_id[other]
                if (ostep["target_node"] == node
                        and occupancy[node] + int(ostep["write_bytes"]) <= capacity[node]):
                    alt = other
                    break
            if alt is not None:
                adjustments.append({
                    "step_id": alt,
                    "reason": f"步骤 {sid} 超出节点 {node} 容量，让位于可放入的步骤 {alt}",
                })
                sid, step = alt, steps_by_id[alt]
            else:
                rejected.append({
                    "step_id": sid,
                    "reason": f"节点 {node} 剩余容量不足，拒绝执行",
                })
                remaining.remove(sid)
                continue

        start = max([node_free[node]] + [done[d]["end_sec"] for d in deps[sid]])
        duration = max(1, -(-int(step["write_bytes"]) // rate[sid]))
        end = start + duration
        occupancy[node] += int(step["write_bytes"])
        dec = dec_by_step.get(sid)
        if dec and dec["action"] == "degrade_readonly":
            load[node] = max(0, load[node] - int(dec.get("load_relief", 0)))
        node_free[node] = end
        timeline.append({
            "step_id": sid,
            "target_node": node,
            "write_bytes": int(step["write_bytes"]),
            "rate_bps": rate[sid],
            "duration_sec": duration,
            "start": _iso(base, start),
            "end": _iso(base, end),
            "used_after": occupancy[node],
            "node_state": {
                "used_bytes": occupancy[node],
                "read_load": load[node],
                "online": online[node],
            },
        })
        done[sid] = {"end_sec": end}
        remaining.remove(sid)
    return timeline, adjustments, rejected
