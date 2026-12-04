"""局部重算（恢复闭包）与全量重跑的逐分片一致性比对。"""

from .constants import MODE_FULL, MODE_LOCAL


def _checkpoint_offsets(state, shard_id):
    return sorted(
        cp["iteration"]
        for cp in state["checkpoints"]
        if cp["shard_id"] == shard_id and not cp["evicted"]
    )


CAUSE_BY_FIELD = {
    "checkpoint_offsets": "检查点淘汰/保留策略差异导致保留的迭代偏移不一致",
    "final_metric": "恢复闭包遗漏或重算范围错误导致最终指标传播不一致",
    "total_iterations": "恢复偏移推进错误导致最终完成迭代数不一致",
    "status": "分片终态不一致，可能存在闭包未重算的脏状态",
}


def compare_states(local_state, full_state):
    """逐分片比对检查点迭代偏移与最终指标，报告首个不一致分片。"""
    local_shards = local_state["shards"]
    full_shards = full_state["shards"]
    differences = []
    for shard_id in sorted(set(local_shards) | set(full_shards)):
        if shard_id not in local_shards or shard_id not in full_shards:
            differences.append(
                {
                    "shard_id": shard_id,
                    "field": "presence",
                    "local": shard_id in local_shards,
                    "full": shard_id in full_shards,
                    "offset_delta": None,
                    "cause": "两侧可调度分片集合不一致",
                }
            )
            continue
        comparisons = (
            (
                "checkpoint_offsets",
                _checkpoint_offsets(local_state, shard_id),
                _checkpoint_offsets(full_state, shard_id),
            ),
            (
                "final_metric",
                local_shards[shard_id]["final_metric"],
                full_shards[shard_id]["final_metric"],
            ),
            (
                "total_iterations",
                local_shards[shard_id]["iteration"],
                full_shards[shard_id]["iteration"],
            ),
            (
                "status",
                local_shards[shard_id]["status"],
                full_shards[shard_id]["status"],
            ),
        )
        for field, local_value, full_value in comparisons:
            if local_value != full_value:
                offset_delta = None
                if field == "checkpoint_offsets":
                    local_last = local_value[-1] if local_value else 0
                    full_last = full_value[-1] if full_value else 0
                    offset_delta = local_last - full_last
                elif field == "total_iterations":
                    offset_delta = local_value - full_value
                differences.append(
                    {
                        "shard_id": shard_id,
                        "field": field,
                        "local": local_value,
                        "full": full_value,
                        "offset_delta": offset_delta,
                        "cause": CAUSE_BY_FIELD[field],
                    }
                )
    first = differences[0] if differences else None
    return {
        "local_mode": MODE_LOCAL,
        "full_mode": MODE_FULL,
        "consistent": not differences,
        "first_mismatch": first,
        "all_mismatches": differences,
        "shard_count": len(local_shards),
    }


def inject_bad_closure(local_state, shard_id):
    """测试钩子：故意漏掉一个闭包分片的重算，制造首个不一致用于验证归因。"""
    shard_state = local_state["shards"][shard_id]
    shard_state["final_metric"] = (shard_state["final_metric"] or 0) + 777
    return local_state
