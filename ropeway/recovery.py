"""Requirement 6: post-preemption group rebuild, migration and reload scope."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .checkpoint import verify_checkpoint_file
from .comm import build_comm_plan
from .util import BizCode, dump_json, load_json


def group_membership_diff(old_mapping: dict[str, Any],
                          new_mapping: dict[str, Any]) -> dict[str, Any]:
    """Compare RED/BCAST membership (node per ``(param, tp, dp)``)."""
    def index(mapping: dict[str, Any]) -> dict[tuple[str, int, int], dict[str, Any]]:
        return {
            (s["param_name"], int(s["tp_rank"]), int(s["dp_rank"])): s
            for s in mapping["shards"]
        }

    old_idx = index(old_mapping)
    new_idx = index(new_mapping)
    changes: list[dict[str, Any]] = []
    migrated_shards: list[dict[str, Any]] = []
    for key in sorted(set(old_idx) | set(new_idx)):
        old = old_idx.get(key)
        new = new_idx.get(key)
        if old is None or new is None:
            changes.append({"key": key, "change": "shard_set_change"})
            continue
        if old["owner_node"] != new["owner_node"]:
            change = {
                "param_name": key[0], "tp_rank": key[1], "dp_rank": key[2],
                "shard_id": new["shard_id"],
                "old_node": old["owner_node"], "new_node": new["owner_node"],
                "reduce_group_id": f"RED::{key[0]}::tp{key[1]}",
                "broadcast_group_id": f"BCAST::{key[0]}::tp{key[1]}",
            }
            changes.append(change)
            migrated_shards.append({
                "shard_id": new["shard_id"],
                "param_name": key[0], "tp_rank": key[1], "dp_rank": key[2],
                "old_node": old["owner_node"], "new_node": new["owner_node"],
            })
    return {
        "membership_changes": changes,
        "migrated_shards": migrated_shards,
        "migrated_shard_ids": sorted(m["shard_id"] for m in migrated_shards),
        "changed_group_count": len({c["reduce_group_id"] for c in changes if "reduce_group_id" in c}),
    }


def find_latest_durable_checkpoint(
    checkpoint_root: str | Path, shard_id: str, committed_step: int
) -> Path | None:
    """Find the newest versioned durable checkpoint at/before committed_step."""
    root = Path(checkpoint_root) / "durable"
    candidates = sorted(root.glob(f"step_*/{shard_id}.json")) if root.exists() else []
    best: Path | None = None
    best_step = -1
    for path in candidates:
        try:
            step = int(path.parent.name.split("_")[1])
        except (IndexError, ValueError):
            continue
        if step <= committed_step and step > best_step:
            best = path
            best_step = step
    return best


def plan_recovery(
    *,
    preempt: dict[str, Any],
    old_mapping: dict[str, Any],
    new_mapping: dict[str, Any],
    bound: dict[str, Any],
    checkpoint_root: str | Path,
) -> dict[str, Any]:
    """Build the recovery plan: rebuild groups, scope reloads, closure."""
    diff = group_membership_diff(old_mapping, new_mapping)
    bound_by_shard = {row["shard_id"]: row for row in bound["shard_bounds"]}
    committed_step = int(bound["last_committed_step_index"])

    rebuilt_plan = build_comm_plan(new_mapping)
    rebuilt_groups_summary = {
        "gradient_reduce_groups": [
            {"group_id": g["group_id"], "node_order": g["node_order"],
             "reduction_order": g["reduction_order"], "round_count": g["round_count"]}
            for g in rebuilt_plan["gradient_reduce_groups"]
        ],
        "parameter_broadcast_groups": [
            {"group_id": g["group_id"], "node_order": g["node_order"],
             "anchor_node": g["anchor_node"], "round_count": g["round_count"]}
            for g in rebuilt_plan["parameter_broadcast_groups"]
        ],
        "metrics": rebuilt_plan["metrics"],
    }

    reload_actions: list[dict[str, Any]] = []
    closure_rows: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    migrated_ids = set(diff["migrated_shard_ids"])
    per_dp_bound = bound["microbatch_lower_bound"]["per_dp"]

    for migration in diff["migrated_shards"]:
        sid = migration["shard_id"]
        bound_row = bound_by_shard[sid]
        ckpt_path = find_latest_durable_checkpoint(checkpoint_root, sid, committed_step)
        action: dict[str, Any] = {
            "shard_id": sid,
            "old_node": migration["old_node"],
            "new_node": migration["new_node"],
            "reload_scope": "migrated_shard_only",
            "source_checkpoint": str(ckpt_path) if ckpt_path else None,
            "source_kind": "durable_versioned",
            "committed_step_used": committed_step,
            "closure_mb_indices": bound_row["recompute_closure_mb_indices"],
            "closure_sample_count": per_dp_bound[str(migration["dp_rank"])][
                "recompute_closure_sample_count"],
        }
        if ckpt_path is None:
            action["status"] = "blocked_missing_checkpoint"
            action["code"] = BizCode.E_CKPT_MISSING
            blocked.append({"shard_id": sid, "code": BizCode.E_RECOVERY_BLOCKED,
                            "reason": "no durable checkpoint available for migrated shard"})
        else:
            payload, defects = verify_checkpoint_file(ckpt_path)
            if defects:
                action["status"] = "blocked_checkpoint_invalid"
                action["defects"] = defects
                blocked.append({"shard_id": sid, "code": BizCode.E_RECOVERY_BLOCKED,
                                "reason": "; ".join(d["reason"] for d in defects)})
            else:
                action["status"] = "ready_to_reload"
                action["checkpoint_sha256"] = payload["integrity"]["state_sha256"]
                action["loaded_opt_step"] = payload["state"]["opt_step"]
        reload_actions.append(action)

        closure_rows.append({
            "shard_id": sid,
            "dp_rank": migration["dp_rank"],
            "new_owner_node": migration["new_node"],
            "recompute_mb_indices": bound_row["recompute_closure_mb_indices"],
            "recompute_rule": "re-run forward/backward for the processed prefix "
                              "of the open accumulation step to rebuild grad accum",
        })

    unaffected = [
        s["shard_id"] for s in old_mapping["shards"] if s["shard_id"] not in migrated_ids
    ]

    # Recovery parameter-transfer pairs: archive checkpoint store -> new node.
    transfer_pairs = [
        {
            "round": 0,
            "phase": "recovery_parameter_broadcast",
            "source_node": "node-archive-01",
            "target_node": action["new_node"],
            "source_shard": action["shard_id"],
            "target_shard": action["shard_id"],
            "payload": "durable parameter+momentum+variance checkpoint",
            "source_checkpoint": action["source_checkpoint"],
        }
        for action in reload_actions if action.get("source_checkpoint")
    ]

    return {
        "schema": "ropeway.recovery_plan.v1",
        "preempt_id": preempt.get("preempt_id"),
        "target_node": preempt.get("target_node_id"),
        "fire_at": preempt.get("fire_at"),
        "old_mapping_config_id": old_mapping.get("config_id"),
        "new_mapping_config_id": new_mapping.get("config_id"),
        "membership_diff": diff,
        "rebuilt_communication_groups": rebuilt_groups_summary,
        "recovery_transfer_pairs": transfer_pairs,
        "reload_actions": reload_actions,
        "unaffected_shard_count": len(unaffected),
        "unaffected_shards_retained_in_memory": unaffected,
        "recompute_closure": closure_rows,
        "blocked_shards": blocked,
        "recovery_feasible": not blocked,
        "alignment_principle": "Reload only migrated shards from their last "
                               "durable optimizer-state checkpoint; replay the "
                               "open-step microbatch closure so gradient "
                               "accumulators are reconstructed identically; "
                               "unaffected shards retain their accumulators.",
    }


def write_recovery_artifacts(case_dir: str | Path, plan: dict[str, Any]) -> tuple[Path, Path]:
    case = Path(case_dir)
    recovery_path = dump_json(case / "recovery_plan.json", plan)
    closure = {
        "schema": "ropeway.recompute_closure.v1",
        "preempt_id": plan["preempt_id"],
        "closure_by_shard": plan["recompute_closure"],
        "transfer_pairs": plan["recovery_transfer_pairs"],
    }
    closure_path = dump_json(case / "recompute_closure.json", closure)
    return recovery_path, closure_path


def load_recovery_plan(path: str | Path) -> dict[str, Any]:
    return load_json(path)
