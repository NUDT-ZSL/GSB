"""逐对告警的三因子关联强度计算，全部数值与合成依据可复算。"""

import math

from . import config
from .topology import topology_distance


def label_tokens(label):
    return frozenset(token for token in label.lower().replace("/", " ").split() if token)


def _label_groups(event):
    """把标签拆成服务名、接口、故障词三层，分层计算相似度。"""
    tokens = label_tokens(event["label"])
    service_tokens = set(event["service"].lower().replace("-", " ").split())
    interface_tokens = set(event["interface"].lower().replace("/", " ").split())
    fault_tokens = (tokens - service_tokens) - interface_tokens
    return {
        "service": frozenset(service_tokens),
        "interface": frozenset(interface_tokens),
        "fault": frozenset(fault_tokens),
    }


def _group_jaccard(group_a, group_b):
    union = group_a | group_b
    if not union:
        return 0.0
    return len(group_a & group_b) / len(union)


def topology_component(topo, event_a, event_b):
    """依赖拓扑连通距离分量：同节点 0.55，连通边按 0.75/跳数衰减，不连通为 0。"""
    distance = topology_distance(topo, event_a["service"], event_b["service"])
    if distance is None:
        return 0.0, None
    if distance == 0:
        return 0.55, 0
    return 0.75 / distance, distance


def time_component(event_a, event_b):
    """逻辑时刻邻接度：指数衰减，半衰期为 config.TIME_HALF_LIFE。"""
    delta = abs(event_a["logical_clock"] - event_b["logical_clock"])
    return math.exp(-delta / config.TIME_HALF_LIFE), delta


def label_component(event_a, event_b):
    """标签相似度：服务名 0.45、接口 0.20、故障词 0.35 的分层加权 Jaccard。"""
    groups_a = _label_groups(event_a)
    groups_b = _label_groups(event_b)
    score = (
        0.30 * _group_jaccard(groups_a["service"], groups_b["service"])
        + 0.30 * _group_jaccard(groups_a["interface"], groups_b["interface"])
        + 0.40 * _group_jaccard(groups_a["fault"], groups_b["fault"])
    )
    return score


def pair_strength(topo, event_a, event_b):
    topo_value, distance = topology_component(topo, event_a, event_b)
    time_value, clock_delta = time_component(event_a, event_b)
    label_value = label_component(event_a, event_b)
    raw = (
        config.WEIGHT_TOPO * topo_value
        + config.WEIGHT_TIME * time_value
        + config.WEIGHT_LABEL * label_value
    )
    strength = min(1.0, max(0.0, raw))
    return {
        "pair": sorted([event_a["event_id"], event_b["event_id"]]),
        "components": {
            "topology": {
                "value": round(topo_value, 6),
                "topology_distance": distance,
                "weight": config.WEIGHT_TOPO,
            },
            "time": {
                "value": round(time_value, 6),
                "clock_delta": clock_delta,
                "half_life": config.TIME_HALF_LIFE,
                "weight": config.WEIGHT_TIME,
            },
            "label": {
                "value": round(label_value, 6),
                "weight": config.WEIGHT_LABEL,
            },
        },
        "formula": (
            f"clamp(0,1; {config.WEIGHT_TOPO}*topology + "
            f"{config.WEIGHT_TIME}*time + {config.WEIGHT_LABEL}*label)"
        ),
        "raw_weighted_sum": round(raw, 6),
        "strength": round(strength, 6),
    }


def build_pair_index(events, topo):
    by_id = {event["event_id"]: event for event in events}
    index = {}
    ordered_ids = sorted(by_id)
    for index_a in range(len(ordered_ids)):
        for index_b in range(index_a + 1, len(ordered_ids)):
            id_a = ordered_ids[index_a]
            id_b = ordered_ids[index_b]
            record = pair_strength(topo, by_id[id_a], by_id[id_b])
            index[(id_a, id_b)] = record
    return index


def lookup_pair(pair_index, id_a, id_b):
    key = tuple(sorted([id_a, id_b]))
    return pair_index[key]
