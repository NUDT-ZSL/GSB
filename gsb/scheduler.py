"""核心调度引擎：逐逻辑时刻的准入裁决、首次适配放置、占用账目与故障重安置。

每个逻辑时刻的处理顺序固定为：完成结算、事件应用、准入裁决。
"""
from __future__ import annotations

import copy

CATEGORY_CAPACITY = "INSUFFICIENT_CAPACITY"
CATEGORY_VOLUME = "VOLUME_UNMOUNTABLE"


class SimState:
    """调度可变状态；作业/节点/存储卷定义为静态引用。"""

    def __init__(self, jobs, nodes, volumes):
        self.job_defs = {j.job_id: j for j in jobs}
        self.nodes = {n.name: n for n in nodes}
        self.volumes = {v.name: v for v in volumes}
        self.node_up = {n.name: True for n in nodes}
        self.node_used = {
            n.name: {"cores_mc": 0, "mem_mib": 0} for n in nodes
        }
        self.vol_bound = {v.name: True for v in volumes}
        self.vol_used = {v.name: 0 for v in volumes}
        self.status = {j.job_id: "pending" for j in jobs}
        self.running = {}
        self.placements = {}
        self.rejection_log = []
        self.reallocations = []
        self.open_realloc = {}


def snapshot_state(state):
    return {
        "node_up": dict(state.node_up),
        "node_used": copy.deepcopy(state.node_used),
        "vol_bound": dict(state.vol_bound),
        "vol_used": dict(state.vol_used),
        "status": dict(state.status),
        "running": dict(state.running),
        "placements": copy.deepcopy(state.placements),
        "rejection_log": copy.deepcopy(state.rejection_log),
        "reallocations": copy.deepcopy(state.reallocations),
        "open_realloc": copy.deepcopy(state.open_realloc),
    }


def restore_state(template, jobs, snapshot):
    """以 template 的静态台账和 jobs 作业定义，把可变状态回滚到快照。"""
    state = SimState(jobs, template.nodes.values(), template.volumes.values())
    for key, value in snapshot.items():
        setattr(state, key, copy.deepcopy(value))
    return state


def _allocate(state, job, node_name, tick):
    used = state.node_used[node_name]
    used["cores_mc"] += job.cpu_mc
    used["mem_mib"] += job.mem_mib
    for vol in job.volumes:
        state.vol_used[vol] += 1
    state.running[job.job_id] = (node_name, tick, tick + job.duration)
    state.status[job.job_id] = "running"
    state.placements.setdefault(job.job_id, []).append(
        (node_name, tick, tick + job.duration)
    )


def _release(state, job_id):
    node_name = state.running[job_id][0]
    job = state.job_defs[job_id]
    used = state.node_used[node_name]
    used["cores_mc"] -= job.cpu_mc
    used["mem_mib"] -= job.mem_mib
    for vol in job.volumes:
        state.vol_used[vol] -= 1
    del state.running[job_id]


def _evict(state, job_id, tick, cause):
    node_name = state.running[job_id][0]
    _release(state, job_id)
    state.status[job_id] = "reallocating"
    state.open_realloc[job_id] = {
        "job_id": job_id,
        "tick_evicted": tick,
        "from_node": node_name,
        "cause": cause,
    }


def _apply_event(state, event, tick, log):
    kind, target = event["type"], event["target"]
    log["events"].append(dict(event))
    if kind == "node_down":
        state.node_up[target] = False
        for job_id in sorted(list(state.running)):
            if state.running[job_id][0] == target:
                _evict(state, job_id, tick, "node_down")
                log["evicted"].append(job_id)
    elif kind == "node_up":
        state.node_up[target] = True
    elif kind == "volume_unbind":
        state.vol_bound[target] = False
        for job_id in sorted(list(state.running)):
            if target in state.job_defs[job_id].volumes:
                _evict(state, job_id, tick, "volume_unbind")
                log["evicted"].append(job_id)
    elif kind == "volume_bind":
        state.vol_bound[target] = True
    else:
        raise ValueError(f"未知事件类型: {kind}")


def _volume_ok(state, node, job):
    for vol in job.volumes:
        if vol not in node.volumes:
            return False
        if not state.vol_bound.get(vol, False):
            return False
        if state.vol_used[vol] + 1 > state.volumes[vol].max_attachments:
            return False
    return True


