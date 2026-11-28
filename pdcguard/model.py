"""链路声明解析、校验与拓扑排序（业务要求 1）。"""

import json

from . import errors

GEAR0 = {"level": 0, "sample_ratio": 1.0, "limit_factor": 1.0}
PRIORITY_CLASSES = ("gateway", "fee_control")
REQUEST_CLASSES = PRIORITY_CLASSES + ("normal",)


class ChainInputError(Exception):
    """链路声明文件本身无法读取/解析时抛出。"""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(errors.format_error(code, message))


def load_chain(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise ChainInputError(errors.E_CHAIN_PARSE, "链路声明读取或解析失败: {}".format(exc))
    if not isinstance(data, dict):
        raise ChainInputError(errors.E_CHAIN_PARSE, "链路声明须为 JSON 对象")
    return data


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_pos_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _validate_node(node, err):
    nid = node.get("id")

    def bad(code, msg):
        err.append({"node": nid if isinstance(nid, str) else "<unknown>",
                    "code": code, "message": msg})

    rl = node.get("rate_limit")
    if not isinstance(rl, dict):
        bad(errors.E_NEGATIVE, "缺少 rate_limit 配置段")
        rl = {}
    for key in ("rate", "capacity", "reserved"):
        if not _is_num(rl.get(key)) or rl.get(key, 0) < 0:
            bad(errors.E_NEGATIVE, "rate_limit.{} 缺失、类型非法或为负".format(key))
    if _is_num(rl.get("reserved")) and _is_num(rl.get("capacity")) \
            and rl["reserved"] > rl["capacity"]:
        bad(errors.E_RESERVED, "预留令牌数 reserved 超过桶容量 capacity")

    br = node.get("breaker")
    if not isinstance(br, dict):
        bad(errors.E_NEGATIVE, "缺少 breaker 配置段")
        br = {}
    if not _is_pos_int(br.get("window")):
        bad(errors.E_NEGATIVE, "breaker.window 须为正整数")
    for key in ("failure_threshold", "timeout_threshold", "recover_threshold"):
        value = br.get(key)
        if not _is_num(value) or not 0.0 < value <= 1.0:
            bad(errors.E_THRESHOLD, "breaker.{} 须取值于 (0,1]，实际为 {!r}".format(key, value))
    probes = br.get("half_open_probes")
    success = br.get("half_open_success")
    if not _is_pos_int(probes):
        bad(errors.E_PROBES, "breaker.half_open_probes 须为正整数")
    if not _is_pos_int(success):
        bad(errors.E_PROBES, "breaker.half_open_success 须为正整数")
    elif _is_pos_int(probes) and success > probes:
        bad(errors.E_PROBES, "breaker.half_open_success 不得大于 half_open_probes")
    if not _is_pos_int(br.get("stable_ticks")):
        bad(errors.E_NEGATIVE, "breaker.stable_ticks 须为正整数")

    dg = node.get("degrade")
    if not isinstance(dg, dict):
        bad(errors.E_NEGATIVE, "缺少 degrade 配置段")
        dg = {}
    if not _is_pos_int(dg.get("gear_escalate_ticks")):
        bad(errors.E_NEGATIVE, "degrade.gear_escalate_ticks 须为正整数")
    gears = dg.get("gears")
    if gears is None:
        gears = []
    if not isinstance(gears, list):
        bad(errors.E_GEAR, "degrade.gears 须为数组")
        gears = []
    prev_ratio, prev_factor = None, None
    for index, gear in enumerate(gears):
        if not isinstance(gear, dict):
            bad(errors.E_GEAR, "降级档位第 {} 项须为对象".format(index + 1))
            continue
        if gear.get("level") != index + 1:
            bad(errors.E_GEAR, "降级档位 level 须从 1 开始连续递增，第 {} 项为 {!r}".format(
                index + 1, gear.get("level")))
        ratio = gear.get("sample_ratio")
        factor = gear.get("limit_factor")
        if not _is_num(ratio) or not 0.0 <= ratio < 1.0:
            bad(errors.E_GEAR, "档位 {} 的 sample_ratio 须取值于 [0,1)".format(gear.get("level")))
        elif prev_ratio is not None and ratio >= prev_ratio:
            bad(errors.E_GEAR, "降级档位 sample_ratio 须随档位单调递减")
        if not _is_num(factor) or not 0.0 < factor <= 1.0:
            bad(errors.E_GEAR, "档位 {} 的 limit_factor 须取值于 (0,1]".format(gear.get("level")))
        elif prev_factor is not None and factor > prev_factor:
            bad(errors.E_GEAR, "降级档位 limit_factor 须随档位单调不增")
        if _is_num(ratio):
            prev_ratio = ratio
        if _is_num(factor):
            prev_factor = factor


def validate_chain(raw):
    """校验链路声明。

    返回 (chain, topo, error_list)。error_list 按环节标识排序；
    非空时 chain 为 None，该链路不得进入后续推进。
    """
    err = []
    chain_id = raw.get("chain_id")
    if not isinstance(chain_id, str) or not chain_id:
        err.append({"node": "<chain>", "code": errors.E_CHAIN_PARSE,
                    "message": "chain_id 缺失或非法"})
    raw_nodes = raw.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        err.append({"node": "<chain>", "code": errors.E_CHAIN_PARSE,
                    "message": "nodes 须为非空数组"})
        raw_nodes = []

    nodes = {}
    for node in raw_nodes:
        if not isinstance(node, dict):
            err.append({"node": "<unknown>", "code": errors.E_NODE_ID,
                        "message": "环节声明须为对象"})
            continue
        nid = node.get("id")
        if not isinstance(nid, str) or not nid:
            err.append({"node": "<unknown>", "code": errors.E_NODE_ID,
                        "message": "环节标识 id 缺失或非法"})
            continue
        if nid in nodes:
            err.append({"node": nid, "code": errors.E_NODE_ID,
                        "message": "环节标识重复"})
            continue
        nodes[nid] = node

    for nid in sorted(nodes):
        node = nodes[nid]
        deps = node.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(d, str) for d in deps):
            err.append({"node": nid, "code": errors.E_UNKNOWN_DEP,
                        "message": "depends_on 须为环节标识数组"})
            deps = []
        for dep in deps:
            if dep not in nodes:
                err.append({"node": nid, "code": errors.E_UNKNOWN_DEP,
                            "message": "依赖引用了未知环节 '{}'".format(dep)})
        node["depends_on"] = sorted(set(d for d in deps if d in nodes))
        _validate_node(node, err)

    topo = _topo_sort(nodes, err)

    if err:
        err.sort(key=lambda e: (e["node"], e["code"]))
        return None, [], err

    normalized = {
        "chain_id": chain_id,
        "nodes": {nid: nodes[nid] for nid in topo},
        "topo": topo,
        "entries": [nid for nid in topo if not nodes[nid]["depends_on"]],
        "downstream": _downstream(nodes, topo),
    }
    return normalized, topo, []


def _downstream(nodes, topo):
    downstream = {nid: [] for nid in topo}
    for nid in topo:
        for dep in nodes[nid]["depends_on"]:
            downstream[dep].append(nid)
    return downstream


def _topo_sort(nodes, err):
    indegree = {nid: 0 for nid in nodes}
    downstream = {nid: [] for nid in nodes}
    for nid, node in nodes.items():
        for dep in node.get("depends_on", []):
            if dep in nodes:
                indegree[nid] += 1
                downstream[dep].append(nid)
    ready = sorted(nid for nid in nodes if indegree[nid] == 0)
    topo = []
    while ready:
        nid = ready.pop(0)
        topo.append(nid)
        for nxt in sorted(downstream[nid]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
        ready.sort()
    if len(topo) != len(nodes):
        for nid in sorted(nodes):
            if nid not in topo:
                err.append({"node": nid, "code": errors.E_CYCLE,
                            "message": "环节依赖存在环，无法拓扑排序"})
        return []
    return topo
