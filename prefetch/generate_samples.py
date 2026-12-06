"""按固定种子生成全套样本：清单、卷声明、注入事件、卷内分片字节与真值。

同一 seed + 同一配置下，RNG 调用序列固定，重跑生成的文件逐字节一致。
"""

from __future__ import annotations

import random
import shutil
from pathlib import Path
from typing import Any, Dict, List

from .config import REPO_ROOT, dump_json, load_json
from .hashing import canonical_summary, sha256_bytes
from .manifest import ShardSpec, build_mapping, parse_volumes, transitive_dependents
from .scheduler import build_plan, unique_order


def _flip_byte(data: bytes, offset: int, mask: int = 0xFF) -> bytes:
    mutable = bytearray(data)
    mutable[offset] ^= mask
    return bytes(mutable)


def generate_all(config: Dict[str, Any], repo_root: Path | str = REPO_ROOT) -> Dict[str, Any]:
    repo_root = Path(repo_root)
    seed = int(config["seed"])
    version = str(config["param_version"])
    sample_dir = (repo_root / config["sample_dir"]).resolve()
    store_root = sample_dir / "volume_store"
    rng = random.Random(seed)

    # ---- 卷声明（来自固定样本配置的卷目录） ----
    volumes = [
        {
            "volume_id": str(vol["volume_id"]),
            "name": str(vol["name"]),
            "role": str(vol.get("role", "primary")),
            "access_latency": int(vol["access_latency"]),
            "bytes_per_tick": int(vol["bytes_per_tick"]),
        }
        for vol in config["volumes"]
    ]
    volume_ids = {vol["volume_id"] for vol in volumes}
    backup_volume_id = str(config["backup_volume_id"])

    # ---- 用种子生成分片大小、重试上限与确定性载荷字节 ----
    meta: Dict[str, Dict[str, Any]] = {}
    for blueprint in config["shards"]:
        sid = str(blueprint["shard_id"])
        size_lo, size_hi = blueprint["size_range"]
        size = rng.randint(int(size_lo), int(size_hi))
        retry_limit = rng.choice([1, 2, 2, 3])
        payload = rng.randbytes(size)
        meta[sid] = {
            "shard_id": sid,
            "volume_id": str(blueprint["volume_id"]),
            "backup_volume_id": blueprint.get("backup_volume_id"),
            "dependencies": [str(dep) for dep in blueprint.get("dependencies", [])],
            "size": size,
            "retry_limit": retry_limit,
            "payload": payload,
            "digest": sha256_bytes(payload),
        }

    fixture_specs: List[ShardSpec] = []
    for fixture in config.get("unschedulable_fixtures", []):
        sid = str(fixture["shard_id"])
        placeholder = sha256_bytes(f"unschedulable-fixture:{sid}:{seed}".encode("utf-8"))
        fixture_specs.append(
            ShardSpec(
                shard_id=sid,
                param_version=version,
                volume_id=str(fixture["volume_id"]),
                backup_volume_id=fixture.get("backup_volume_id"),
                dependencies=tuple(str(dep) for dep in fixture.get("dependencies", [])),
                size=int(fixture["size"]),
                declared_digest=placeholder,
                retry_limit=int(config.get("default_retry_limit", 2)),
            )
        )

    valid_specs = [
        ShardSpec(
            shard_id=m["shard_id"],
            param_version=version,
            volume_id=m["volume_id"],
            backup_volume_id=m["backup_volume_id"],
            dependencies=tuple(m["dependencies"]),
            size=m["size"],
            declared_digest=m["digest"],
            retry_limit=m["retry_limit"],
        )
        for m in meta.values()
    ]
    all_specs = valid_specs + fixture_specs

    # ---- 映射表与唯一次序（注入角色选择依赖次序位置） ----
    volume_decls = parse_volumes({"volumes": volumes})
    entries = build_mapping(all_specs, volume_decls)
    order = unique_order(entries)
    plan = build_plan(order, entries, int(config.get("verify_bytes_per_tick", 65536)))
    position = {sid: index for index, sid in enumerate(order)}
    descendant_map = {sid: transitive_dependents(sid, all_specs) for sid in order}

    # ---- 固定种子选择注入位置（带场景约束，保证故事完整可判） ----
    sel = config["injection_selection"]
    total = len(order)
    k = rng.choice(
        range(
            int(sel["interrupt_min_order_index"]),
            total - int(sel["interrupt_min_suffix_length"]),
        )
    )
    interrupt_sid = order[k]

    used_positions = {k}

    # 硬失败点先选定：它的全部下游在运行期必然被阻断，
    # 因此其它“应成功”的注入角色不能落在其下游闭包内。
    hard_candidates = [
        i
        for i in range(k + 2, total)
        if i not in used_positions
        and len(descendant_map[order[i]]) >= int(sel["hard_failure_min_descendants"])
    ]
    if not hard_candidates:
        hard_candidates = [
            i for i in range(k + 2, total) if i not in used_positions and descendant_map[order[i]]
        ]
    hard_pos = rng.choice(hard_candidates)
    hard_sid = order[hard_pos]
    hard_desc_positions = {
        position[desc] for desc in descendant_map[hard_sid] if desc in position
    }
    used_positions.add(hard_pos)

    # 中断前的三个可恢复角色（位置均小于 k，天然位于硬失败点之前）
    pre_positions = [i for i in range(0, k) if i not in used_positions]
    pre_picks = rng.sample(pre_positions, 3)
    pre_roles = list(sel["pre_interrupt_recoverable_roles"])
    role_at: Dict[str, str] = {}
    for pos, role_key in zip(pre_picks, pre_roles):
        role_at[order[pos]] = role_key
        used_positions.add(pos)

    # 中断后的“缺失->备用卷回退”角色必须在硬失败闭包之外，
    # 保证续传趟能实际执行回退并校验通过。
    post_pool = [
        i
        for i in range(k + 1, total)
        if i not in used_positions and i not in hard_desc_positions
    ]
    post_missing_pos = rng.choice(post_pool)
    role_at[order[post_missing_pos]] = str(sel["post_interrupt_missing_fallback_role"])
    used_positions.add(post_missing_pos)
    role_at[hard_sid] = str(sel["hard_failure_role"])

    # 回退角色统一声明备用卷；硬失败角色明确无备用卷
    fallback_role_ids: List[str] = []
    for sid, role_key in role_at.items():
        if role_key in ("persistent_checksum_fallback", "missing_primary_fallback"):
            meta[sid]["backup_volume_id"] = backup_volume_id
            fallback_role_ids.append(sid)
        elif role_key == "missing_primary_no_backup":
            meta[sid]["backup_volume_id"] = None

    # ---- 构造注入事件（序号最后按次序位置固定分配） ----
    raw_events: List[Dict[str, Any]] = []
    role_detail: Dict[str, Dict[str, Any]] = {}

    for sid, role_key in role_at.items():
        info = meta[sid]
        primary = info["volume_id"]
        if role_key == "transient_checksum_retry":
            offset = rng.randrange(0, info["size"])
            event = {
                "kind": "checksum_fault",
                "mode": "transient",
                "shard_id": sid,
                "volume_id": primary,
                "bad_attempts": [1],
                "mutation": "xor_flip_byte",
                "mutation_offset": offset,
                "mutation_mask": 255,
            }
            role_detail[sid] = {"role": role_key, "mutation_offset": offset}
        elif role_key == "persistent_checksum_fallback":
            offset = rng.randrange(0, info["size"])
            event = {
                "kind": "checksum_fault",
                "mode": "persistent_source",
                "shard_id": sid,
                "volume_id": primary,
                "bad_attempts": list(range(1, 2 + int(info["retry_limit"]))),
                "mutation": "xor_flip_byte_on_store",
                "corruption_offset": offset,
                "corruption_mask": 255,
            }
            role_detail[sid] = {"role": role_key, "corruption_offset": offset}
        elif role_key == "missing_primary_fallback":
            event = {
                "kind": "shard_missing",
                "mode": "primary_absent",
                "shard_id": sid,
                "volume_id": primary,
            }
            role_detail[sid] = {"role": role_key}
        elif role_key == "missing_primary_no_backup":
            event = {
                "kind": "shard_missing",
                "mode": "primary_absent_no_backup",
                "shard_id": sid,
                "volume_id": primary,
            }
            role_detail[sid] = {"role": role_key}
        else:  # pragma: no cover
            raise ValueError(f"未知注入角色: {role_key}")
        event["_order_pos"] = position[sid]
        raw_events.append(event)

    abort_lo, abort_hi = sel["abort_fraction_range"]
    abort_fraction = rng.uniform(float(abort_lo), float(abort_hi))
    abort_elapsed = rng.randint(40, 360)
    interrupt_event = {
        "kind": "transfer_interrupt",
        "mode": "mid_transfer",
        "order_index": k,
        "shard_id": interrupt_sid,
        "abort_fraction": round(abort_fraction, 6),
        "abort_elapsed_ticks": abort_elapsed,
        "partial_bytes": max(1, int(meta[interrupt_sid]["size"] * abort_fraction)),
        "_order_pos": k,
    }
    raw_events.append(interrupt_event)

    raw_events.sort(key=lambda event: (int(event["_order_pos"]), 0 if event["kind"] != "transfer_interrupt" else 1))
    events: List[Dict[str, Any]] = []
    interrupt_seq = None
    for seq, event in enumerate(raw_events, start=1):
        clean = {key: value for key, value in event.items() if not key.startswith("_")}
        clean["seq"] = seq
        events.append(clean)
        if clean["kind"] == "transfer_interrupt":
            interrupt_seq = seq

    # ---- 真值（仅供比对）：由注入计划与依赖闭包推导 ----
    hard_descendants = descendant_map[hard_sid]
    blocked_set = set(hard_descendants)
    ready_ids = [sid for sid in order if sid != hard_sid and sid not in blocked_set]
    summary_items = [(sid, meta[sid]["digest"]) for sid in ready_ids]
    plan_by_id = {step["shard_id"]: step for step in plan}
    truth = {
        "truth_type": "fixed-seed-oracle/1",
        "note": "仅供比对的真值：由固定种子生成的注入计划与依赖闭包推导，运行结果必须与本文件一致。",
        "seed": seed,
        "param_version": version,
        "order": order,
        "event_seq": {event["shard_id"] or event["kind"]: event["seq"] for event in events},
        "interrupt": {
            "event_seq": interrupt_seq,
            "order_index": k,
            "interrupted_shard_id": interrupt_sid,
            "resume_after_shard_id": order[k - 1],
            "resume_from_order_index": k,
            "nominal_checkpoint_complete_tick": plan_by_id[order[k - 1]]["planned_complete_tick"],
            "abort_elapsed_ticks": abort_elapsed,
        },
        "resume_shard_ids": order[k:],
        "ready_shard_ids": ready_ids,
        "ready_count": len(ready_ids),
        "retry_recovered_shard_ids": [
            sid for sid, detail in role_detail.items() if detail["role"] == "transient_checksum_retry"
        ],
        "fallback_recovered_shard_ids": [
            sid for sid, detail in role_detail.items() if detail["role"] == "persistent_checksum_fallback"
            or detail["role"] == "missing_primary_fallback"
        ],
        "final_failed_shard_ids": [hard_sid],
        "blocked_downstream_ids": hard_descendants,
        "unschedulable_shard_ids": [spec.shard_id for spec in fixture_specs],
        "expected_digest_summary": canonical_summary(version, summary_items),
        "injection_roles": {sid: detail["role"] for sid, detail in role_detail.items()},
    }

    # ---- 落盘样本文件 ----
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    store_root.mkdir(parents=True, exist_ok=True)
    for vol in volumes:
        (store_root / vol["volume_id"]).mkdir(parents=True, exist_ok=True)

    manifest_shards: List[Dict[str, Any]] = []
    for sid, info in meta.items():
        manifest_shards.append(
            {
                "shard_id": sid,
                "param_version": version,
                "volume_id": info["volume_id"],
                "backup_volume_id": info["backup_volume_id"],
                "dependencies": info["dependencies"],
                "size": info["size"],
                "declared_digest": info["digest"],
                "retry_limit": info["retry_limit"],
            }
        )
    for fixture in config.get("unschedulable_fixtures", []):
        sid = str(fixture["shard_id"])
        manifest_shards.append(
            {
                "shard_id": sid,
                "param_version": version,
                "volume_id": str(fixture["volume_id"]),
                "backup_volume_id": fixture.get("backup_volume_id"),
                "dependencies": [str(dep) for dep in fixture.get("dependencies", [])],
                "size": int(fixture["size"]),
                "declared_digest": next(s.declared_digest for s in fixture_specs if s.shard_id == sid),
                "retry_limit": int(config.get("default_retry_limit", 2)),
                "unschedulable_hint": fixture.get("reason_hint"),
            }
        )

    manifest = {
        "manifest_type": "parameter-shard-manifest/1",
        "param_version": version,
        "seed": seed,
        "digest_algorithm": "sha256",
        "generated_by": "prefetch.generate_samples",
        "shard_count": len(manifest_shards),
        "shards": manifest_shards,
    }
    volumes_doc = {"volumes_type": "storage-volume-declaration/1", "seed": seed, "volumes": volumes}
    events_doc = {
        "events_type": "injection-events/1",
        "seed": seed,
        "param_version": version,
        "event_count": len(events),
        "events": events,
    }

    dump_json(sample_dir / "manifest.json", manifest)
    dump_json(sample_dir / "volumes.json", volumes_doc)
    dump_json(sample_dir / "events.json", events_doc)
    dump_json(sample_dir / "truth.json", truth)

    # 卷内分片字节：主卷按注入计划放置（缺失则不放；持久损坏放坏字节），备用卷放正确副本
    for sid, info in meta.items():
        primary_dir = store_root / info["volume_id"]
        role_key = role_at.get(sid)
        if role_key in ("missing_primary_fallback", "missing_primary_no_backup"):
            pass  # 卷内分片缺失
        elif role_key == "persistent_checksum_fallback":
            offset = role_detail[sid]["corruption_offset"]
            corrupted = _flip_byte(info["payload"], offset, 0xFF)
            (primary_dir / f"{sid}.bin").write_bytes(corrupted)
        else:
            (primary_dir / f"{sid}.bin").write_bytes(info["payload"])
        backup_id = info["backup_volume_id"]
        if backup_id:
            backup_dir = store_root / str(backup_id)
            backup_dir.mkdir(parents=True, exist_ok=True)
            (backup_dir / f"{sid}.bin").write_bytes(info["payload"])

    return {
        "sample_dir": str(sample_dir),
        "seed": seed,
        "param_version": version,
        "order": order,
        "roles": role_at,
        "interrupt": truth["interrupt"],
        "truth": truth,
        "events": events,
        "files": [
            str(sample_dir / "manifest.json"),
            str(sample_dir / "volumes.json"),
            str(sample_dir / "events.json"),
            str(sample_dir / "truth.json"),
        ],
    }


def generate_from_config_path(config_path: Path | str) -> Dict[str, Any]:
    config = load_json(config_path)
    repo_root = Path(config_path).resolve().parent.parent
    return generate_all(config, repo_root=repo_root)
