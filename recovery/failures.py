"""故障事件推导（业务要求 2）。

逐故障事件推导不可用分片集合与受影响节点，输出事件后各节点负载基线；
区分不可恢复分片（全部副本离线）与仍可恢复的单副本分片。
负载与副本成员关系使用 numpy 向量计算。
"""
from __future__ import annotations

import numpy as np


def analyze_events(view, events):
    """按事件序列推导，返回 (逐事件结果, 最终在线状态)。"""
    node_ids = [n["node_id"] for n in view["nodes"]]
    pos = {nid: i for i, nid in enumerate(node_ids)}
    online = np.array([bool(n["online"]) for n in view["nodes"]], dtype=bool)
    load = np.array([int(n["read_load"]) for n in view["nodes"]], dtype=np.int64)
    base_load = {n["node_id"]: int(n["read_load"]) for n in view["nodes"]}

    shards = view["shards"]
    membership = np.zeros((len(shards), len(node_ids)), dtype=bool)
    for si, shard in enumerate(shards):
        for rep in shard["replicas"]:
            membership[si, pos[rep]] = True

    results = []
    for event in events:
        nid = event["node_id"]
        j = pos[nid]
        if event["action"] == "offline":
            online[j] = False
            affected = membership[:, j]
            # 离线节点的读取负载均匀转移给仍在线且持有受影响分片副本的节点
            holders = [i for i in range(len(node_ids))
                       if online[i] and bool(membership[affected, i].any())]
            if holders:
                share, rem = divmod(int(load[j]), len(holders))
                for k, h in enumerate(holders):
                    load[h] += share + (1 if k < rem else 0)
        elif event["action"] == "online":
            online[j] = True
            load[j] = base_load[nid]

        counts = membership[:, online].sum(axis=1) if online.any() else np.zeros(len(shards), dtype=int)
        totals = membership.sum(axis=1)
        degraded = sorted(shards[i]["shard_id"] for i in range(len(shards)) if 0 < counts[i] < totals[i])
        unavailable = sorted(shards[i]["shard_id"] for i in range(len(shards)) if counts[i] == 0)
        results.append({
            "seq": event["seq"],
            "affected_nodes": [nid],
            "degraded_shards": degraded,
            "unavailable_shards": unavailable,
            "offline_nodes": sorted(node_ids[i] for i in range(len(node_ids)) if not online[i]),
            "load_baseline": {nid2: int(load[pos[nid2]]) for nid2 in node_ids},
        })
    final_online = {nid: bool(online[pos[nid]]) for nid in node_ids}
    return results, final_online


def classify(view, online):
    """最终分类：不可恢复分片 vs 仍可恢复的单副本分片。"""
    unrecoverable, single = [], []
    for shard in view["shards"]:
        n_online = sum(1 for rep in shard["replicas"] if online.get(rep, False))
        if n_online == 0:
            unrecoverable.append(shard["shard_id"])
        elif n_online == 1:
            single.append(shard["shard_id"])
    return {
        "unrecoverable": sorted(unrecoverable),
        "recoverable_single": sorted(single),
        "counts": {
            "unrecoverable": len(unrecoverable),
            "recoverable_single": len(single),
        },
    }
