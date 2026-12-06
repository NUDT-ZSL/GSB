"""模型参数加载完整性凭证的生成与独立重算校验。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .hashing import canonical_summary, sha256_file
from .ledger import utc_now_iso
from .manifest import ShardSpec

CREDENTIAL_TYPE = "model_parameter_load_integrity/1"


def build_credential(
    param_version: str,
    all_shards: List[ShardSpec],
    records: Dict[str, Dict[str, Any]],
    input_hashes: Dict[str, str],
) -> Dict[str, Any]:
    ready_ids = [sid for sid in (shard.shard_id for shard in all_shards)
                 if records.get(sid, {}).get("status") == "ready"]
    not_ready: List[Dict[str, Any]] = []
    credential_shards: Dict[str, Any] = {}
    summary_items = []
    for shard in all_shards:
        record = records.get(shard.shard_id, {})
        status = record.get("status", "pending")
        if status == "ready":
            verified_digest = record.get("verified_digest") or shard.declared_digest
            credential_shards[shard.shard_id] = {
                "size_bytes": shard.size,
                "declared_digest": shard.declared_digest,
                "verified_digest": verified_digest,
                "digest_match": verified_digest == shard.declared_digest,
                "source_volume": record.get("ready_via_volume"),
                "ready_at_tick": record.get("ready_at"),
                "fetched_through_fallback": bool(record.get("fallback")),
            }
            summary_items.append((shard.shard_id, verified_digest))
        else:
            raw_reason = (
                record.get("failure_reason")
                or record.get("blocked_reason")
                or record.get("unschedulable_reasons")
                or "未就绪"
            )
            if isinstance(raw_reason, (list, tuple)):
                raw_reason = "；".join(str(item) for item in raw_reason)
            not_ready.append(
                {
                    "shard_id": shard.shard_id,
                    "status": status,
                    "reason": raw_reason,
                    "declared_digest": shard.declared_digest,
                }
            )
    summary = canonical_summary(param_version, summary_items)
    return {
        "credential_type": CREDENTIAL_TYPE,
        "param_version": param_version,
        "generated_at_utc": utc_now_iso(),
        "summary_rule": (
            "sha256(param_version + '\\n' + 按 shard_id 升序的 "
            "'shard_id:verified_digest\\n')"
        ),
        "manifest_shard_count": len(all_shards),
        "ready_count": len(ready_ids),
        "ready_shard_ids": ready_ids,
        "not_ready": not_ready,
        "shards": credential_shards,
        "digest_summary": summary,
        "input_file_sha256": input_hashes,
    }


def verify_credential_independently(
    credential: Dict[str, Any],
    shards: List[ShardSpec],
    local_shard_dir: Path | str,
) -> Dict[str, Any]:
    """仅凭凭证、清单声明与本地分片字节重算，判定就绪集合与摘要是否一致。"""
    local_dir = Path(local_shard_dir)
    declared = {shard.shard_id: shard for shard in shards}
    checks: List[Dict[str, Any]] = []
    recomputed_items = []
    all_match = True

    for shard_id, info in credential.get("shards", {}).items():
        spec = declared.get(shard_id)
        local_path = local_dir / f"{shard_id}.bin"
        item_check: Dict[str, Any] = {"shard_id": shard_id}
        if spec is None:
            item_check["ok"] = False
            item_check["problem"] = "凭证中的分片不在清单内"
            all_match = False
            checks.append(item_check)
            continue
        if not local_path.exists():
            item_check["ok"] = False
            item_check["problem"] = f"本地分片文件缺失: {local_path}"
            all_match = False
            checks.append(item_check)
            continue
        actual = sha256_file(local_path)
        digest_ok = actual == spec.declared_digest == info.get("verified_digest")
        size_ok = local_path.stat().st_size == spec.size
        item_check.update(
            {
                "ok": digest_ok and size_ok,
                "local_path": str(local_path),
                "local_size": local_path.stat().st_size,
                "declared_size": spec.size,
                "declared_digest": spec.declared_digest,
                "recomputed_digest": actual,
                "credential_digest": info.get("verified_digest"),
                "digest_match": digest_ok,
                "size_match": size_ok,
            }
        )
        if not (digest_ok and size_ok):
            all_match = False
        recomputed_items.append((shard_id, actual if digest_ok else spec.declared_digest))
        checks.append(item_check)

    recomputed_summary = canonical_summary(credential["param_version"], recomputed_items)
    summary_ok = recomputed_summary == credential.get("digest_summary")
    if not summary_ok:
        all_match = False

    credential_ready = set(credential.get("ready_shard_ids", []))
    credential_shard_map = set(credential.get("shards", {}).keys())
    map_consistent = credential_ready == credential_shard_map
    count_ok = credential.get("ready_count") == len(credential_ready)
    if not (map_consistent and count_ok):
        all_match = False

    manifest_not_ready = {
        shard.shard_id for shard in shards if shard.shard_id not in credential_ready
    }
    credential_not_ready = {item["shard_id"] for item in credential.get("not_ready", [])}
    not_ready_consistent = manifest_not_ready == credential_not_ready
    if not not_ready_consistent:
        all_match = False

    return {
        "ok": all_match,
        "credential_type": credential.get("credential_type"),
        "param_version": credential.get("param_version"),
        "ready_count": credential.get("ready_count"),
        "per_shard_checks": checks,
        "recomputed_digest_summary": recomputed_summary,
        "credential_digest_summary": credential.get("digest_summary"),
        "summary_match": summary_ok,
        "ready_set_map_consistent": map_consistent and count_ok,
        "not_ready_set_consistent": not_ready_consistent,
        "verified_ready_set": sorted(
            sid for sid, check in ((c["shard_id"], c) for c in checks) if check.get("ok")
        ),
    }
