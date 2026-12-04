"""抢占恢复模拟引擎：检查点续算、恢复闭包、重排队与逐批账目。"""

from .checkpoints import (
    enforce_retention,
    make_checkpoint,
    mark_superseded,
    nearest_checkpoint,
)
from .constants import (
    EVENT_PREEMPTION,
    MODE_FULL,
    MODE_LOCAL,
    STATUS_COMPLETED,
    STATUS_PENDING,
    STATUS_RECOMPUTING,
    STATUS_RUNNING,
)
from .dag import build_dag
from .planner import plan_batches
from .state import initial_state, save_state


def _metric_seed(shard_id):
    value = 0
    for char in shard_id:
        value = (value * 31 + ord(char)) & 0xFFFFFFFF
    return value


def intrinsic_metric(shard_id):
    """分片内禀指标（确定性整数 LCG），模拟训练产出的最终指标。"""
    state = _metric_seed(shard_id) or 1
    value = 0
    for _ in range(8):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        value = (value + (state % 97)) & 0x7FFFFFFF
    return value


def _init_shard_state(node):
    return {
        "shard_id": node["shard_id"],
        "status": STATUS_PENDING,
        "iteration": 0,
        "total_iterations": node["iterations"],
        "resume_offset": 0,
        "attempts": 0,
        "last_event": None,
        "in_recovery_closure": False,
        "final_metric": None,
        "slot_hours_spent": 0,
        "wasted_slot_hours": 0,
    }


def build_plan_with_events(shards, resources, events):
    plan = plan_batches(shards, resources)
    plan["events"] = events
    return plan


def compute_closure(children, target):
    """沿依赖边反向（分片 -> 依赖它的下游分片）求必须重算的闭包。"""
    closure = []
    seen = set()
    queue = [target]
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        closure.append(current)
        queue.extend(sorted(children.get(current, [])))
    return closure


def apply_local_closure_reset(state, closure, target, resume_offset):
    """局部重算：把闭包分片推进到各自最近检查点偏移，已完成的下游分片回炉。"""
    requeue = []
    for sid in closure:
        member = state["shards"].get(sid)
        if member is None:
            continue
        member["in_recovery_closure"] = True
        if sid == target:
            member["resume_offset"] = resume_offset
            member["iteration"] = resume_offset
            member["status"] = STATUS_RECOMPUTING
            continue
        member_cp = nearest_checkpoint(state["checkpoints"], sid)
        offset = member_cp["iteration"] if member_cp else 0
        member["resume_offset"] = offset
        member["iteration"] = offset
        if member["status"] == STATUS_COMPLETED:
            member["status"] = STATUS_RECOMPUTING
            requeue.append(sid)
        else:
            member["status"] = STATUS_PENDING
    return sorted(requeue)


