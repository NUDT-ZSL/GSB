"""满足依赖的唯一预取次序与名义逻辑时刻编排。"""

from __future__ import annotations

import heapq
import math
from typing import Any, Dict, List, Tuple

from .manifest import MappingEntry, ShardSpec, VolumeDecl


def attempt_ticks(shard: ShardSpec, volume: VolumeDecl, verify_bytes_per_tick: int) -> Dict[str, int]:
    """单次拉取+校验的逻辑耗时（tick）。

    拉取耗时 = 卷访问延迟（响应建立） + ceil(字节数 / 卷吞吐)；
    校验耗时 = max(1, ceil(字节数 / 校验吞吐))，与真实逐字节哈希解耦但保持单调。
    """
    transfer_ticks = math.ceil(shard.size / max(1, volume.bytes_per_tick))
    verify_ticks = max(1, math.ceil(shard.size / max(1, verify_bytes_per_tick)))
    return {
        "access_latency_ticks": volume.access_latency,
        "transfer_ticks": transfer_ticks,
        "verify_ticks": verify_ticks,
        "total_ticks": volume.access_latency + transfer_ticks + verify_ticks,
    }


def unique_order(entries: Dict[str, MappingEntry]) -> List[str]:
    """Kahn 拓扑排序；每个可用集合按
    (卷访问延迟升序, 分片字节降序, 分片标识升序) 取最小键，得到唯一次序。"""
    schedulable = {sid: entry for sid, entry in entries.items() if entry.schedulable}
    indegree: Dict[str, int] = {sid: 0 for sid in schedulable}
    successors: Dict[str, List[str]] = {sid: [] for sid in schedulable}
    for sid, entry in schedulable.items():
        for dep in entry.shard.dependencies:
            if dep in schedulable:
                indegree[sid] += 1
                successors[dep].append(sid)

    heap: List[Tuple[int, int, str]] = []
    for sid, degree in indegree.items():
        if degree == 0:
            entry = schedulable[sid]
            heapq.heappush(heap, entry.priority_key)
    order: List[str] = []
    while heap:
        _, _, sid = heapq.heappop(heap)
        order.append(sid)
        for nxt in successors[sid]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                heapq.heappush(heap, schedulable[nxt].priority_key)
    if len(order) != len(schedulable):
        stuck = [sid for sid, degree in indegree.items() if degree > 0]
        raise RuntimeError(f"可调度集合中仍存在环，无法生成次序: {stuck}")
    return order


def build_plan(
    order: List[str],
    entries: Dict[str, MappingEntry],
    verify_bytes_per_tick: int,
) -> List[Dict[str, Any]]:
    """按唯一次序顺序推进逻辑时钟，给出每个分片的名义开始/完成时刻。"""
    plan: List[Dict[str, Any]] = []
    clock = 0
    for index, sid in enumerate(order):
        entry = entries[sid]
        shard = entry.shard
        volume = entry.volume
        assert volume is not None
        ticks = attempt_ticks(shard, volume, verify_bytes_per_tick)
        start = clock
        complete = clock + ticks["total_ticks"]
        plan.append(
            {
                "order_index": index,
                "shard_id": sid,
                "volume_id": volume.volume_id,
                "volume_name": volume.name,
                "dependencies": list(shard.dependencies),
                "size_bytes": shard.size,
                "priority_key": {
                    "volume_latency_asc": volume.access_latency,
                    "size_desc": -shard.size,
                    "shard_id_asc": sid,
                },
                "time_breakdown": ticks,
                "planned_start_tick": start,
                "planned_complete_tick": complete,
            }
        )
        clock = complete
    return plan


def verify_order_respects_dependencies(
    order: List[str], entries: Dict[str, MappingEntry]
) -> List[str]:
    """独立复核：次序中每个分片的全部前驱都排在它之前。"""
    position = {sid: index for index, sid in enumerate(order)}
    violations: List[str] = []
    for sid in order:
        for dep in entries[sid].shard.dependencies:
            if dep in position and position[dep] >= position[sid]:
                violations.append(f"{sid} 的前驱 {dep} 未排在前面")
    return violations
