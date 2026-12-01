"""抢占恢复推导与晚到补传（回填）分析。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .anomaly import compare_backfill_windows, parse_time
from .planner import ConsumptionPlan, SamplingConfig, shard_key_list


class RecoveryError(ValueError):
    pass


@dataclass
class RecoveryDerivation:
    event_id: str
    occurred_at: str
    run_id: str
    committed_updates: int
    checkpoint_id: str
    active_global_step: int
    completed_microbatches_in_step: int
    grad_accum_steps: int
    micro_batch_size: int
    world_size: int
    done_mb_ordinal: int
    resume_global_step: int
    resume_mb_index_in_step: int
    total_microbatches_per_rank: int
    per_rank_lower_bound: dict[str, Any]
    invariants: dict[str, Any]
    resume_segment: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


def derive_recovery(event: dict[str, Any], plan: ConsumptionPlan) -> RecoveryDerivation:
    """从抢占事件与位点计划推导安全续训下界。

    对齐关系：检查点保存的是已完成优化器更新数 ``committed_updates``
    （全局步 0..committed-1 已提交）；抢占发生在索引为
    ``active_global_step`` 的累积窗口内，该窗口已完成
    ``completed_microbatches_in_step`` 个微批（微批账本可核对）。
    安全下界 = 已完成微批序数之和，恢复从下一个未消费微批开始。
    """

    cfg: SamplingConfig = plan.config
    event_id = str(event.get("event_id", "<unknown>"))
    checkpoint = event.get("checkpoint", {}) or {}
    state = event.get("training_state", {}) or {}

    try:
        committed = int(checkpoint.get("committed_optimizer_steps", state.get("committed_optimizer_steps")))
        active_step = int(state.get("global_step", checkpoint.get("global_step")))
        completed_in_step = int(state.get("completed_microbatches_in_step", 0))
    except (KeyError, TypeError, ValueError) as exc:
        raise RecoveryError(f"抢占事件缺少对齐字段: {exc}") from exc

    if active_step != committed:
        raise RecoveryError(
            f"事件对齐矛盾：checkpoint 已提交更新数={committed}，"
            f"事件所在全局步索引={active_step}（二者应相等，因为步 {committed} 正在累积）"
        )
    if not (0 <= completed_in_step < cfg.grad_accum_steps):
        raise RecoveryError(
            f"已完成微批数 {completed_in_step} 不在 [0, {cfg.grad_accum_steps}) 内"
        )

    done_ordinal = committed * cfg.grad_accum_steps + completed_in_step
    total_mb = plan.total_microbatches_per_rank
    if done_ordinal >= total_mb:
        raise RecoveryError(
            f"已完成微批序数 {done_ordinal} 已达到计划总量 {total_mb}，无需续训"
        )

    resume_step = done_ordinal // cfg.grad_accum_steps
    resume_mb_in_step = done_ordinal % cfg.grad_accum_steps
    if resume_step != active_step or resume_mb_in_step != completed_in_step:
        raise RecoveryError("微批序数与全局步/步内微批对齐关系推导失败")

    per_rank: dict[str, Any] = {}
    resume_key_count = 0
    for rank in sorted(plan.ranks):
        rank_plan = plan.ranks[rank]
        cursor = done_ordinal * cfg.micro_batch_size
        cursor_location = rank_plan.locate_stream_offset(cursor)
        target_mb = rank_plan.microbatch(done_ordinal)
        per_rank[str(rank)] = {
            "rank": rank,
            "shard_assignment": list(rank_plan.shard_ids),
            "lower_bound_cursor": cursor_location,
            "resume_global_step": resume_step,
            "resume_mb_index_in_step": resume_mb_in_step,
            "resume_mb_ordinal": done_ordinal,
            "target_microbatch": target_mb.to_dict(),
            "first_consumed_key": target_mb.key_sites[0].to_dict(),
        }
        resume_key_count += (total_mb - done_ordinal) * cfg.micro_batch_size

    invariants = {
        "lower_not_before_committed_step": {
            "passed": done_ordinal >= committed * cfg.grad_accum_steps,
            "done_mb_ordinal": done_ordinal,
            "committed_step_boundary_ordinal": committed * cfg.grad_accum_steps,
            "description": "微批下界不回退到已提交优化器步边界之前",
        },
        "lower_not_past_unconsumed_samples": {
            "passed": done_ordinal < total_mb,
            "done_mb_ordinal": done_ordinal,
            "total_microbatches_per_rank": total_mb,
            "next_cursor_within_pool": done_ordinal * cfg.micro_batch_size
            < plan.ranks[0].pool_length,
            "description": "微批下界不越过尚未消费的样本",
        },
        "alignment_consistent": {
            "passed": True,
            "resume_global_step": resume_step,
            "resume_mb_index_in_step": resume_mb_in_step,
            "description": "resume_global_step = done_ordinal // G，步内下界 = done_ordinal % G",
        },
    }

    resume_segment = {
        "mb_ordinal_range": [done_ordinal, total_mb],
        "global_step_range": [resume_step, plan.global_step_count - 1],
        "microbatches_per_rank": total_mb - done_ordinal,
        "keys_per_rank": (total_mb - done_ordinal) * cfg.micro_batch_size,
        "total_keys_across_ranks": resume_key_count,
    }

    return RecoveryDerivation(
        event_id=event_id,
        occurred_at=str(event.get("occurred_at", "")),
        run_id=str(event.get("run_id", "")),
        committed_updates=committed,
        checkpoint_id=str(checkpoint.get("checkpoint_id", "")),
        active_global_step=active_step,
        completed_microbatches_in_step=completed_in_step,
        grad_accum_steps=cfg.grad_accum_steps,
        micro_batch_size=cfg.micro_batch_size,
        world_size=cfg.world_size,
        done_mb_ordinal=done_ordinal,
        resume_global_step=resume_step,
        resume_mb_index_in_step=resume_mb_in_step,
        total_microbatches_per_rank=total_mb,
        per_rank_lower_bound=per_rank,
        invariants=invariants,
        resume_segment=resume_segment,
    )


def analyze_late_arrivals(
    pre_index: dict[str, Any],
    post_index: dict[str, Any],
    samples_by_key: dict[str, dict[str, Any]],
    config: dict[str, Any],
    *,
    consumed_keys: set[str] | None = None,
) -> dict[str, Any]:
    """对比抢占前后分片索引，识别追加的更早采集样本并评估回填与窗口影响。"""

    cfg = SamplingConfig.from_dict(config)
    rank_of_shard = {
        shard_id: rank
        for rank, shard_ids in cfg.rank_shards.items()
        for shard_id in shard_ids
    }
    pre_entries = {str(s["shard_id"]): s for s in pre_index.get("shards", [])}
    post_entries = {str(s["shard_id"]): s for s in post_index.get("shards", [])}
    consumed_keys = consumed_keys or set()

    affected: list[dict[str, Any]] = []
    all_skipped_keys: list[str] = []
    for shard_id in post_entries:
        pre_keys = shard_key_list(pre_index, shard_id) if shard_id in pre_entries else []
        post_keys = shard_key_list(post_index, shard_id)
        pre_set = set(pre_keys)
        added_keys = [key for key in post_keys if key not in pre_set]
        if not added_keys:
            continue

        pre_times = [parse_time(pre_entries[shard_id]["first_collected_at"])] if pre_keys else []
        pre_min = min(pre_times) if pre_times else None
        key_details = []
        earlier_count = 0
        for offset, key in enumerate(post_keys):
            if key not in added_keys:
                continue
            sample = samples_by_key.get(key, {})
            collected_at = sample.get("collected_at", "")
            collected_dt = parse_time(collected_at) if collected_at else None
            is_earlier = pre_min is not None and collected_dt is not None and collected_dt < pre_min
            if is_earlier:
                earlier_count += 1
            key_details.append(
                {
                    "key": key,
                    "post_shard_offset": offset,
                    "collected_at": collected_at,
                    "ingested_at": sample.get("ingested_at", ""),
                    "retransmission": bool(sample.get("retransmission", False)),
                    "earlier_than_previous_min": is_earlier,
                    "stroke_rate_spm": sample.get("channels", {}).get("stroke_rate_spm"),
                    "in_preempted_or_resume_ledger": key in consumed_keys,
                }
            )

        backfill_required = earlier_count > 0
        window_impact = compare_backfill_windows(
            shard_id, pre_keys, post_keys, samples_by_key, config
        )
        skipped_keys = [detail["key"] for detail in key_details if not detail["in_preempted_or_resume_ledger"]]
        all_skipped_keys.extend(skipped_keys)
        affected.append(
            {
                "shard_id": shard_id,
                "rank": rank_of_shard.get(shard_id),
                "pre_key_count": len(pre_keys),
                "post_key_count": len(post_keys),
                "added_key_count": len(added_keys),
                "earlier_collected_count": earlier_count,
                "backfill_required": backfill_required,
                "added_keys": key_details,
                "skipped_keys": skipped_keys,
                "window_impact": window_impact,
                "backfill_plan": {
                    "strategy": "append_backfill_microbatches",
                    "micro_batch_size": cfg.micro_batch_size,
                    "groups": _backfill_groups(added_keys, cfg.micro_batch_size),
                },
            }
        )

    return {
        "schema": "rowing-kernel/late-arrivals/v1",
        "affected_shard_count": len(affected),
        "affected_shard_ids": [item["shard_id"] for item in affected],
        "total_added_keys": sum(item["added_key_count"] for item in affected),
        "skipped_retransmission_keys": all_skipped_keys,
        "backfill_shard_ids": [item["shard_id"] for item in affected if item["backfill_required"]],
        "shards": affected,
    }


def _backfill_groups(keys: list[str], batch_size: int) -> list[dict[str, Any]]:
    groups = []
    for group_index, start in enumerate(range(0, len(keys), batch_size)):
        chunk = keys[start : start + batch_size]
        groups.append(
            {
                "backfill_group": group_index,
                "keys": chunk,
                "size": len(chunk),
                "padding_required": max(0, batch_size - len(chunk)),
            }
        )
    return groups