def first_fit(state, job):
    """首次适配：按节点名升序，返回第一个满足容量与挂载约束的在线节点。"""
    for name in sorted(state.nodes):
        if not state.node_up[name]:
            continue
        node = state.nodes[name]
        used = state.node_used[name]
        if used["cores_mc"] + job.cpu_mc > node.cores_mc:
            continue
        if used["mem_mib"] + job.mem_mib > node.mem_mib:
            continue
        if not _volume_ok(state, node, job):
            continue
        return name
    return None


def rejection_category(state, job):
    """拒绝原因分类：存在可挂载的在线节点则为容量不足，否则为存储卷不可挂载。"""
    for name in sorted(state.nodes):
        if not state.node_up[name]:
            continue
        if _volume_ok(state, state.nodes[name], job):
            return CATEGORY_CAPACITY
    return CATEGORY_VOLUME


def simulate(state, events_by_tick, t0, t_cap, snapshots=None):
    """从 t0 推进到没有待准入/运行中作业且没有未来事件为止，返回逐时刻日志。"""
    tick_logs = {}
    tick = t0
    while tick <= t_cap:
        has_work = (
            bool(state.running)
            or any(s in ("pending", "reallocating") for s in state.status.values())
            or any(tt >= tick for tt in events_by_tick)
        )
        if not has_work:
            break
        if snapshots is not None:
            snapshots[tick] = snapshot_state(state)
        log = {
            "tick": tick,
            "events": [],
            "evicted": [],
            "completions": [],
            "queue": [],
            "admitted": [],
            "rejections": [],
        }
        for job_id in sorted(list(state.running)):
            if state.running[job_id][2] == tick:
                _release(state, job_id)
                state.status[job_id] = "completed"
                log["completions"].append(job_id)
        for event in events_by_tick.get(tick, []):
            _apply_event(state, event, tick, log)
        candidates = sorted(
            (
                job
                for job in state.job_defs.values()
                if state.status[job.job_id] in ("pending", "reallocating")
                and job.submit_tick <= tick
            ),
            key=lambda j: j.queue_key,
        )
        for position, job in enumerate(candidates, 1):
            log["queue"].append(
                {
                    "job_id": job.job_id,
                    "position": position,
                    "queue_key": list(job.queue_key),
                }
            )
        for job in candidates:
            node_name = first_fit(state, job)
            if node_name is None:
                category = rejection_category(state, job)
                state.rejection_log.append(
                    {"tick": tick, "job_id": job.job_id, "category": category}
                )
                log["rejections"].append(
                    {"job_id": job.job_id, "category": category}
                )
                continue
            _allocate(state, job, node_name, tick)
            log["admitted"].append({"job_id": job.job_id, "node": node_name})
            if job.job_id in state.open_realloc:
                record = state.open_realloc.pop(job.job_id)
                record["tick_reallocated"] = tick
                record["to_node"] = node_name
                record["conclusion"] = "reallocated"
                state.reallocations.append(record)
        log["occupancy"] = {
            name: dict(used) for name, used in sorted(state.node_used.items())
        }
        log["volume_usage"] = dict(sorted(state.vol_used.items()))
        tick_logs[tick] = log
        tick += 1
    for job_id in sorted(state.open_realloc):
        record = state.open_realloc[job_id]
        record["tick_reallocated"] = None
        record["to_node"] = None
        record["conclusion"] = "no_node_available"
        state.reallocations.append(record)
    state.open_realloc = {}
    return tick_logs


def job_outcomes(state):
    """抽取逐作业结局，用于增量重算与全量重算比对。"""
    outcomes = {}
    for job_id in sorted(state.job_defs):
        outcomes[job_id] = {
            "status": state.status[job_id],
            "placements": [list(p) for p in state.placements.get(job_id, [])],
            "rejections": [
                [r["tick"], r["category"]]
                for r in state.rejection_log
                if r["job_id"] == job_id
            ],
            "reallocations": [
                [
                    r["tick_evicted"],
                    r["from_node"],
                    r["cause"],
                    r["tick_reallocated"],
                    r["to_node"],
                    r["conclusion"],
                ]
                for r in state.reallocations
                if r["job_id"] == job_id
            ],
        }
    return outcomes
