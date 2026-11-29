"""独立参考调度器：与主引擎分离实现，用于逐作业核对准入与放置结论。

实现口径与主引擎一致，但占用账目通过扫描活跃分配列表重算，而非增量维护。
"""
from __future__ import annotations

from .loader import compute_tick_cap, group_events


def _usage(allocations, tick):
    node_used = {}
    vol_used = {}
    for alloc in allocations:
        if alloc["start"] <= tick < alloc["end"]:
            used = node_used.setdefault(alloc["node"], {"cores_mc": 0, "mem_mib": 0})
            used["cores_mc"] += alloc["cpu_mc"]
            used["mem_mib"] += alloc["mem_mib"]
            for vol in alloc["volumes"]:
                vol_used[vol] = vol_used.get(vol, 0) + 1
    return node_used, vol_used


def _mountable(node, bound, vol_used, vol_defs, job):
    return all(
        vol in node.volumes
        and bound.get(vol, False)
        and vol_used.get(vol, 0) + 1 <= vol_defs[vol].max_attachments
        for vol in job.volumes
    )


def reference_schedule(jobs, nodes, volumes, events):
    cap = compute_tick_cap(jobs, events)
    events_by_tick = group_events(events)
    node_defs = {n.name: n for n in nodes}
    vol_defs = {v.name: v for v in volumes}
    up = {n.name: True for n in nodes}
    bound = {v.name: True for v in volumes}
    allocations = []
    finished = set()
    admitted = {}
    rejected = {}
    realloc = []
    pending_evict = {}

    tick = 0
    while tick <= cap:
        for alloc in [a for a in allocations if a["end"] <= tick]:
            finished.add(alloc["job"])
        allocations = [a for a in allocations if a["end"] > tick]
        allocated_ids = {a["job"] for a in allocations}
        prelim_waiting = [
            j for j in jobs
            if j.job_id not in finished and j.job_id not in allocated_ids
        ]
        future_events = any(tt >= tick for tt in events_by_tick)
        if not allocations and not prelim_waiting and not future_events:
            break
        for event in events_by_tick.get(tick, []):
            kind, target = event["type"], event["target"]
            if kind == "node_down":
                up[target] = False
                hit = [a for a in allocations if a["node"] == target]
            elif kind == "volume_unbind":
                bound[target] = False
                hit = [a for a in allocations if target in a["volumes"]]
            elif kind == "node_up":
                up[target] = True
                continue
            elif kind == "volume_bind":
                bound[target] = True
                continue
            else:
                raise ValueError(f"未知事件类型: {kind}")
            for alloc in hit:
                allocations.remove(alloc)
                pending_evict[alloc["job"]] = {
                    "tick_evicted": tick,
                    "from_node": alloc["node"],
                    "cause": kind,
                }
        allocated_ids = {a["job"] for a in allocations}
        waiting = [
            j for j in jobs
            if j.job_id not in finished and j.job_id not in allocated_ids
        ]
        node_used, vol_used = _usage(allocations, tick)
        queue = sorted(
            (j for j in waiting if j.submit_tick <= tick),
            key=lambda j: (-j.priority, j.submit_tick, j.index),
        )
        for job in queue:
            chosen = None
            for name in sorted(node_defs):
                if not up[name]:
                    continue
                node = node_defs[name]
                used = node_used.get(name, {"cores_mc": 0, "mem_mib": 0})
                if used["cores_mc"] + job.cpu_mc > node.cores_mc:
                    continue
                if used["mem_mib"] + job.mem_mib > node.mem_mib:
                    continue
                if _mountable(node, bound, vol_used, vol_defs, job):
                    chosen = name
                    break
            if chosen is None:
                has_mountable_node = any(
                    up[name]
                    and _mountable(node_defs[name], bound, vol_used, vol_defs, job)
                    for name in sorted(node_defs)
                )
                category = (
                    "INSUFFICIENT_CAPACITY"
                    if has_mountable_node
                    else "VOLUME_UNMOUNTABLE"
                )
                rejected.setdefault(job.job_id, []).append((tick, category))
                continue
            allocations.append(
                {
                    "job": job.job_id,
                    "node": chosen,
                    "start": tick,
                    "end": tick + job.duration,
                    "cpu_mc": job.cpu_mc,
                    "mem_mib": job.mem_mib,
                    "volumes": tuple(job.volumes),
                }
            )
            admitted[job.job_id] = (tick, chosen)
            node_used, vol_used = _usage(allocations, tick)
            if job.job_id in pending_evict:
                record = pending_evict.pop(job.job_id)
                record["tick_reallocated"] = tick
                record["to_node"] = chosen
                record["conclusion"] = "reallocated"
                realloc.append(record)
        tick += 1
    for _job_id, record in sorted(pending_evict.items()):
        record["tick_reallocated"] = None
        record["to_node"] = None
        record["conclusion"] = "no_node_available"
        realloc.append(record)
    return {"admitted": admitted, "rejected": rejected, "reallocations": realloc}


def cross_check(jobs, tick_logs, reference):
    """把主引擎逐时刻日志与参考调度器结论逐作业核对，返回不一致列表。"""
    main_admitted = {}
    main_rejected = {}
    for tick in sorted(tick_logs):
        for entry in tick_logs[tick]["admitted"]:
            main_admitted[entry["job_id"]] = (tick, entry["node"])
        for entry in tick_logs[tick]["rejections"]:
            main_rejected.setdefault(entry["job_id"], []).append(
                (tick, entry["category"])
            )
    mismatches = []
    for job in jobs:
        job_id = job.job_id
        if main_admitted.get(job_id) != reference["admitted"].get(job_id):
            mismatches.append(
                {
                    "job_id": job_id,
                    "kind": "admission",
                    "main": main_admitted.get(job_id),
                    "reference": reference["admitted"].get(job_id),
                }
            )
        if main_rejected.get(job_id, []) != reference["rejected"].get(job_id, []):
            mismatches.append(
                {
                    "job_id": job_id,
                    "kind": "rejection",
                    "main": main_rejected.get(job_id, []),
                    "reference": reference["rejected"].get(job_id, []),
                }
            )
    return mismatches
