"""Chunked TopK reduction, stable softmax, and nucleus sampling."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math
from typing import Iterable, Sequence

import numpy as np

from .determinism import sample_index_from_cumulative, uniform_for_step


@dataclass(frozen=True)
class RankedToken:
    value: float
    index: int


def is_better(left: RankedToken, right: RankedToken) -> bool:
    """Deterministic order: value descending, then token index ascending."""

    return left.value > right.value or (
        left.value == right.value and left.index < right.index
    )


def is_worse(left: RankedToken, right: RankedToken) -> bool:
    return left.value < right.value or (
        left.value == right.value and left.index > right.index
    )


class _WorstHeap:
    """Bounded min-heap whose root is the currently worst retained token."""

    __slots__ = ("items", "comparisons")

    def __init__(self) -> None:
        self.items: list[RankedToken] = []
        self.comparisons = 0

    def peek(self) -> RankedToken:
        return self.items[0]

    def push(self, item: RankedToken) -> None:
        self.items.append(item)
        position = len(self.items) - 1
        while position > 0:
            parent = (position - 1) // 2
            self.comparisons += 1
            if is_worse(self.items[position], self.items[parent]):
                self.items[position], self.items[parent] = (
                    self.items[parent],
                    self.items[position],
                )
                position = parent
            else:
                break

    def replace_root(self, item: RankedToken) -> None:
        self.items[0] = item
        position = 0
        size = len(self.items)
        while True:
            left = position * 2 + 1
            if left >= size:
                break
            worst_child = left
            right = left + 1
            if right < size:
                self.comparisons += 1
                if is_worse(self.items[right], self.items[left]):
                    worst_child = right
            self.comparisons += 1
            if is_worse(self.items[worst_child], self.items[position]):
                self.items[position], self.items[worst_child] = (
                    self.items[worst_child],
                    self.items[position],
                )
                position = worst_child
            else:
                break

    def sorted_best_first(self) -> list[RankedToken]:
        ordered: list[RankedToken] = []
        for item in self.items:
            position = len(ordered)
            while position > 0:
                self.comparisons += 1
                if is_better(item, ordered[position - 1]):
                    position -= 1
                else:
                    break
            ordered.insert(position, item)
        return ordered


@dataclass(frozen=True)
class TopKResult:
    indices: list[int]
    values: list[float]
    local_comparisons: int
    merge_comparisons: int
    total_comparisons: int
    chunks: list[dict[str, object]]
    merge_rounds: list[dict[str, object]]

    def to_dict(self) -> dict[str, object]:
        return {
            "indices": self.indices,
            "values": self.values,
            "local_comparisons": self.local_comparisons,
            "merge_comparisons": self.merge_comparisons,
            "total_comparisons": self.total_comparisons,
            "chunks": self.chunks,
            "merge_rounds": self.merge_rounds,
        }


@dataclass(frozen=True)
class NucleusCandidate:
    token: int
    logit: float
    raw_probability: float
    probability: float
    cumulative: float

    def to_dict(self) -> dict[str, object]:
        return {
            "token": self.token,
            "logit": self.logit,
            "raw_probability": self.raw_probability,
            "probability": self.probability,
            "cumulative": self.cumulative,
        }


@dataclass(frozen=True)
class NucleusResult:
    candidates: list[NucleusCandidate]
    cutoff_rank: int
    candidate_probability_sum: float
    probability_sum_error: float
    max_logit: float
    sample_token: int
    uniform_draw: float

    @property
    def tokens(self) -> list[int]:
        return [candidate.token for candidate in self.candidates]

    @property
    def cumulative(self) -> list[float]:
        return [candidate.cumulative for candidate in self.candidates]

    @property
    def probabilities(self) -> list[float]:
        return [candidate.probability for candidate in self.candidates]

    def to_dict(self) -> dict[str, object]:
        return {
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "candidate_tokens": self.tokens,
            "cutoff_rank": self.cutoff_rank,
            "candidate_probability_sum": self.candidate_probability_sum,
            "probability_sum_error": self.probability_sum_error,
            "max_logit": self.max_logit,
            "sample_token": self.sample_token,
            "uniform_draw": self.uniform_draw,
        }


def _local_topk(
    values: Sequence[float],
    start: int,
    end: int,
    k: int,
) -> tuple[list[RankedToken], int]:
    heap = _WorstHeap()
    for index in range(start, end):
        item = RankedToken(float(values[index]), index)
        if len(heap.items) < k:
            heap.push(item)
        else:
            heap.comparisons += 1
            if is_better(item, heap.peek()):
                heap.replace_root(item)
    return heap.sorted_best_first(), heap.comparisons


def _merge_two(
    left: Sequence[RankedToken],
    right: Sequence[RankedToken],
    limit: int,
) -> tuple[list[RankedToken], int]:
    merged: list[RankedToken] = []
    left_pos = 0
    right_pos = 0
    comparisons = 0
    while len(merged) < limit and left_pos < len(left) and right_pos < len(right):
        comparisons += 1
        if is_better(left[left_pos], right[right_pos]):
            merged.append(left[left_pos])
            left_pos += 1
        else:
            merged.append(right[right_pos])
            right_pos += 1
    while len(merged) < limit and left_pos < len(left):
        merged.append(left[left_pos])
        left_pos += 1
    while len(merged) < limit and right_pos < len(right):
        merged.append(right[right_pos])
        right_pos += 1
    return merged, comparisons


def chunked_topk(
    values: Sequence[float],
    k: int,
    block_size: int,
) -> TopKResult:
    """Compute global TopK using local bounded heaps and pairwise merges."""

    if len(values) == 0:
        raise ValueError("logits must not be empty")
    if k <= 0 or k > len(values):
        raise ValueError("k must be in [1, vocab_size]")
    if block_size <= 0:
        raise ValueError("block_size must be positive")

    local_lists: list[list[RankedToken]] = []
    chunks: list[dict[str, object]] = []
    local_comparisons = 0
    for chunk_index, start in enumerate(range(0, len(values), block_size)):
        end = min(start + block_size, len(values))
        local, comparisons = _local_topk(values, start, end, k)
        local_lists.append(local)
        local_comparisons += comparisons
        chunks.append(
            {
                "chunk_index": chunk_index,
                "start": start,
                "end": end,
                "candidate_count": end - start,
                "local_k": len(local),
                "local_topk_indices": [item.index for item in local],
                "local_topk_values": [item.value for item in local],
                "comparisons": comparisons,
            }
        )

    current = local_lists
    merge_rounds: list[dict[str, object]] = []
    merge_comparisons = 0
    round_index = 1
    while len(current) > 1:
        next_round: list[list[RankedToken]] = []
        round_comparisons = 0
        merge_details: list[dict[str, object]] = []
        for position in range(0, len(current), 2):
            if position + 1 >= len(current):
                next_round.append(current[position])
                merge_details.append(
                    {
                        "pair_index": position // 2,
                        "kind": "carry",
                        "input_count": len(current[position]),
                        "output_count": len(current[position]),
                        "comparisons": 0,
                    }
                )
                continue
            merged, comparisons = _merge_two(
                current[position], current[position + 1], k
            )
            next_round.append(merged)
            round_comparisons += comparisons
            merge_details.append(
                {
                    "pair_index": position // 2,
                    "kind": "merge",
                    "left_input_count": len(current[position]),
                    "right_input_count": len(current[position + 1]),
                    "output_count": len(merged),
                    "comparisons": comparisons,
                }
            )
        merge_comparisons += round_comparisons
        merge_rounds.append(
            {
                "round": round_index,
                "input_count": len(current),
                "output_count": len(next_round),
                "comparisons": round_comparisons,
                "merges": merge_details,
            }
        )
        current = next_round
        round_index += 1

    global_topk = current[0][:k]
    return TopKResult(
        indices=[item.index for item in global_topk],
        values=[item.value for item in global_topk],
        local_comparisons=local_comparisons,
        merge_comparisons=merge_comparisons,
        total_comparisons=local_comparisons + merge_comparisons,
        chunks=chunks,
        merge_rounds=merge_rounds,
    )


def stable_softmax(values: Sequence[float]) -> tuple[np.ndarray, float]:
    """Numerically stable softmax after subtracting the global maximum logit."""

    array = np.asarray(values, dtype=np.float64)
    max_logit = float(array.max())
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        shifted = array - max_logit
        exponentials = np.exp(shifted)
    denominator = float(exponentials.sum())
    if not math.isfinite(denominator) or denominator <= 0.0:
        raise FloatingPointError("softmax denominator is not finite and positive")
    return exponentials / denominator, max_logit


def _iter_descending_tokens(
    values: Sequence[float],
    block_size: int,
) -> Iterable[RankedToken]:
    """Yield full-vocabulary descending order without a global full sort."""

    block_orders: list[list[RankedToken]] = []
    for start in range(0, len(values), block_size):
        end = min(start + block_size, len(values))
        block_values = np.asarray(values[start:end], dtype=np.float64)
        local_indices = np.arange(start, end, dtype=np.int64)
        order = np.lexsort((local_indices, -block_values))
        block_orders.append(
            [RankedToken(float(values[start + int(pos)]), start + int(pos)) for pos in order]
        )

    heap: list[tuple[float, int, int, int]] = []
    for block_index, ordered in enumerate(block_orders):
        if ordered:
            first = ordered[0]
            heapq.heappush(heap, (-first.value, first.index, block_index, 0))
    while heap:
        _, _, block_index, position = heapq.heappop(heap)
        item = block_orders[block_index][position]
        yield item
        next_position = position + 1
        if next_position < len(block_orders[block_index]):
            next_item = block_orders[block_index][next_position]
            heapq.heappush(
                heap,
                (-next_item.value, next_item.index, block_index, next_position),
            )


def nucleus_sample(
    values: Sequence[float],
    p: float,
    seed: int,
    step_id: int,
    block_size: int,
) -> NucleusResult:
    """Apply stable softmax and deterministic nucleus truncation/sampling."""

    probabilities, max_logit = stable_softmax(values)
    selected: list[tuple[int, float, float]] = []
    cumulative = 0.0
    cutoff_rank = -1
    for rank, item in enumerate(_iter_descending_tokens(values, block_size)):
        probability = float(probabilities[item.index])
        selected.append((item.index, item.value, probability))
        cumulative += probability
        if cumulative >= p:
            cutoff_rank = rank
            break
    if cutoff_rank < 0:
        cutoff_rank = len(selected) - 1

    selected_sum = math.fsum(item[2] for item in selected)
    if not math.isfinite(selected_sum) or selected_sum <= 0.0:
        raise FloatingPointError("selected nucleus probability mass is invalid")

    candidates: list[NucleusCandidate] = []
    normalized_cumulative = 0.0
    for token, logit, raw_probability in selected:
        normalized = raw_probability / selected_sum
        normalized_cumulative += normalized
        candidates.append(
            NucleusCandidate(
                token=token,
                logit=logit,
                raw_probability=raw_probability,
                probability=normalized,
                cumulative=normalized_cumulative,
            )
        )

    candidate_sum = math.fsum(candidate.probability for candidate in candidates)
    uniform = uniform_for_step(seed, step_id)
    sample_index = sample_index_from_cumulative(
        [candidate.cumulative for candidate in candidates], uniform
    )
    return NucleusResult(
        candidates=candidates,
        cutoff_rank=cutoff_rank,
        candidate_probability_sum=candidate_sum,
        probability_sum_error=abs(candidate_sum - 1.0),
        max_logit=max_logit,
        sample_token=candidates[sample_index].token,
        uniform_draw=uniform,
    )