def run_simulation(
    workdir,
    shards,
    resources,
    events,
    state_path,
    mode=MODE_LOCAL,
    state=None,
    input_fingerprint="",
    persist=True,
    max_batches=None,
):
    """执行调度模拟。

    mode=local：仅重算受影响分片及其反向依赖闭包；
    mode=full：从起点全量重跑，用于逐分片真值比对。
    """
    dag = build_dag(shards)
    nodes = dag["nodes"]
    children = dag["children"]
    plan = build_plan_with_events(shards, resources, events)
    interval = resources.get("checkpoint_interval", 2)
    cp_size = resources.get("checkpoint_size", 1)

    if state is None:
        state = initial_state(workdir, input_fingerprint, plan, mode)
        for sid in dag["topo_order"]:
            state["shards"][sid] = _init_shard_state(nodes[sid])
        if mode == MODE_FULL:
            state["mode"] = MODE_FULL

    consumed = set(state["consumed_events"])

    def persist_state():
        if persist:
            save_state(state_path, state)

    def handle_event(event, shard_state):
        target = event["shard_id"]
        checkpoint = nearest_checkpoint(state["checkpoints"], target)
        if checkpoint is None:
            resume_offset = 0
            checkpoint_id = None
            reason = "no_checkpoint：最近检查点缺失，需从起点重算"
        else:
            resume_offset = checkpoint["iteration"]
            checkpoint_id = checkpoint["checkpoint_id"]
            checkpoint["last_used"] = state["clock"]
            reason = "checkpoint：从最近可用检查点续算"
        closure = compute_closure(children, target)
        record = {
            "event_id": event["event_id"],
            "shard_id": target,
            "kind": event["kind"],
            "clock": state["clock"],
            "nearest_checkpoint": checkpoint_id,
            "resume_offset": resume_offset,
            "reason": reason,
            "recovery_closure": closure,
            "mode": mode,
        }
        state["recoveries"].append(record)
        state["warnings"].append(
            {
                "type": "preemption_recovery" if event["kind"] == EVENT_PREEMPTION else "failure_recovery",
                "shard_id": target,
                "detail": f"事件 {event['event_id']} 命中分片 {target}，{reason}，恢复闭包 {closure}",
            }
        )
        if mode == MODE_LOCAL:
            requeue = apply_local_closure_reset(state, closure, target, resume_offset)
            record["requeue"] = requeue
        else:
            # 全量重跑：受影响分片从起点（偏移 0）重新执行。
            shard_state["resume_offset"] = 0
            shard_state["iteration"] = 0
            shard_state["status"] = STATUS_PENDING
            record["requeue"] = []
        return record

    def execute_shard(sid, origin_batch_id, is_requeue=False):
        shard_state = state["shards"][sid]
        node = nodes[sid]
        while True:
            shard_state["attempts"] += 1
            if shard_state["status"] != STATUS_RECOMPUTING:
                shard_state["status"] = STATUS_RUNNING
            start_offset = shard_state["iteration"]
            event_hit = None
            pending_events = [
                event
                for event in events
                if event["event_id"] not in consumed
                and event["shard_id"] == sid
            ]
            for iteration in range(start_offset + 1, node["iterations"] + 1):
                state["clock"] += 1
                shard_state["iteration"] = iteration
                shard_state["slot_hours_spent"] += node["gpu_demand"]
                matched = next(
                    (event for event in pending_events if event["iteration"] == iteration),
                    None,
                )
                if matched is not None:
                    consumed.add(matched["event_id"])
                    state["consumed_events"].append(matched["event_id"])
                    shard_state["wasted_slot_hours"] += node["gpu_demand"]
                    shard_state["last_event"] = matched["event_id"]
                    event_hit = matched
                    break
                if iteration % interval == 0 or iteration == node["iterations"]:
                    existing = next(
                        (
                            cp
                            for cp in state["checkpoints"]
                            if cp["shard_id"] == sid
                            and cp["iteration"] == iteration
                            and not cp["evicted"]
                        ),
                        None,
                    )
                    if existing is None:
                        checkpoint = make_checkpoint(sid, iteration, state["clock"], cp_size)
                        state["checkpoints"].append(checkpoint)
                        # 仅当该分片此前已留下更旧检查点（典型为恢复重试）时，旧点才算冗余。
                        mark_superseded(state["checkpoints"], sid, iteration)
                    else:
                        checkpoint = existing
                        checkpoint["last_used"] = state["clock"]
                    pinned = pinned_checkpoint_ids()
                    retention = enforce_retention(
                        state["checkpoints"], resources, pinned, state["clock"]
                    )
                    state["retention_log"].append(retention)
            if event_hit is None:
                shard_state["status"] = STATUS_COMPLETED
                shard_state["final_metric"] = compute_final_metric(sid)
                return {
                    "sid": sid,
                    "interrupted": False,
                    "origin_batch_id": origin_batch_id,
                    "requeue": is_requeue,
                }
            handle_event(event_hit, shard_state)

    def pinned_checkpoint_ids():
        pinned = set()
        for sid, shard_state in state["shards"].items():
            if shard_state["status"] != STATUS_COMPLETED:
                checkpoint = nearest_checkpoint(state["checkpoints"], sid)
                if checkpoint is not None:
                    pinned.add(checkpoint["checkpoint_id"])
        for record in state["recoveries"]:
            if record["nearest_checkpoint"] is not None:
                pinned.add(record["nearest_checkpoint"])
        return pinned

    def compute_final_metric(sid):
        total = intrinsic_metric(sid)
        for dep in dag["deps"][sid]:
            dep_metric = state["shards"][dep]["final_metric"]
            total = (total + dep_metric) % 1_000_003
        return total

    def run_group(group, batch_id, is_requeue):
        for sid in group:
            execute_shard(sid, batch_id, is_requeue=is_requeue)
        # 恢复闭包中已完成的下游分片按拓扑序重算。
        extra = []
        for record in state["recoveries"]:
            for sid in record.get("requeue", []):
                if sid not in extra and state["shards"][sid]["status"] != STATUS_COMPLETED:
                    extra.append(sid)
        for sid in sorted(extra, key=lambda item: dag["topo_order"].index(item)):
            execute_shard(sid, batch_id, is_requeue=True)

    batches = plan["batches"]
    final_index = len(batches) if max_batches is None else min(
        len(batches), state["next_batch_index"] + max_batches
    )
    while state["next_batch_index"] < final_index:
        batch = batches[state["next_batch_index"]]
        run_group(batch["shards"], batch["batch_id"], is_requeue=False)
        account_batch(state, batch, nodes, resources, dag)
        state["next_batch_index"] += 1
        persist_state()

    persist_state()
    state["dag_summary"] = {
        "topo_order": dag["topo_order"],
        "cyclic": dag["cyclic"],
        "blocked": dag["blocked"],
        "warnings": dag["warnings"],
    }
    persist_state()
    return state


def account_batch(state, batch, nodes, resources, dag):
    """逐批统计槽时，已完成/待执行/重算三类分开计量。"""
    completed = 0
    recompute = 0
    pending = 0
    for sid in batch["shards"]:
        shard_state = state["shards"][sid]
        demand = nodes[sid]["gpu_demand"]
        total = nodes[sid]["iterations"] * demand
        wasted = shard_state["wasted_slot_hours"]
        if shard_state["status"] == "completed":
            recompute += wasted
            completed += total
        else:
            pending += max(0, total - shard_state["slot_hours_spent"])
    record = {
        "batch_id": batch["batch_id"],
        "gpu_used": batch["gpu_used"],
        "gpu_quota": batch["gpu_quota"],
        "threshold": resources.get("warning_threshold", 0.8),
        "completed_slot_hours": completed,
        "recompute_slot_hours": recompute,
        "pending_slot_hours": pending,
    }
    state["accounting"].append(record)
    state["completed_slot_hours"] += completed
    state["recompute_slot_hours"] += recompute
    if batch["gpu_used"] > batch["gpu_quota"]:
        state["warnings"].append(
            {"type": "gpu_over_quota", "batch_id": batch["batch_id"],
             "detail": f"占用 {batch['gpu_used']} 超过配额 {batch['gpu_quota']}"}
        )
    elif batch["gpu_used"] >= batch["gpu_quota"] * record["threshold"]:
        state["warnings"].append(
            {"type": "gpu_threshold_warning", "batch_id": batch["batch_id"],
             "detail": f"占用 {batch['gpu_used']} 达到告警阈值"}
        )
