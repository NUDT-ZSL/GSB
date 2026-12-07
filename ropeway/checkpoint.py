"""Requirement 5: per-shard checkpoint persistence and post-save audit."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .util import (
    BizCode,
    data_hash,
    dump_json,
    load_json,
    sha256_text,
)

CHECKPOINT_SCHEMA = "ropeway.shard_checkpoint.v1"


def group_members_for_shard(comm_plan: dict[str, Any], shard: dict[str, Any]) -> dict[str, Any]:
    red_id = f"RED::{shard['param_name']}::tp{shard['tp_rank']}"
    bcast_id = f"BCAST::{shard['param_name']}::tp{shard['tp_rank']}"
    red = next(g for g in comm_plan["gradient_reduce_groups"] if g["group_id"] == red_id)
    bcast = next(g for g in comm_plan["parameter_broadcast_groups"] if g["group_id"] == bcast_id)
    return {
        "reduce_group_id": red_id,
        "reduce_order_shard_ids": red["reduction_order"],
        "reduce_node_order": red["node_order"],
        "broadcast_group_id": bcast_id,
        "broadcast_order_shard_ids": bcast["broadcast_order"],
        "broadcast_node_order": bcast["node_order"],
        "anchor_node": bcast["anchor_node"],
    }


def build_checkpoint_payload(
    state: Any,
    shard: dict[str, Any],
    position: dict[str, Any],
    group_members: dict[str, Any],
    *,
    save_kind: str,
    preempt: dict[str, Any] | None,
    optimizer_cfg: dict[str, Any],
) -> dict[str, Any]:
    blob = state.state_blob()
    integrity = {
        "state_sha256": sha256_text(data_hash(blob)),
        "state_elements": len(state.theta) * 3,
        "components": ["parameter", "optimizer_momentum", "optimizer_variance",
                       "comm_group_members"],
    }
    return {
        "schema": CHECKPOINT_SCHEMA,
        "checkpoint_kind": save_kind,
        "shard_id": shard["shard_id"],
        "param_name": shard["param_name"],
        "tp_rank": shard["tp_rank"],
        "dp_rank": shard["dp_rank"],
        "owner_node_at_save": state.owner_node,
        "preempt_id": preempt.get("preempt_id") if preempt else None,
        "save_coordinate": preempt.get("fire_at") if preempt else position.get("coordinate"),
        "optimizer": optimizer_cfg,
        "state": blob,
        "position": position,
        "comm_group_members": group_members,
        "integrity": integrity,
    }


def save_checkpoint_file(dir_path: str | Path, payload: dict[str, Any]) -> Path:
    target_dir = Path(dir_path)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{payload['shard_id']}.json"
    dump_json(path, payload)
    return path


def verify_checkpoint_file(path: str | Path) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """Load and cryptographically verify a checkpoint file."""
    path = Path(path)
    defects: list[dict[str, str]] = []
    if not path.exists():
        return None, [{"code": BizCode.E_CKPT_MISSING,
                       "reason": f"checkpoint file absent: {path.name}"}]
    try:
        payload = load_json(path)
    except Exception as exc:  # corrupted JSON
        return None, [{"code": BizCode.E_CKPT_CHECKSUM,
                       "reason": f"checkpoint unreadable: {exc}"}]
    expected_hash = payload.get("integrity", {}).get("state_sha256")
    actual_hash = sha256_text(data_hash(payload["state"]))
    if expected_hash != actual_hash:
        defects.append({
            "code": BizCode.E_CKPT_CHECKSUM,
            "reason": f"state checksum mismatch (expected {expected_hash}, got {actual_hash})",
        })
    members = payload.get("comm_group_members") or {}
    for key in ("reduce_group_id", "reduce_node_order", "broadcast_node_order"):
        if not members.get(key):
            defects.append({"code": BizCode.E_CKPT_GROUP_MEMBERS,
                            "reason": f"comm group member field {key!r} missing or empty"})
            break
    return payload, defects


def audit_checkpoints(
    checkpoint_dir: str | Path,
    mapping: dict[str, Any],
    bound: dict[str, Any],
    *,
    label: str = "checkpoint-audit",
    expected_shard_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Audit every shard checkpoint in a directory against the safe bound.

    A checkpoint is ``resumable`` only when the file exists, its state
    checksum matches, its comm-group membership is complete and its saved
    position lies inside the consumed interval described by the bound.
    """
    directory = Path(checkpoint_dir)
    shards = mapping["shards"]
    expected = expected_shard_ids or [s["shard_id"] for s in shards]
    bound_by_shard = {row["shard_id"]: row for row in bound["shard_bounds"]}
    per_dp = bound["microbatch_lower_bound"]["per_dp"]

    results: list[dict[str, Any]] = []
    non_resumable: list[dict[str, Any]] = []
    resumable: list[str] = []

    for shard_id in expected:
        shard = next((s for s in shards if s["shard_id"] == shard_id), None)
        path = directory / f"{shard_id}.json"
        payload, defects = verify_checkpoint_file(path)
        entry: dict[str, Any] = {"shard_id": shard_id, "checkpoint_file": str(path)}
        if payload is None:
            entry["resumable"] = False
            entry["findings"] = defects
            non_resumable.append(entry)
            results.append(entry)
            continue

        findings = list(defects)
        position = payload.get("position") or {}
        dp_rank = int(payload.get("dp_rank", -1))
        dp_info = per_dp.get(str(dp_rank), {})
        bound_row = bound_by_shard.get(shard_id, {})

        claimed_slots = position.get("mb_done_in_open")
        limit_slots = int(bound["interrupt"]["completed_slots"])
        if not isinstance(claimed_slots, int) or isinstance(claimed_slots, bool):
            findings.append({"code": BizCode.E_CKPT_POSITION_DISORDER,
                             "reason": "position.mb_done_in_open is not an integer"})
        elif claimed_slots < 0 or claimed_slots > 4:
            findings.append({"code": BizCode.E_CKPT_POSITION_DISORDER,
                             "reason": f"mb_done_in_open={claimed_slots} outside [0,K=4]"})
        elif claimed_slots > limit_slots:
            findings.append({
                "code": BizCode.E_CKPT_POSITION_BEYOND,
                "reason": f"checkpoint claims {claimed_slots} finished slots but the "
                          f"ledger/bound only has {limit_slots} consumed at interrupt",
            })

        claimed_samples = position.get("samples_consumed_in_dp_at_save")
        consumed_limit = dp_info.get("consumed_sample_count_at_interrupt")
        if isinstance(claimed_samples, int) and isinstance(consumed_limit, int):
            if claimed_samples > consumed_limit:
                findings.append({
                    "code": BizCode.E_CKPT_POSITION_BEYOND,
                    "reason": f"position samples={claimed_samples} beyond consumed "
                              f"interval end {consumed_limit} for dp{dp_rank}",
                })

        claimed_opt_step = int((payload.get("state") or {}).get("opt_step", -1))
        expected_opt_step = int(bound_row.get("committed_optimizer_step_count", -1))
        if claimed_opt_step != expected_opt_step:
            findings.append({
                "code": BizCode.E_CKPT_POSITION_DISORDER,
                "reason": f"optimizer state opt_step={claimed_opt_step} but the "
                          f"committed frontier is {expected_opt_step}",
            })

        entry.update({
            "resumable": not findings,
            "findings": findings,
            "saved_owner_node": payload.get("owner_node_at_save"),
            "opt_step": claimed_opt_step,
            "mb_done_in_open": claimed_slots,
            "checkpoint_kind": payload.get("checkpoint_kind"),
        })
        results.append(entry)
        if findings:
            non_resumable.append(entry)
        else:
            resumable.append(shard_id)

    return {
        "schema": "ropeway.checkpoint_audit.v1",
        "label": label,
        "checkpoint_dir": str(directory),
        "expected_shard_count": len(expected),
        "checked_shard_count": len(results),
        "resumable_count": len(resumable),
        "non_resumable_count": len(non_resumable),
        "resumable_shards": resumable,
        "non_resumable_checkpoints": non_resumable,
        "all_resumable": not non_resumable,
        "results": results,
    }


def reset_directory(path: str | Path) -> Path:
    target = Path(path)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    return target
