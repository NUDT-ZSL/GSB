"""固定种子确定性生成器（业务要求 8）。

请求到达流、成败与毫秒时延均为 (seed, 环节, 时刻, 请求标识) 的纯函数，
因此推进中断后按快照续算时无需保存随机数状态即可逐时刻复算。
"""

import json
import random

from . import errors
from .model import REQUEST_CLASSES

EVENT_TYPES = ("failure_spike", "latency_spike", "load_surge")


class ScenarioInputError(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(errors.format_error(code, message))


def load_scenario(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise ScenarioInputError(errors.E_SCENARIO, "场景文件读取或解析失败: {}".format(exc))
    if not isinstance(data, dict):
        raise ScenarioInputError(errors.E_SCENARIO, "场景文件须为 JSON 对象")
    return data


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_scenario(scenario, chain):
    """校验场景参数与注入事件，返回错误清单（业务码 + 消息）。"""
    err = []

    def bad(code, msg):
        err.append({"code": code, "message": msg})

    seed = scenario.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        bad(errors.E_SCENARIO, "seed 须为整数")
    ticks = scenario.get("ticks")
    if not isinstance(ticks, int) or isinstance(ticks, bool) or ticks <= 0:
        bad(errors.E_SCENARIO, "ticks 须为正整数")
        ticks = None

    arrivals = scenario.get("arrivals")
    if not isinstance(arrivals, dict):
        bad(errors.E_SCENARIO, "arrivals 配置段缺失或非法")
        arrivals = {}
    for cls in REQUEST_CLASSES:
        bounds = arrivals.get(cls)
        ok = isinstance(bounds, list) and len(bounds) == 2 \
            and all(isinstance(b, int) and not isinstance(b, bool) and b >= 0 for b in bounds) \
            and bounds[0] <= bounds[1]
        if not ok:
            bad(errors.E_SCENARIO, "arrivals.{} 须为 [下界, 上界] 非负整数对".format(cls))

    for key in ("base_latency_ms", "timeout_ms"):
        if not _is_num(scenario.get(key)) or scenario.get(key, 0) <= 0:
            bad(errors.E_SCENARIO, "{} 须为正数".format(key))
    if not _is_num(scenario.get("base_failure")) \
            or not 0.0 <= scenario.get("base_failure", 1.0) <= 1.0:
        bad(errors.E_SCENARIO, "base_failure 须取值于 [0,1]")
    if "overload_failure" in scenario:
        if not _is_num(scenario.get("overload_failure")) or scenario["overload_failure"] < 0:
            bad(errors.E_SCENARIO, "overload_failure 须为非负数")

    node_ids = set(chain["nodes"]) if chain else set()
    events = scenario.get("events", [])
    if not isinstance(events, list):
        bad(errors.E_EVENT, "events 须为数组")
        events = []
    for index, event in enumerate(events):
        tag = "events[{}]".format(index)
        if not isinstance(event, dict):
            bad(errors.E_EVENT, "{} 须为对象".format(tag))
            continue
        etype = event.get("type")
        if etype not in EVENT_TYPES:
            bad(errors.E_EVENT, "{} 类型 {!r} 非法，须为 {}".format(tag, etype, EVENT_TYPES))
            continue
        node = event.get("node")
        if node not in node_ids:
            bad(errors.E_EVENT, "{} 引用了未知环节 {!r}".format(tag, node))
        start, end = event.get("start"), event.get("end")
        bounds_ok = isinstance(start, int) and isinstance(end, int) \
            and not isinstance(start, bool) and not isinstance(end, bool)
        if not bounds_ok or start < 0 or start > end:
            bad(errors.E_EVENT, "{} 的 [start, end] 须满足 0<=start<=end".format(tag))
        elif ticks is not None and end >= ticks:
            bad(errors.E_EVENT, "{} 的 end={} 超出推进时刻范围 ticks={}".format(tag, end, ticks))
        if etype == "failure_spike":
            if not _is_num(event.get("failure")) or not 0.0 <= event.get("failure", 2.0) <= 1.0:
                bad(errors.E_EVENT, "{} 的 failure 须取值于 [0,1]".format(tag))
        elif etype == "latency_spike":
            if not _is_num(event.get("latency_ms")) or event.get("latency_ms", 0) <= 0:
                bad(errors.E_EVENT, "{} 的 latency_ms 须为正数".format(tag))
        elif etype == "load_surge":
            if not _is_num(event.get("multiplier")) or event.get("multiplier", 0) < 1:
                bad(errors.E_EVENT, "{} 的 multiplier 须不小于 1".format(tag))
    return err


def active_events(scenario, nid, tick):
    """汇总该时刻作用于环节的注入事件。"""
    failure, latency, surge = 0.0, 0.0, 1.0
    for event in scenario.get("events", []):
        if event.get("node") != nid:
            continue
        if not event.get("start", 0) <= tick <= event.get("end", -1):
            continue
        if event["type"] == "failure_spike":
            failure = max(failure, event["failure"])
        elif event["type"] == "latency_spike":
            latency = max(latency, event["latency_ms"])
        elif event["type"] == "load_surge":
            surge = max(surge, event["multiplier"])
    return {"failure": failure, "latency_ms": latency, "surge": surge}


def entry_arrivals(scenario, nid, tick):
    """入口环节外部到达流，产出 (请求标识, 业务类别) 列表。"""
    rng = random.Random("{}|arr|{}|{}".format(scenario["seed"], nid, tick))
    surge = active_events(scenario, nid, tick)["surge"]
    out = []
    for cls in REQUEST_CLASSES:
        lo, hi = scenario["arrivals"][cls]
        count = rng.randint(lo, hi)
        if cls == "normal":
            count = int(count * surge)
        for index in range(count):
            out.append(("{}:{}:{}:{}".format(nid, tick, cls, index), cls))
    return out


def request_outcome(scenario, chain, nid, tick, req_id, load):
    """单请求在环节的成败与毫秒时延（纯函数，可复算）。"""
    node = chain["nodes"][nid]
    ref = max(1.0, float(node["rate_limit"]["capacity"]))
    over = max(0.0, load / ref - 1.0)
    mods = active_events(scenario, nid, tick)
    fail_p = scenario["base_failure"] + mods["failure"] \
        + scenario.get("overload_failure", 0.3) * over
    fail_p = min(1.0, fail_p)
    rng = random.Random("{}|out|{}|{}|{}".format(scenario["seed"], nid, tick, req_id))
    failure = rng.random() < fail_p
    base_latency = scenario["base_latency_ms"] + mods["latency_ms"]
    latency = base_latency * (1.0 + 3.0 * over) * rng.uniform(0.8, 1.2)
    timeout = latency > scenario["timeout_ms"]
    return {"failure": failure, "timeout": timeout, "latency_ms": round(latency, 3)}


def sample_pass(seed, nid, req_id, ratio):
    """降级降采样判定（纯函数）。"""
    rng = random.Random("{}|sample|{}|{}".format(seed, nid, req_id))
    return rng.random() < ratio


def generate_chain(seed):
    """确定性生成链路声明样本。"""
    rng = random.Random("{}|chain".format(seed))
    ids = ["master", "front", "parse", "store", "marketing"]
    names = ["采集主站", "前置通信", "规约解析", "计量数据入库", "营销接口"]
    nodes = []
    for index, nid in enumerate(ids):
        rate = rng.randint(8, 14)
        nodes.append({
            "id": nid,
            "name": names[index],
            "depends_on": [ids[index - 1]] if index else [],
            "rate_limit": {"rate": rate, "capacity": rate * 2, "reserved": rng.randint(1, 3)},
            "breaker": {
                "window": rng.randint(3, 5),
                "failure_threshold": 0.5,
                "timeout_threshold": 0.6,
                "half_open_probes": 3,
                "half_open_success": 2,
                "recover_threshold": 0.2,
                "stable_ticks": 3,
            },
            "degrade": {
                "gear_escalate_ticks": 4,
                "gears": [
                    {"level": 1, "sample_ratio": 0.5, "limit_factor": 0.7},
                    {"level": 2, "sample_ratio": 0.25, "limit_factor": 0.4},
                    {"level": 3, "sample_ratio": 0.05, "limit_factor": 0.2},
                ],
            },
        })
    return {"chain_id": "pdc-chain-{:06d}".format(seed % 1000000), "nodes": nodes}


def generate_scenario(seed, ticks):
    """确定性生成场景样本（含边界事件注入）。"""
    return {
        "seed": seed,
        "ticks": ticks,
        "arrivals": {"gateway": [1, 3], "fee_control": [1, 2], "normal": [6, 14]},
        "base_latency_ms": 20,
        "timeout_ms": 200,
        "base_failure": 0.02,
        "overload_failure": 0.3,
        "events": [
            {"type": "load_surge", "node": "master",
             "start": ticks // 6, "end": ticks // 6 + 8, "multiplier": 3},
            {"type": "failure_spike", "node": "parse",
             "start": ticks // 2, "end": ticks // 2 + 6, "failure": 0.8},
            {"type": "latency_spike", "node": "store",
             "start": 3 * ticks // 4, "end": 3 * ticks // 4 + 5, "latency_ms": 400},
        ],
    }
