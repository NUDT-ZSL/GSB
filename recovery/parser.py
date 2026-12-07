"""分片清单与节点状态解析校验（业务要求 1）。

输出规范化存储视图与逐条不一致清单；同一输入多次解析结果逐字节一致。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

KNOWN_TYPES = ("image", "sonar", "sensor")
_CHECKSUM_RE = re.compile(r"^[0-9a-f]{40}$")


def _is_nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_storage_view(shards_path, nodes_path):
    """解析分片清单与节点状态，返回 (规范化视图, 不一致清单)。"""
    shards_doc = json.loads(Path(shards_path).read_text(encoding="utf-8"))
    nodes_doc = json.loads(Path(nodes_path).read_text(encoding="utf-8"))
    issues = []

    norm_nodes = []
    for node in sorted(nodes_doc.get("nodes", []), key=lambda x: str(x.get("node_id"))):
        nid = node.get("node_id")
        if not nid:
            issues.append("节点记录缺失 node_id")
            continue
        for field in ("capacity_bytes", "used_bytes", "read_load"):
            if not _is_nonneg_int(node.get(field)):
                issues.append(f"节点 {nid}: 字段 {field} 缺失或非非负整数 (值={node.get(field)!r})")
        if _is_nonneg_int(node.get("used_bytes")) and _is_nonneg_int(node.get("capacity_bytes")):
            if node["used_bytes"] > node["capacity_bytes"]:
                issues.append(f"节点 {nid}: used_bytes 超过 capacity_bytes，取值矛盾")
        norm_nodes.append({
            "node_id": nid,
            "capacity_bytes": node.get("capacity_bytes"),
            "used_bytes": node.get("used_bytes"),
            "read_load": node.get("read_load"),
            "online": bool(node.get("online", True)),
        })
    registered = {n["node_id"] for n in norm_nodes}

    norm_shards = []
    for shard in sorted(shards_doc.get("shards", []), key=lambda x: str(x.get("shard_id"))):
        sid = shard.get("shard_id")
        if not sid:
            issues.append("分片记录缺失 shard_id")
            continue
        stype = shard.get("data_type")
        if stype not in KNOWN_TYPES:
            issues.append(f"分片 {sid}: 资料类型 data_type 缺失或未知 (值={stype!r})")
        if not _is_nonneg_int(shard.get("size_bytes")):
            issues.append(f"分片 {sid}: size_bytes 缺失或非非负整数 (值={shard.get('size_bytes')!r})")
        replicas = shard.get("replicas")
        if not isinstance(replicas, list) or not replicas:
            issues.append(f"分片 {sid}: 副本位置 replicas 缺失或为空")
            replicas = []
        if len(replicas) != len(set(replicas)):
            issues.append(f"分片 {sid}: 副本位置存在重复节点")
        for rep in replicas:
            if rep not in registered:
                issues.append(f"分片 {sid}: 副本节点 {rep} 未登记")
        checksum = shard.get("checksum")
        if not isinstance(checksum, str) or not _CHECKSUM_RE.match(checksum):
            issues.append(f"分片 {sid}: 校验摘要 checksum 缺失或格式非法")
        norm_shards.append({
            "shard_id": sid,
            "data_type": stype,
            "size_bytes": shard.get("size_bytes"),
            "replicas": sorted(replicas),
            "checksum": checksum,
        })

    view = {
        "version": nodes_doc.get("version", 0),
        "nodes": norm_nodes,
        "shards": norm_shards,
    }
    return view, sorted(set(issues))


def normalized_bytes(view):
    """规范化视图的确定性字节序列（多次解析逐字节一致）。"""
    return (json.dumps(view, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
