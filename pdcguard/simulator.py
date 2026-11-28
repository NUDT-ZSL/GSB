"""治理仿真器：令牌桶限流 + 熔断 + 降级 + 有序恢复（业务要求 2/3/4/5/7）。"""

from . import generator
from .model import GEAR0, PRIORITY_CLASSES

SNAPSHOT_VERSION = 1


def new_node_state(chain):
    state = {}
    for nid in chain["topo"]:
        state[nid] = {
            "tokens": float(chain["nodes"][nid]["rate_limit"]["capacity"]),
            "breaker": "CLOSED",
            "window": [],
            "stable_streak": 0,
            "gear": 0,
            "ticks_in_open": 0,
            "gear_before_recovery": 0,
            "ho_done": 0,
            "ho_success": 0,
            "pending": [],
        }
    return state


def new_metrics(chain):
    return {
        "nodes": {nid: {"arrived": 0, "admitted": 0, "rejected": 0, "degraded": 0,
                        "completed": 0, "failures": 0, "timeouts": 0}
                  for nid in chain["topo"]},
        "priority": {"arrived": 0, "admitted": 0, "success": 0},
        "reduction": {nid: 0 for nid in chain["topo"]},
    }


class Simulator:
    """逐逻辑时刻推进的治理仿真器，状态可整体快照/恢复。"""

    def __init__(self, chain, scenario, state=None, metrics=None):
        self.chain = chain
        self.scenario = scenario
        self.state = state if state is not None else new_node_state(chain)
        self.metrics = metrics if metrics is not None else new_metrics(chain)

    def to_snapshot(self, next_tick, fingerprint):
        return {
            "version": SNAPSHOT_VERSION,
            "fingerprint": fingerprint,
            "next_tick": next_tick,
            "state": self.state,
            "metrics": self.metrics,
        }

    @classmethod
    def from_snapshot(cls, chain, scenario, snap):
        return cls(chain, scenario, state=snap["state"], metrics=snap["metrics"])

    def step(self, tick):
        """推进一个逻辑时刻，返回逐环节决策记录列表。"""
        arrivals = {nid: [] for nid in self.chain["topo"]}
        for nid in self.chain["entries"]:
            arrivals[nid].extend(generator.entry_arrivals(self.scenario, nid, tick))
        for nid in self.chain["topo"]:
            arrivals[nid].extend(self.state[nid]["pending"])
            self.state[nid]["pending"] = []
        records = []
        for nid in self.chain["topo"]:
            records.append(self._process_node(nid, tick, arrivals[nid]))
        return records

    def _gear_conf(self, nid):
        st = self.state[nid]
        if st["breaker"] == "OPEN" and st["gear"] >= 1:
            gears = self.chain["nodes"][nid]["degrade"]["gears"]
            if gears:
                return gears[min(st["gear"], len(gears)) - 1]
        return GEAR0

    def _process_node(self, nid, tick, queue):
        node = self.chain["nodes"][nid]
        st = self.state[nid]
        rl, br, dg = node["rate_limit"], node["breaker"], node["degrade"]
        events = []

        gear_conf = self._gear_conf(nid)
        eff_rate = rl["rate"] * gear_conf["limit_factor"]
        st["tokens"] = min(float(rl["capacity"]), st["tokens"] + eff_rate)

        priority = [req for req in queue if req[1] in PRIORITY_CLASSES]
        normal = [req for req in queue if req[1] == "normal"]

        degraded = []
        candidates = list(priority)
        if st["breaker"] == "OPEN":
            ratio = gear_conf["sample_ratio"]
            for req in normal:
                if generator.sample_pass(self.scenario["seed"], nid, req[0], ratio):
                    candidates.append(req)
                else:
                    degraded.append(req)
        else:
            candidates.extend(normal)

        quota = None
        if st["breaker"] == "HALF_OPEN":
            quota = br["half_open_probes"] - st["ho_done"]

        admitted, rejected, probe_ids = [], [], set()
        reserved = rl["reserved"]
        for req_id, cls in candidates:
            is_priority = cls in PRIORITY_CLASSES
            if quota is not None and quota <= 0 and not is_priority:
                rejected.append({"id": req_id, "cls": cls, "reason": "half_open_quota"})
                continue
            if is_priority:
                allowed = st["tokens"] >= 1.0
            else:
                allowed = st["tokens"] - 1.0 >= reserved
            if allowed:
                st["tokens"] -= 1.0
                admitted.append((req_id, cls))
                if quota is not None and quota > 0:
                    quota -= 1
                    probe_ids.add(req_id)
            else:
                rejected.append({"id": req_id, "cls": cls, "reason": "token"})

        completed = failures = timeouts = 0
        success_by_class = {cls: 0 for cls in ("gateway", "fee_control", "normal")}
        arrived_by_class = {cls: 0 for cls in success_by_class}
        for _, cls in queue:
            arrived_by_class[cls] += 1
        probe_outcomes = []
        load = len(admitted)
        for req_id, cls in admitted:
            out = generator.request_outcome(self.scenario, self.chain, nid, tick, req_id, load)
            completed += 1
            failures += 1 if out["failure"] else 0
            timeouts += 1 if out["timeout"] else 0
            if req_id in probe_ids:
                probe_outcomes.append(out)
            if not out["failure"] and not out["timeout"]:
                success_by_class[cls] += 1
                for downstream in self.chain["downstream"][nid]:
                    self.state[downstream]["pending"].append([req_id, cls])

        reduction = {}
        for _req_id, _cls in degraded:
            for downstream in self.chain["downstream"][nid]:
                reduction[downstream] = reduction.get(downstream, 0) + 1
                self.metrics["reduction"][downstream] += 1

        st["window"].append([completed, failures, timeouts])
        if len(st["window"]) > br["window"]:
            st["window"].pop(0)
        win_completed = sum(item[0] for item in st["window"])
        win_failures = sum(item[1] for item in st["window"])
        win_timeouts = sum(item[2] for item in st["window"])
        fail_rate = win_failures / win_completed if win_completed else 0.0
        timeout_rate = win_timeouts / win_completed if win_completed else 0.0

        if st["breaker"] == "CLOSED":
            if win_completed > 0 and (fail_rate > br["failure_threshold"]
                                      or timeout_rate > br["timeout_threshold"]):
                st["breaker"] = "OPEN"
                st["ticks_in_open"] = 0
                st["stable_streak"] = 0
                st["gear"] = 1 if dg["gears"] else 0
                events.append({
                    "type": "breaker_open",
                    "evidence": {
                        "window_completed": win_completed,
                        "window_failures": win_failures,
                        "window_timeouts": win_timeouts,
                        "failure_rate": round(fail_rate, 6),
                        "timeout_rate": round(timeout_rate, 6),
                        "failure_threshold": br["failure_threshold"],
                        "timeout_threshold": br["timeout_threshold"],
                    },
                })
                if st["gear"]:
                    events.append({"type": "gear_switch", "gear": st["gear"],
                                   "affected": [req[0] for req in degraded]})
        elif st["breaker"] == "OPEN":
            st["ticks_in_open"] += 1
            if failures == 0 and timeouts == 0:
                st["stable_streak"] += 1
            else:
                st["stable_streak"] = 0
            gears = dg["gears"]
            if gears and st["gear"] < len(gears) \
                    and st["ticks_in_open"] % dg["gear_escalate_ticks"] == 0:
                st["gear"] += 1
                events.append({"type": "gear_switch", "gear": st["gear"],
                               "affected": [req[0] for req in degraded]})
            if st["stable_streak"] >= br["stable_ticks"] \
                    and fail_rate < br["recover_threshold"]:
                st["gear_before_recovery"] = st["gear"]
                events.append({
                    "type": "limit_lifted",
                    "from_gear": st["gear"],
                    "evidence": {
                        "stable_streak": st["stable_streak"],
                        "stable_ticks": br["stable_ticks"],
                        "failure_rate": round(fail_rate, 6),
                        "recover_threshold": br["recover_threshold"],
                    },
                })
                st["gear"] = 0
                st["breaker"] = "HALF_OPEN"
                st["ho_done"] = 0
                st["ho_success"] = 0
                events.append({"type": "half_open", "probes": br["half_open_probes"]})
        elif st["breaker"] == "HALF_OPEN":
            st["ho_done"] += len(probe_outcomes)
            probe_failed = any(o["failure"] or o["timeout"] for o in probe_outcomes)
            st["ho_success"] += sum(
                1 for o in probe_outcomes if not o["failure"] and not o["timeout"])
            if probe_failed:
                st["breaker"] = "OPEN"
                st["gear"] = st["gear_before_recovery"]
                st["ticks_in_open"] = 0
                st["stable_streak"] = 0
                events.append({"type": "half_open_failed",
                               "restore_gear": st["gear"]})
            elif st["ho_success"] >= br["half_open_success"]:
                st["breaker"] = "CLOSED"
                events.append({"type": "breaker_closed",
                               "probe_successes": st["ho_success"]})

        node_metrics = self.metrics["nodes"][nid]
        node_metrics["arrived"] += len(queue)
        node_metrics["admitted"] += len(admitted)
        node_metrics["rejected"] += len(rejected)
        node_metrics["degraded"] += len(degraded)
        node_metrics["completed"] += completed
        node_metrics["failures"] += failures
        node_metrics["timeouts"] += timeouts
        for req_id, cls in queue:
            if cls in PRIORITY_CLASSES:
                self.metrics["priority"]["arrived"] += 1
        for req_id, cls in admitted:
            if cls in PRIORITY_CLASSES:
                self.metrics["priority"]["admitted"] += 1
        for cls in PRIORITY_CLASSES:
            self.metrics["priority"]["success"] += success_by_class[cls]

        return {
            "tick": tick,
            "node": nid,
            "arrived": [req[0] for req in queue],
            "arrived_by_class": arrived_by_class,
            "admitted": [req[0] for req in admitted],
            "rejected": rejected,
            "degraded": [req[0] for req in degraded],
            "tokens": round(st["tokens"], 6),
            "breaker": st["breaker"],
            "gear": st["gear"],
            "completed": completed,
            "failures": failures,
            "timeouts": timeouts,
            "success_by_class": success_by_class,
            "window": {
                "completed": win_completed,
                "failures": win_failures,
                "timeouts": win_timeouts,
                "failure_rate": round(fail_rate, 6),
                "timeout_rate": round(timeout_rate, 6),
            },
            "reduction": reduction,
            "events": events,
        }
