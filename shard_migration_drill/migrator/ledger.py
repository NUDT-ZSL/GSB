"""持久化账目生成、按分片/批次回查与验收核对。"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from typing import Any

from . import model as model_mod
from . import planner

LEDGER_NAME = "maintenance_ledger.json"
REPORT_NAME = "maintenance_report.txt"


def canonical_json(obj):
    """键排序、固定缩进与不转义中文，保证同输入逐字节一致。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_hashes(data_dir):
    hashes = {}
    for name in ("shards.json", "placements.json", "heat.json", "config.json"):
        path = os.path.join(data_dir, name)
        if os.path.exists(path):
            hashes[name] = sha256_file(path)
    return hashes


def run_pipeline(manifest, placements, heat_rows, config):
    """串联：校验聚合 -> 驱逐排序 -> 批次划分 -> 逐批风险 -> 残留/账目。"""
    view = model_mod.build_view(manifest, placements, heat_rows, config)
    items = model_mod.build_migration_items(view)
    planned_batches, residues = planner.plan_batches(items, config)
    executed_batches, blocked_batches, final_view, residues = planner.simulate_availability(
        planned_batches, residues, view)
    final_check = planner.verify_final_view(
        executed_batches, residues, view, final_view)

    executed_ids = [sid for batch in planned_batches
                    if batch["decision"] == "executed" for sid in batch["shard_ids"]]
    blocked_ids = [sid for batch in planned_batches
                   if batch["decision"] == "blocked" for sid in batch["shard_ids"]]
    residue_ids = [entry["shard_id"] for entry in residues]
    candidate_ids = {item["shard_id"] for item in items}
    coverage = {
        "total_candidate_replicas": len(items),
        "executed_unique_replicas": len(set(executed_ids)),
        "blocked_unique_replicas": len(set(blocked_ids)),
        "residue_unique_replicas": len(set(residue_ids)),
        "no_overlap": not (set(executed_ids) & set(residue_ids)),
        "all_candidates_covered":
            set(executed_ids) | set(residue_ids) == candidate_ids,
        "blocked_all_in_residues": set(blocked_ids).issubset(set(residue_ids)),
        "all_watermarks_respected":
            all(batch["bytes"] <= config["batch_byte_watermark"] for batch in planned_batches),
        "fragile_deferred": all(
            entry["shard_id"] in set(view["fragile_shard_ids"]) for entry in residues
            if entry["reason_code"] == planner.RESIDUE_RISK_BLOCKED),
    }

    serializable_batches = [_serializable_batch(batch) for batch in planned_batches]
    ledger = {
        "schema_version": model_mod.SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "maintenance_node": config["maintenance_node"],
        "input_hashes": {},
        "parameters": {
            "batch_byte_watermark": config["batch_byte_watermark"],
            "window_seconds": config["window_seconds"],
            "migration_bandwidth_bps": config["migration_bandwidth_bps"],
            "hot_shard_ratio": model_mod.HOT_SHARD_RATIO,
            "low_redundancy_threshold": model_mod.LOW_REDUNDANCY_THRESHOLD,
        },
        "rejections": view["rejections"],
        "warnings": view["warnings"],
        "fragile_shard_ids": view["fragile_shard_ids"],
        "eviction_order": items,
        "batches": serializable_batches,
        "residues": residues,
        "final_view_check": final_check,
        "coverage_check": coverage,
        "summary": {
            "valid_shard_count": len(view["valid_shard_ids"]),
            "rejected_shard_count": len(view["rejected_shard_ids"]),
            "candidate_replica_count": len(items),
            "planned_batch_count": len(planned_batches),
            "executed_batch_count": len(executed_batches),
            "blocked_batch_ids": blocked_batches,
            "migrated_bytes": sum(
                batch["bytes"] for batch in planned_batches
                if batch["decision"] == "executed"),
            "planned_bytes_total": sum(batch["bytes"] for batch in planned_batches),
            "residue_count": len(residues),
            "residue_bytes": sum(entry["size_bytes"] for entry in residues),
        },
        "index_by_shard": _shard_index(items, planned_batches, residues),
        "index_by_batch": {
            batch["batch_id"]: {
                "shard_ids": batch["shard_ids"],
                "bytes": batch["bytes"],
                "estimated_seconds": batch["estimated_seconds"],
                "window_comparison": batch["window_comparison"],
                "decision": batch["decision"],
                "is_risk_batch": batch["risk"]["is_risk_batch"],
                "risk_shards": batch["risk"]["risk_shards"],
            }
            for batch in planned_batches
        },
        "final_membership": final_view,
    }
    return ledger, view


