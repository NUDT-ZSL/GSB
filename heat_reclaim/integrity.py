"""需求 5：可回收清单与保护闭包严格不相交 + 回收后引用完整性核对。

冲突分片必须定位到具体对象与策略：每条冲突给出 shard_id、引用它的
object_id 以及该分片的全部保护来源（对象/策略编号与策略版本）。
"""
from __future__ import annotations

from typing import Any

from .catalog import Catalog
from .closure import Protection, normalize_ref


def check_integrity(
    catalog: Catalog,
    objects: list[dict[str, Any]],
    protection: Protection,
    reclaim_ids: list[str],
) -> dict[str, Any]:
    reclaim_set = set(reclaim_ids)
    protected_set = protection.protected_shard_ids

    # 1) 严格不相交。
    disjoint_violations = sorted(reclaim_set & protected_set)
    disjoint_ok = not disjoint_violations
    disjoint_conflicts = [
        _conflict_entry(shard_id, None, protection) for shard_id in disjoint_violations
    ]

    # 2) 回收后每个已提交对象声明的分片仍在保留集合（目录 - 回收）中。
    retained_after = set(catalog.shards) - reclaim_set
    reference_conflicts: list[dict[str, Any]] = []
    declared_total = 0
    declared_present = 0
    missing_in_catalog: list[dict[str, str]] = []

    for obj in objects:
        object_id = str(obj["object_id"])
        for raw_ref in obj.get("references", []) or []:
            shard_id = normalize_ref(raw_ref)
            if not shard_id:
                continue
            declared_total += 1
            if shard_id not in catalog.shards:
                missing_in_catalog.append(
                    {"object_id": object_id, "shard_id": shard_id,
                     "issue": "referenced_shard_absent_from_catalog"}
                )
                continue
            if shard_id in retained_after:
                declared_present += 1
                continue
            # 该声明分片被列入回收 -> 引用完整性冲突。
            reference_conflicts.append(_conflict_entry(shard_id, object_id, protection))

    conflicts = disjoint_conflicts + reference_conflicts
    # 去重（同一分片可能同时触发两类）。
    dedup: dict[tuple[str, str | None], dict[str, Any]] = {}
    for conflict in conflicts:
        key = (conflict["shard_id"], conflict.get("object_id"))
        dedup.setdefault(key, conflict)
    conflicts = sorted(
        dedup.values(), key=lambda c: (c["shard_id"], c.get("object_id") or "")
    )

    ok = disjoint_ok and not reference_conflicts and not missing_in_catalog
    conclusion = (
        "PASS：可回收清单与保护闭包严格不相交；按清单回收后，"
        "已完成遥测对象声明的全部分片仍存在于保留集合中"
        if ok
        else "FAIL：发现引用完整性/不相交冲突，详见 conflicts"
    )
    return {
        "schema": "heat-reclaim/integrity/v1",
        "conclusion": conclusion,
        "ok": ok,
        "disjoint_check": {
            "reclaim_count": len(reclaim_set),
            "protected_count": len(protected_set),
            "intersection": sorted(reclaim_set & protected_set),
            "strictly_disjoint": disjoint_ok,
        },
        "referential_check": {
            "declared_reference_count": declared_total,
            "declared_shards_present_after_reclaim": declared_present,
            "missing_in_catalog": missing_in_catalog,
            "broken_by_reclaim": reference_conflicts,
            "all_declared_shards_retained": not reference_conflicts
            and not missing_in_catalog,
        },
        "conflicts": conflicts,
    }


def _conflict_entry(
    shard_id: str, object_id: str | None, protection: Protection
) -> dict[str, Any]:
    sources = protection.sources_of(shard_id)
    object_sources = [s["source_id"] for s in sources if s["kind"] == "object"]
    policy_sources = [
        {"policy_id": s["source_id"], "version": s.get("version")}
        for s in sources
        if s["kind"] == "policy"
    ]
    return {
        "shard_id": shard_id,
        "object_id": object_id
        or (object_sources[0] if object_sources else None),
        "object_sources": object_sources,
        "policy_sources": policy_sources,
        "protection_sources": sources,
        "reason": (
            f"分片 {shard_id} 被列入回收但受保护：对象来源 {object_sources or '无'}，"
            f"策略来源 {[p['policy_id'] + '@' + str(p['version']) for p in policy_sources] or '无'}"
        ),
    }
