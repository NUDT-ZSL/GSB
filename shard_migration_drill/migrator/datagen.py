"""固定种子的演练数据生成入口。

同一份布局参数重复生成的四个 JSON 文件逐字节一致（文件内不写时间戳），
供管理员在已知布局上复算批次结论。
"""
from __future__ import annotations

import os
import random

from .ledger import canonical_json

DEFAULT_PARAMS = {
    "seed": 20261204,
    "shard_count": 24,
    "node_count": 4,
    "min_replicas": 2,
    "max_replicas": 3,
    "min_size_bytes": 65536,
    "max_size_bytes": 2_097_152,
    "zipf_exponent": 1.1,
    "total_requests": 100_000,
    "maintenance_coverage": 0.75,
    "maintenance_node": "node-c",
    "window_seconds": 1800,
    "migration_bandwidth_bps": 2_000_000,
    "watermark_ratio": 0.7,
    "inject_inconsistency": False,
}


def generate_dataset(params):
    rng = random.Random(params["seed"])
    node_ids = [f"node-{chr(ord('a') + i)}" for i in range(params["node_count"])]
    maintenance_node = params["maintenance_node"]
    if maintenance_node not in node_ids:
        raise ValueError(f"维护节点 {maintenance_node} 不在节点列表 {node_ids} 中")

    shard_ids = [f"SHARD-{i:03d}" for i in range(1, params["shard_count"] + 1)]

    # 分片大小与声明副本数（先生成再落盘，保证同一 RNG 序列可复算）
    sizes = [rng.randint(params["min_size_bytes"], params["max_size_bytes"])
             for _ in shard_ids]
    replica_counts = [rng.randint(params["min_replicas"], params["max_replicas"])
                      for _ in shard_ids]
    # 固定制造一个落在维护节点上的脆弱单副本分片
    replica_counts[0] = 1

    placements = []
    other_nodes = [node for node in node_ids if node != maintenance_node]
    covered = max(1, int(len(shard_ids) * params["maintenance_coverage"]))
    for index, (sid, count) in enumerate(zip(shard_ids, replica_counts)):
        on_maintenance = index < covered
        if index == 0:
            nodes = [maintenance_node]
        elif on_maintenance:
            extras = rng.sample(other_nodes, min(count - 1, len(other_nodes)))
            nodes = sorted([maintenance_node] + extras)
        else:
            nodes = sorted(rng.sample(node_ids, min(count, len(node_ids))))
        placements.append({"shard_id": sid, "size_bytes": sizes[index], "nodes": nodes})

    # Zipf 热度偏斜：纯公式权重 + RNG 洗牌映射，确定性可复算
    weights = [1.0 / ((rank + 1) ** params["zipf_exponent"])
               for rank in range(len(shard_ids))]
    rng.shuffle(weights)
    weight_sum = sum(weights)
    heat_rows = []
    for sid, weight in zip(shard_ids, weights):
        requests_value = round(params["total_requests"] * weight / weight_sum)
        heat_rows.append({"shard_id": sid, "requests_per_window": requests_value})

    shards = []
    for index, sid in enumerate(shard_ids):
        shards.append({
            "shard_id": sid,
            "recording_id": f"REC-{1 + index % 6:02d}",
            "page_type": "score" if index % 5 == 0 else "audio",
            "size_bytes": sizes[index],
            "declared_replicas": replica_counts[index],
        })

    inconsistent = {"declared_mismatch_shard": None, "duplicate_membership_shard": None}
    if params["inject_inconsistency"]:
        mismatch_sid = shard_ids[-1]
        for shard in shards:
            if shard["shard_id"] == mismatch_sid:
                shard["declared_replicas"] = shard["declared_replicas"] + 1
                inconsistent["declared_mismatch_shard"] = mismatch_sid
        duplicate_sid = shard_ids[-2]
        for row in placements:
            if row["shard_id"] == duplicate_sid:
                row["nodes"] = sorted(row["nodes"] + [row["nodes"][0]])
                inconsistent["duplicate_membership_shard"] = duplicate_sid

    nodes_config = []
    for node in node_ids:
        if node == maintenance_node:
            capacity = rng.randint(8 * 1024 * 1024, 24 * 1024 * 1024)
        else:
            capacity = rng.randint(32 * 1024 * 1024, 128 * 1024 * 1024)
        nodes_config.append({
            "node_id": node,
            "capacity_bytes": capacity,
            "watermark_bytes": int(capacity * params["watermark_ratio"]),
        })
    maintenance_watermark = next(
        node["watermark_bytes"] for node in nodes_config
        if node["node_id"] == maintenance_node)

    config = {
        "maintenance_node": maintenance_node,
        "nodes": nodes_config,
        "batch_byte_watermark": maintenance_watermark,
        "window_seconds": params["window_seconds"],
        "migration_bandwidth_bps": params["migration_bandwidth_bps"],
        "generation_params": {key: value for key, value in params.items()},
        "inconsistency_markers": inconsistent,
    }

    return {
        "shards.json": {
            "seed": params["seed"],
            "generation_params": params,
            "shards": shards,
        },
        "placements.json": {
            "seed": params["seed"],
            "placements": placements,
        },
        "heat.json": {
            "seed": params["seed"],
            "zipf_exponent": params["zipf_exponent"],
            "heat": heat_rows,
        },
        "config.json": config,
    }


def write_dataset(dataset, data_dir):
    os.makedirs(data_dir, exist_ok=True)
    written = []
    for name, payload in dataset.items():
        path = os.path.join(data_dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(canonical_json(payload))
        written.append(path)
    return written
