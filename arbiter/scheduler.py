"""按就绪时刻与终端优先级加权裁决合并顺序。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

from .diagnosis import evaluate_dependencies
from .model import DependencyGraph, WeightedChoice


DEFAULT_WEIGHTS = {
    "ready_time": 1.0,
    "terminal_priority": 1.0,
    "waited_rounds": 2.0,
}


@dataclass
class SchedulerState:
    """调度器可持久化状态（检查点续算的核心数据）。"""

    clock: int = 0
    round_index: int = 0
    merged: List[str] = field(default_factory=list)
    completion_time: Dict[str, int] = field(default_factory=dict)
    first_ready_round: Dict[str, int] = field(default_factory=dict)
    choices: List[WeightedChoice] = field(default_factory=list)

    @property
    def merged_set(self) -> Set[str]:
        return set(self.merged)


def ready_time_of(graph: DependencyGraph, batch_id: str, completion_time: Dict[str, int]) -> int:
    """就绪时刻 = 已完成前置批次完成时刻的最大值（无前驱已完成取 0）。

    就绪判定按制品存在性进行（业务要求 3）：同一制品可能有多个产出者，
    批次只需其中一个合格产出者完成合并即就绪，因此未合并的可选产出者
    不参与门控，只统计已经完成合并的直接前置批次。
    """
    completed = [
        node
        for node in graph.predecessor_set(batch_id)
        if node in completion_time
    ]
    if not completed:
        return 0
    return max(completion_time[node] for node in completed)


def weighted_score(
    ready_time: int,
    terminal_priority: int,
    waited_rounds: int,
    weights: Dict[str, float],
) -> Tuple[float, Dict[str, float]]:
    parts = {
        "ready_time": weights["ready_time"] * ready_time,
        "terminal_priority": weights["terminal_priority"] * terminal_priority,
        "waited_rounds": weights["waited_rounds"] * waited_rounds,
    }
    return sum(parts.values()), parts


def run_scheduler(
    graph: DependencyGraph,
    cyclic_set: Set[str],
    weights: Optional[Dict[str, float]] = None,
    state: Optional[SchedulerState] = None,
    stop_after: Optional[int] = None,
    on_round: Optional[Callable[[SchedulerState], None]] = None,
) -> SchedulerState:
    """逐轮从就绪批次中选择加权分数最高者合并并推进逻辑时钟。

    ``state`` 可由检查点恢复后传入以实现断点续算；``stop_after`` 限制本次
    最多再执行的合并轮数，用于模拟进程中断；每轮结束触发 ``on_round`` 回调。
    """
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    state = state or SchedulerState()
    merged_set = state.merged_set
    executed = 0

    while True:
        if stop_after is not None and executed >= stop_after:
            break

        candidates: List[str] = []
        for batch_id in sorted(graph.batches):
            if batch_id in cyclic_set or batch_id in merged_set:
                continue
            blocked = evaluate_dependencies(graph, batch_id, merged_set, cyclic_set)
            if not blocked:
                candidates.append(batch_id)

        if not candidates:
            break

        for batch_id in candidates:
            state.first_ready_round.setdefault(batch_id, state.round_index)

        scored = []
        for batch_id in candidates:
            manifest = graph.batches[batch_id]
            rtime = ready_time_of(graph, batch_id, state.completion_time)
            waited = state.round_index - state.first_ready_round[batch_id]
            score, parts = weighted_score(rtime, manifest.terminal_priority, waited, weights)
            scored.append((batch_id, rtime, waited, score, parts))

        # 分数最高者优先；平局按终端优先级降序、批次标识升序，保证确定性。
        scored.sort(
            key=lambda item: (
                -item[3],
                -graph.batches[item[0]].terminal_priority,
                item[0],
            )
        )
        chosen, rtime, waited, score, parts = scored[0]

        state.round_index += 1
        state.clock += 1
        state.merged.append(chosen)
        merged_set.add(chosen)
        state.completion_time[chosen] = state.clock
        state.choices.append(
            WeightedChoice(
                round_index=state.round_index,
                batch_id=chosen,
                ready_time=rtime,
                terminal_priority=graph.batches[chosen].terminal_priority,
                waited_rounds=waited,
                score=round(score, 10),
                score_parts={key: round(value, 10) for key, value in parts.items()},
            )
        )
        executed += 1
        if on_round is not None:
            on_round(state)

    return state


def pending_batches(graph: DependencyGraph, state: SchedulerState, cyclic_set: Set[str]) -> List[str]:
    """未进入合并候选（循环）与未完成合并（阻塞）的批次集合。"""
    merged_set = state.merged_set
    return sorted(
        batch_id
        for batch_id in graph.batches
        if batch_id not in merged_set and batch_id not in cyclic_set
    )