def _serializable_batch(batch):
    return {
        "batch_id": batch["batch_id"],
        "shard_ids": batch["shard_ids"],
        "items": batch["items"],
        "bytes": batch["bytes"],
        "estimated_seconds": batch["estimated_seconds"],
        "cumulative_seconds": batch["cumulative_seconds"],
        "window_remaining_before_seconds": batch["window_remaining_before_seconds"],
        "window_remaining_after_seconds": batch["window_remaining_after_seconds"],
        "window_comparison": batch["window_comparison"],
        "fits_watermark": batch["fits_watermark"],
        "fits_window": batch["fits_window"],
        "decision": batch["decision"],
        "risk": batch["risk"],
    }


def _shard_index(items, batches, residues):
    residue_map = {entry["shard_id"]: entry for entry in residues}
    batch_map = {}
    for batch in batches:
        for sid in batch["shard_ids"]:
            batch_map[sid] = batch["batch_id"]
    index = {}
    for item in items:
        sid = item["shard_id"]
        index[sid] = {
            "eviction_rank": item["eviction_rank"],
            "tier_label": item["tier_label"],
            "priority_score": item["priority_score"],
            "rationale": item["rationale"],
            "batch_id": batch_map.get(sid),
            "residue_reason": residue_map.get(sid, {}).get("reason_code"),
            "recommended_action": residue_map.get(sid, {}).get("recommended_action"),
        }
    return index


def write_ledger(ledger, data_dir):
    ledger["input_hashes"] = _input_hashes(data_dir)
    path = os.path.join(data_dir, LEDGER_NAME)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(canonical_json(ledger))
    return path


def load_ledger(data_dir):
    with open(os.path.join(data_dir, LEDGER_NAME), encoding="utf-8") as handle:
        return json.load(handle)


def query(ledger, shard_id=None, batch_id=None):
    """按分片编号或批次编号回查排程依据与风险结论。"""
    result = {}
    if shard_id is not None:
        entry = ledger["index_by_shard"].get(shard_id)
        if entry is None:
            raise KeyError(f"分片 {shard_id} 不在待迁副本索引中（可能已被拒绝或不在维护节点）")
        result["shard"] = entry
    if batch_id is not None:
        entry = ledger["index_by_batch"].get(batch_id)
        if entry is None:
            raise KeyError(f"批次 {batch_id} 不存在")
        result["batch"] = entry
    return result


def verify_acceptance(ledger):
    """对应验收项：全覆盖、不重复、水印、脆弱延后、无未标记残留。"""
    checks = []
    coverage = ledger["coverage_check"]
    config_params = ledger["parameters"]

    checks.append(("批次清单覆盖全部待迁副本", coverage["all_candidates_covered"]))
    checks.append(("待迁副本互不重复且与残留无交集", coverage["no_overlap"]))
    checks.append(("每批迁出字节量满足水印上限", coverage["all_watermarks_respected"]))
    checks.append(("脆弱单副本分片被阻断延后",
                   coverage["fragile_deferred"] and _fragile_not_executed(ledger)))
    checks.append(("维护节点无未标记必需副本残留",
                   ledger["final_view_check"]["passed"]))
    checks.append(("批次窗口估算均未超过维护窗口",
                   all(batch["fits_window"] for batch in ledger["batches"])))
    return {
        "passed": all(ok for _, ok in checks),
        "checks": [{"name": name, "passed": ok} for name, ok in checks],
        "watermark": config_params["batch_byte_watermark"],
    }


def _fragile_not_executed(ledger):
    fragile = set(ledger["fragile_shard_ids"])
    for batch in ledger["batches"]:
        if batch["decision"] == "executed" and fragile.intersection(batch["shard_ids"]):
            return False
    return True
