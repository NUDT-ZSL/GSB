"""分片视图构建、一致性校验与驱逐优先级计算。

仅使用 Python 标准库。所有输出结构均为可 JSON 序列化的基础类型，
便于写入持久化账目并按分片/批次回查。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

SCHEMA_VERSION = "1.0"

# 热度与冗余度判定参数
HOT_SHARD_RATIO = 0.25            # 访问量排名前 25% 视为热点分片
LOW_REDUNDANCY_THRESHOLD = 2      # 实际副本数 <= 2 视为冗余不足

# 优先级分项权重（分值越高代表越需要保护、越应延后驱逐）
WEIGHT_HEAT = 0.4
WEIGHT_REDUNDANCY = 0.4
WEIGHT_FRAGILE = 0.2
FRAGILE_PENALTY = 1.0
SCORE_ROUND = 4
PRIORITY_ROUND = 2

# 驱逐分层（数值越小越早迁出）
TIER_COLD_RESILIENT = 0
TIER_COLD_LOW_REDUNDANCY = 1
TIER_HOT_RESILIENT = 2
TIER_HOT_LOW_REDUNDANCY = 3
TIER_FRAGILE_SINGLE_COPY = 4

TIER_LABELS = {
    TIER_COLD_RESILIENT: "冷分片-冗余充足（优先迁出）",
    TIER_COLD_LOW_REDUNDANCY: "冷分片-冗余不足",
    TIER_HOT_RESILIENT: "热点分片-冗余充足",
    TIER_HOT_LOW_REDUNDANCY: "热点分片-冗余不足（延后）",
    TIER_FRAGILE_SINGLE_COPY: "脆弱单副本分片（最后处理/阻断）",
}

# 拒绝原因码
REJ_DUPLICATE_SHARD = "duplicate_shard"
REJ_MALFORMED_MANIFEST = "malformed_manifest"
REJ_DUPLICATE_PLACEMENT = "duplicate_placement_row"
REJ_UNKNOWN_SHARD_PLACEMENT = "unknown_shard_in_placement"
REJ_DUPLICATE_NODE_MEMBERSHIP = "duplicate_node_membership"
REJ_DECLARED_COUNT_MISMATCH = "declared_count_mismatch"
REJ_MISSING_PLACEMENT = "missing_placement_row"
REJ_UNKNOWN_NODE = "unknown_node"
REJ_SIZE_MISMATCH = "size_mismatch"

WARN_HEAT_MISSING = "heat_missing_default_zero"
WARN_HEAT_MALFORMED = "heat_malformed_default_zero"


def _reject(rejections, code, reason, shard_id=None, obj=""):
    rejections.append({
        "code": code,
        "object": obj,
        "shard_id": shard_id,
        "reason": reason,
    })


def build_view(manifest, placements, heat_rows, config):
    """聚合分片清单与节点归属，做一致性校验并构建副本视图。

    任何声明与实际归属不一致的条目都会进入 ``rejections`` 显式拒绝，
    被拒绝分片不参与后续排程，但绝不会被静默丢弃。
    """
    rejections = []
    warnings = []
    known_nodes = {node["node_id"] for node in config["nodes"]}

    # 1. 分片清单
    shards = {}
    seen_ids = set()
    for entry in manifest:
        sid = entry.get("shard_id")
        if sid in seen_ids:
            _reject(rejections, REJ_DUPLICATE_SHARD,
                    f"分片清单中分片 {sid} 重复出现，拒绝重复条目", sid, "manifest")
            continue
        seen_ids.add(sid)
        size = entry.get("size_bytes")
        declared = entry.get("declared_replicas")
        if not isinstance(sid, str) or not isinstance(size, int) or size <= 0 \
                or not isinstance(declared, int) or declared <= 0:
            _reject(rejections, REJ_MALFORMED_MANIFEST,
                    f"分片 {sid} 字段非法（需要正整数 size_bytes/declared_replicas）",
                    sid, "manifest")
            continue
        shards[sid] = {
            "shard_id": sid,
            "recording_id": entry.get("recording_id", ""),
            "page_type": entry.get("page_type", "audio"),
            "size_bytes": size,
            "declared_replicas": declared,
        }

    # 2. 节点归属表，按分片聚合
    membership = defaultdict(set)
    placement_rows = {}
    for row in placements:
        sid = row.get("shard_id")
        if sid not in shards:
            _reject(rejections, REJ_UNKNOWN_SHARD_PLACEMENT,
                    f"归属表引用了清单中不存在的分片 {sid}", sid, "placement")
            continue
        if sid in placement_rows:
            _reject(rejections, REJ_DUPLICATE_PLACEMENT,
                    f"分片 {sid} 在归属表中存在多行记录，拒绝重复行", sid, "placement")
            continue
        nodes = row.get("nodes", [])
        if not isinstance(nodes, list) or not nodes:
            _reject(rejections, REJ_MALFORMED_MANIFEST,
                    f"分片 {sid} 归属节点列表为空或格式非法", sid, "placement")
            continue
        if len(nodes) != len(set(nodes)):
            _reject(rejections, REJ_DUPLICATE_NODE_MEMBERSHIP,
                    f"分片 {sid} 的归属节点 {nodes} 存在重复节点，无法判定真实副本数",
                    sid, "placement")
            continue
        unknown = [node for node in nodes if node not in known_nodes]
        if unknown:
            _reject(rejections, REJ_UNKNOWN_NODE,
                    f"分片 {sid} 归属到配置中不存在的节点 {unknown}", sid, "placement")
            continue
        if row.get("size_bytes") is not None and row["size_bytes"] != shards[sid]["size_bytes"]:
            _reject(rejections, REJ_SIZE_MISMATCH,
                    f"分片 {sid} 清单大小 {shards[sid]['size_bytes']} 与归属表大小 "
                    f"{row['size_bytes']} 不一致", sid, "placement")
            continue
        placement_rows[sid] = row
        membership[sid] = set(nodes)

    # 3. 声明副本数 vs 实际节点归属
    for sid, shard in shards.items():
        actual_nodes = membership.get(sid)
        if actual_nodes is None:
            _reject(rejections, REJ_MISSING_PLACEMENT,
                    f"分片 {sid} 声明 {shard['declared_replicas']} 份副本但没有任何归属行",
                    sid, "placement")
            continue
        actual = len(actual_nodes)
        if actual != shard["declared_replicas"]:
            _reject(rejections, REJ_DECLARED_COUNT_MISMATCH,
                    f"分片 {sid} 声明 {shard['declared_replicas']} 份副本，"
                    f"实际节点归属仅 {actual} 份（节点：{sorted(actual_nodes)}）",
                    sid, "placement")

    rejected_ids = {item["shard_id"] for item in rejections if item["shard_id"]}
    valid_ids = sorted(sid for sid in shards if sid not in rejected_ids)

    # 4. 访问热度（缺失或非法给默认值并告警，不静默处理）
    heat_map = {}
    heat_seen = set()
    for row in heat_rows:
        sid = row.get("shard_id")
        requests_value = row.get("requests_per_window")
        if not isinstance(requests_value, int) or requests_value < 0:
            warnings.append({
                "code": WARN_HEAT_MALFORMED,
                "shard_id": sid,
                "reason": f"分片 {sid} 热度值非法，按 0 处理",
            })
            requests_value = 0
        heat_map[sid] = requests_value
        heat_seen.add(sid)
    for sid in valid_ids:
        if sid not in heat_seen:
            warnings.append({
                "code": WARN_HEAT_MISSING,
                "shard_id": sid,
                "reason": f"分片 {sid} 缺少热度记录，按 0 请求处理",
            })
            heat_map[sid] = 0

    # 5. 脆弱分片：有效分片中实际仅有一份可用副本
    fragile_ids = sorted(sid for sid in valid_ids if len(membership[sid]) == 1)

    return {
        "shards": shards,
        "valid_shard_ids": valid_ids,
        "rejected_shard_ids": sorted(rejected_ids),
        "rejections": rejections,
        "warnings": warnings,
        "membership": {sid: sorted(membership[sid]) for sid in valid_ids},
        "heat": heat_map,
        "fragile_shard_ids": fragile_ids,
        "maintenance_node": config["maintenance_node"],
        "config": config,
    }


def _hot_threshold(valid_ids, heat):
    if not valid_ids:
        return 0
    ordered = sorted(valid_ids, key=lambda sid: (-heat[sid], sid))
    hot_count = max(1, int(len(ordered) * HOT_SHARD_RATIO))
    return heat[ordered[hot_count - 1]]


def classify(actual_replicas, requests_value, hot_threshold):
    """返回 (热度带, 冗余带, 驱逐分层)。"""
    heat_band = "hot" if hot_threshold > 0 and requests_value >= hot_threshold else "cold"
    redundancy_band = "low" if actual_replicas <= LOW_REDUNDANCY_THRESHOLD else "resilient"
    if actual_replicas == 1:
        tier = TIER_FRAGILE_SINGLE_COPY
    elif heat_band == "hot" and redundancy_band == "low":
        tier = TIER_HOT_LOW_REDUNDANCY
    elif heat_band == "hot":
        tier = TIER_HOT_RESILIENT
    elif redundancy_band == "low":
        tier = TIER_COLD_LOW_REDUNDANCY
    else:
        tier = TIER_COLD_RESILIENT
    return heat_band, redundancy_band, tier


def build_migration_items(view):
    """为维护节点上的每份待迁副本计算优先级分项与排序依据。"""
    maintenance_node = view["maintenance_node"]
    heat = view["heat"]
    membership = view["membership"]
    shards = view["shards"]
    valid_ids = view["valid_shard_ids"]
    hot_threshold = _hot_threshold(valid_ids, heat)
    max_requests = max((heat[sid] for sid in valid_ids), default=0)

    items = []
    for sid in valid_ids:
        nodes = membership[sid]
        if maintenance_node not in nodes:
            continue
        actual_replicas = len(nodes)
        requests_value = heat[sid]
        heat_band, redundancy_band, tier = classify(
            actual_replicas, requests_value, hot_threshold)
        heat_score = round(requests_value / max_requests, SCORE_ROUND) if max_requests else 0.0
        redundancy_score = round(1.0 / actual_replicas, SCORE_ROUND)
        fragile_penalty = FRAGILE_PENALTY if actual_replicas == 1 else 0.0
        priority_score = round(
            WEIGHT_HEAT * heat_score
            + WEIGHT_REDUNDANCY * redundancy_score
            + WEIGHT_FRAGILE * fragile_penalty,
            PRIORITY_ROUND,
        )
        rationale = (
            f"分层={TIER_LABELS[tier]}；热度带={heat_band}（{requests_value} 请求，"
            f"热点阈值={hot_threshold}）；冗余带={redundancy_band}（实际副本="
            f"{actual_replicas}）；分项 热度分={heat_score}×{WEIGHT_HEAT} + "
            f"冗余分={redundancy_score}×{WEIGHT_REDUNDANCY} + 脆弱惩罚="
            f"{fragile_penalty}×{WEIGHT_FRAGILE}；优先级={priority_score}"
        )
        items.append({
            "shard_id": sid,
            "node_id": maintenance_node,
            "recording_id": shards[sid]["recording_id"],
            "size_bytes": shards[sid]["size_bytes"],
            "requests_per_window": requests_value,
            "actual_replicas": actual_replicas,
            "is_fragile": actual_replicas == 1,
            "heat_band": heat_band,
            "redundancy_band": redundancy_band,
            "tier": tier,
            "tier_label": TIER_LABELS[tier],
            "heat_score": heat_score,
            "redundancy_score": redundancy_score,
            "fragile_penalty": fragile_penalty,
            "priority_score": priority_score,
            "hot_threshold": hot_threshold,
            "rationale": rationale,
        })

    # 分层优先，层内按优先级升序（分值越低越先迁），分片编号兜底保证确定性
    items.sort(key=lambda item: (item["tier"], item["priority_score"], item["shard_id"]))
    for rank, item in enumerate(items, start=1):
        item["eviction_rank"] = rank
    return items
