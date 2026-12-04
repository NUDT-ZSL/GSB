"""检查点定位、存储配额裁决与保留/淘汰清单。"""


def make_checkpoint(shard_id, iteration, clock, size=1):
    return {
        "checkpoint_id": f"{shard_id}-cp{iteration:03d}",
        "shard_id": shard_id,
        "iteration": iteration,
        "created_clock": clock,
        "last_used": clock,
        "size": size,
        "superseded": False,
        "evicted": False,
    }


def live_checkpoints(checkpoints):
    return [cp for cp in checkpoints if not cp["evicted"]]


def nearest_checkpoint(checkpoints, shard_id):
    """返回受影响分片最近的可用检查点；无则 None（需从起点重算）。"""
    candidates = [
        cp
        for cp in live_checkpoints(checkpoints)
        if cp["shard_id"] == shard_id
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda cp: (cp["iteration"], cp["created_clock"]))


def mark_superseded(checkpoints, shard_id, latest_iteration):
    """同分片更新的检查点就位后，旧检查点标记为冗余。"""
    for cp in live_checkpoints(checkpoints):
        if cp["shard_id"] == shard_id and cp["iteration"] < latest_iteration:
            cp["superseded"] = True


def enforce_retention(checkpoints, resources, pinned_ids, clock):
    """按存储配额与保留策略裁决保留集合与淘汰清单。

    强制保留：被未完成分片或恢复流程引用的检查点（pinned_ids）。
    淘汰次序：先淘汰同分片冗余（旧）检查点，再按最近使用时刻 LRU 淘汰，
    同刻按分片标识、迭代偏移排序保证确定性。
    """
    quota = resources["storage_quota_units"]
    size = resources.get("checkpoint_size", 1)
    evictions = []
    live = live_checkpoints(checkpoints)

    latest_by_shard = {}
    for cp in live:
        latest_by_shard[cp["shard_id"]] = max(
            latest_by_shard.get(cp["shard_id"], -1), cp["iteration"]
        )

    def storage_used():
        return sum(size for cp in live_checkpoints(checkpoints))

    def evict(cp, reason):
        cp["evicted"] = True
        cp["evicted_clock"] = clock
        evictions.append(
            {
                "checkpoint_id": cp["checkpoint_id"],
                "shard_id": cp["shard_id"],
                "iteration": cp["iteration"],
                "last_used": cp["last_used"],
                "reason": reason,
                "pinned": cp["checkpoint_id"] in pinned_ids,
            }
        )

    # 第一轮：冗余度优先（被新检查点取代且未被钉住）。
    redundant = sorted(
        [
            cp
            for cp in live_checkpoints(checkpoints)
            if cp["superseded"]
            and cp["iteration"] < latest_by_shard[cp["shard_id"]]
            and cp["checkpoint_id"] not in pinned_ids
        ],
        key=lambda cp: (cp["last_used"], cp["shard_id"], cp["iteration"]),
    )
    for cp in redundant:
        if storage_used() <= quota:
            break
        evict(cp, "redundant：同分片已有更新检查点，且无未完成/恢复引用")

    # 第二轮：仍超配额时按 LRU 淘汰，钉住项强制保留。
    lru_pool = sorted(
        [cp for cp in live_checkpoints(checkpoints) if cp["checkpoint_id"] not in pinned_ids],
        key=lambda cp: (cp["last_used"], cp["shard_id"], cp["iteration"]),
    )
    for cp in lru_pool:
        if storage_used() <= quota:
            break
        evict(cp, "lru：存储配额不足，最近使用时刻最早且无强制保留引用")

    retained = [cp["checkpoint_id"] for cp in live_checkpoints(checkpoints)]
    over_quota = storage_used() > quota
    if over_quota:
        blocked = [
            cp["checkpoint_id"]
            for cp in live_checkpoints(checkpoints)
            if cp["checkpoint_id"] in pinned_ids
        ]
        evictions.append(
            {
                "checkpoint_id": None,
                "reason": f"配额仍超限：强制保留检查点 {sorted(blocked)} 不可淘汰",
                "pinned": True,
            }
        )
    return {
        "retained": retained,
        "evictions": evictions,
        "storage_used": storage_used(),
        "storage_quota": quota,
        "over_quota": over_quota,
        "clock": clock,
    }
