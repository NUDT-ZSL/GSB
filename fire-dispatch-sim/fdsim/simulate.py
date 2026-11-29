"""分段流水线离散仿真（整数逻辑步，非抢占并发模型）。

模型：每个仿真步长为 health.period 秒。分段 s 在步 k 的可用能力（并发槽位）
  slots(s, k) = capacity[s] * min(该段各链路健康值@k) // 100 （整数向下取整）
每起警情在分段 s 的服务需求为其实测段耗时（秒）；在役警情每步推进 period 秒，
剩余服务时间耗尽即在步末完成。槽位仅限制新开工，在役不可抢占。
降级动作：图传段服务时间乘以声明系数（向上取整）。
分流动作：劣化最重分段的部分警情（按警情编号 CRC 确定性选取）改道备用通道，
备用通道槽位为 backup_capacity 且健康视为 100。

守恒约束（每段）：backlog_end - backlog_start == arrivals - processed，
其中积压 = 排队 + 在役；另报告待办积分（逐步积压求和）。
模拟前后总到达量一致（分流只是改道，不增减到达）。
"""

import math
import zlib
from collections import deque

from .health import health_at
from .loader import SEGMENT_BOUNDS, SEGMENTS


def _measured_durations(flow):
    times = flow["times"]
    return {
        seg: times[end] - times[start]
        for seg, (start, end) in SEGMENT_BOUNDS.items()
    }


class _Channel:
    """单通道（主链路某分段或备用通道）的排队与在役状态。"""

    def __init__(self):
        self.queue = deque()
        self.in_service = []  # 元素: [inc_id, entry, remaining]
        self.arrivals = 0
        self.processed = 0
        self.max_backlog = 0
        self.backlog_integral = 0

    def backlog(self):
        return len(self.queue) + len(self.in_service)


def simulate(flows, topology, health, policy, action="keep", divert_seg=None):
    """对有效警情列表执行流水线仿真，返回逐警情分段时效与守恒账目。"""
    period = health["period"]
    n_steps = health["steps"]
    samples = health["samples"]
    cap_max = policy["capacity"]
    seg_links = {s: topology["segments"][s]["links"] for s in SEGMENTS}
    degrade_factor = policy["degrade_factor"]
    ratio = policy["divert_ratio"] if action == "divert" else 0.0
    backup_slots = policy.get("backup_capacity", cap_max["feedback"])

    measured = {f["id"]: _measured_durations(f) for f in flows}
    channels = {s: _Channel() for s in SEGMENTS}
    backup = _Channel()
    results = {
        f["id"]: {
            "segments": {},
            "total": None,
            "diverted": False,
            "t_receive": f["times"]["t_receive"],
        }
        for f in flows
    }
    counters = {"diverted": 0}
    cap_min = {s: None for s in SEGMENTS}
    cap_sum = {s: 0 for s in SEGMENTS}

    def is_diverted(inc_id):
        return (zlib.crc32(inc_id.encode("utf-8")) % 100) < ratio * 100

    def service_time(seg, inc_id):
        base = measured[inc_id][seg]
        if action == "degrade" and seg == "feedback":
            return int(math.ceil(base * degrade_factor))
        return base

    def route(seg_index, inc_id, entry):
        seg = SEGMENTS[seg_index]
        if action == "divert" and seg == divert_seg and is_diverted(inc_id):
            counters["diverted"] += 1
            results[inc_id]["diverted"] = True
            backup.arrivals += 1
            backup.queue.append((inc_id, entry))
        else:
            channels[seg].arrivals += 1
            channels[seg].queue.append((inc_id, entry))

    def seg_health(seg, step):
        return min(health_at(samples[link], step) for link in seg_links[seg])

    def advance(channel, slots, seg, si, t1, service_fn):
        while channel.queue and len(channel.in_service) < slots:
            inc_id, entry = channel.queue.popleft()
            channel.in_service.append([inc_id, entry, service_fn(seg, inc_id)])
        still = []
        for inc_id, entry, remaining in channel.in_service:
            remaining -= period
            if remaining > 0:
                still.append([inc_id, entry, remaining])
                continue
            channel.processed += 1
            results[inc_id]["segments"][seg] = t1 - entry
            if si + 1 < len(SEGMENTS):
                route(si + 1, inc_id, t1)
            else:
                results[inc_id]["total"] = t1 - results[inc_id]["t_receive"]
        channel.in_service = still

    pending = sorted(flows, key=lambda f: (f["times"]["t_receive"], f["id"]))
    ptr = 0
    for step in range(n_steps):
        t1 = (step + 1) * period
        while ptr < len(pending) and pending[ptr]["times"]["t_receive"] < t1:
            flow = pending[ptr]
            route(0, flow["id"], flow["times"]["t_receive"])
            ptr += 1
        for si, seg in enumerate(SEGMENTS):
            slots = cap_max[seg] * seg_health(seg, step) // 100
            cap_min[seg] = slots if cap_min[seg] is None else min(cap_min[seg], slots)
            cap_sum[seg] += slots
            advance(channels[seg], slots, seg, si, t1, service_time)
            if action == "divert" and seg == divert_seg:
                advance(backup, backup_slots, seg, si, t1,
                        lambda s, i: measured[i][s])
            channel = channels[seg]
            channel.max_backlog = max(channel.max_backlog, channel.backlog())
            channel.backlog_integral += channel.backlog()
        if action == "divert":
            backup.max_backlog = max(backup.max_backlog, backup.backlog())
            backup.backlog_integral += backup.backlog()

    conservation = {}
    balanced_all = True
    for seg in SEGMENTS:
        channel = channels[seg]
        arr = channel.arrivals
        proc = channel.processed
        backlog_end = channel.backlog()
        integral = channel.backlog_integral
        if seg == divert_seg and action == "divert":
            arr += backup.arrivals
            proc += backup.processed
            backlog_end += backup.backlog()
            integral += backup.backlog_integral
        balanced = backlog_end == arr - proc
        balanced_all = balanced_all and balanced
        conservation[seg] = {
            "arrivals": arr,
            "processed": proc,
            "backlog_start": 0,
            "backlog_end": backlog_end,
            "backlog_integral": integral,
            "balanced": balanced,
        }

    unfinished = sorted(inc_id for inc_id, r in results.items() if r["total"] is None)
    capacity_stats = {
        seg: {
            "min_slots_per_step": cap_min[seg],
            "avg_slots_per_step": round(cap_sum[seg] / n_steps, 4),
            "max_backlog": channels[seg].max_backlog,
        }
        for seg in SEGMENTS
    }
    return {
        "action": action,
        "results": results,
        "unfinished": unfinished,
        "diverted_count": counters["diverted"],
        "conservation": conservation,
        "conservation_balanced": balanced_all,
        "capacity_stats": capacity_stats,
    }


def simulated_rate(sim_results, valid_flows, time_limits):
    """仿真总时长对照时效上限的达标率（仅统计已完成警情）。"""
    finished = 0
    on_time = 0
    for inc_id, res in sim_results["results"].items():
        if res["total"] is None:
            continue
        finished += 1
        level = valid_flows[inc_id]["level"]
        if res["total"] <= time_limits[level]:
            on_time += 1
    return {
        "finished": finished,
        "on_time": on_time,
        "on_time_rate": round(on_time / finished, 6) if finished else None,
    }
