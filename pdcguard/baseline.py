"""朴素直通基线：不限流、不熔断、不降级（对照组）。"""

from . import generator
from .model import PRIORITY_CLASSES


def run_baseline(chain, scenario):
    """逐时刻直通推进，返回与治理轨迹同构的记录列表及账目。"""
    pending = {nid: [] for nid in chain["topo"]}
    metrics = {
        "nodes": {nid: {"arrived": 0, "admitted": 0, "completed": 0,
                        "failures": 0, "timeouts": 0}
                  for nid in chain["topo"]},
        "priority": {"arrived": 0, "admitted": 0, "success": 0},
    }
    records = []
    for tick in range(scenario["ticks"]):
        arrivals = {nid: [] for nid in chain["topo"]}
        for nid in chain["entries"]:
            arrivals[nid].extend(generator.entry_arrivals(scenario, nid, tick))
        for nid in chain["topo"]:
            arrivals[nid].extend(pending[nid])
            pending[nid] = []
        for nid in chain["topo"]:
            queue = arrivals[nid]
            load = len(queue)
            completed = failures = timeouts = 0
            success_by_class = {cls: 0 for cls in ("gateway", "fee_control", "normal")}
            arrived_by_class = {cls: 0 for cls in success_by_class}
            for _req_id, cls in queue:
                arrived_by_class[cls] += 1
            for req_id, cls in queue:
                out = generator.request_outcome(scenario, chain, nid, tick, req_id, load)
                completed += 1
                failures += 1 if out["failure"] else 0
                timeouts += 1 if out["timeout"] else 0
                if not out["failure"] and not out["timeout"]:
                    success_by_class[cls] += 1
                    for downstream in chain["downstream"][nid]:
                        pending[downstream].append([req_id, cls])
            node_metrics = metrics["nodes"][nid]
            node_metrics["arrived"] += len(queue)
            node_metrics["admitted"] += len(queue)
            node_metrics["completed"] += completed
            node_metrics["failures"] += failures
            node_metrics["timeouts"] += timeouts
            for cls in PRIORITY_CLASSES:
                metrics["priority"]["arrived"] += arrived_by_class[cls]
                metrics["priority"]["admitted"] += arrived_by_class[cls]
                metrics["priority"]["success"] += success_by_class[cls]
            records.append({
                "tick": tick,
                "node": nid,
                "arrived": [req[0] for req in queue],
                "arrived_by_class": arrived_by_class,
                "admitted": [req[0] for req in queue],
                "rejected": [],
                "degraded": [],
                "tokens": None,
                "breaker": "NONE",
                "gear": 0,
                "completed": completed,
                "failures": failures,
                "timeouts": timeouts,
                "success_by_class": success_by_class,
                "events": [],
            })
    return records, metrics
