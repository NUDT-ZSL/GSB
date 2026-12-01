"""最大权 Hamilton 路径求解与确定性同权裁决。"""

from __future__ import annotations

from .config import CONNECTIVE_PRIORITY, EXACT_LIMIT
from .graph import GraphResult
from .models import Edge, Sentence

MISSING_ITEM_RANK = 10**9


def _edge_tie_key(
    edge: Edge | None,
    target: Sentence,
    connective_rank: dict[tuple[str, str], int],
) -> tuple[int, int, int, str]:
    connective_priority = (
        connective_rank.get((edge.source, edge.target), CONNECTIVE_PRIORITY["other"])
        if edge is not None
        else CONNECTIVE_PRIORITY["other"]
    )
    item_rank = target.item_no if target.item_no is not None else MISSING_ITEM_RANK
    sentence_rank = _sentence_seq(target.sent_id)
    return connective_priority, item_rank, sentence_rank, target.sent_id


def _sentence_seq(sent_id: str) -> int:
    digits = "".join(char for char in sent_id if char.isdigit())
    return int(digits) if digits else MISSING_ITEM_RANK


def _connective_rank(graph: GraphResult) -> dict[tuple[str, str], int]:
    rank: dict[tuple[str, str], int] = {}
    clue_index = {clue.clue_id: clue for clue in graph.clues}
    for edge in graph.edges:
        priorities = [
            CONNECTIVE_PRIORITY[
                clue_index[clue_id].detail.get(
                    "connective_type", "other"
                )
            ]
            for clue_id in edge.clue_ids
            if clue_index[clue_id].clue_type == "connective"
        ]
        if priorities:
            rank[(edge.source, edge.target)] = min(priorities)
    return rank


def solve(graph: GraphResult) -> dict:
    """返回重排结果字典：序列、总权重、求解方式、差异位置。"""

    sentences = graph.sentences
    n = len(sentences)
    if n == 1:
        only = sentences[0].sent_id
        return _package(graph, [only], 0.0, "exact", [])
    if n > EXACT_LIMIT:
        order, total = _greedy(graph)
        method = "greedy_fallback"
    else:
        order, total = _held_karp(graph)
        method = "exact_held_karp"
    diff = _diff_against_original(sentences, order)
    return _package(graph, order, total, method, diff)


def _held_karp(graph: GraphResult) -> tuple[list[str], float]:
    sentences = graph.sentences
    ids = [sentence.sent_id for sentence in sentences]
    index = {sent_id: idx for idx, sent_id in enumerate(ids)}
    n = len(ids)
    edge_lookup = graph.edge_map
    sentence_lookup = {sentence.sent_id: sentence for sentence in sentences}
    connective_rank = _connective_rank(graph)

    # state[(mask, last)] = (weight, tie_tuple, parent_mask, parent_last)
    state: dict[tuple[int, int], tuple[float, tuple, int, int]] = {}
    for idx, sent_id in enumerate(ids):
        state[(1 << idx, idx)] = (0.0, (), 0, -1)

    for mask in range(1, 1 << n):
        for last in range(n):
            current = state.get((mask, last))
            if current is None:
                continue
            current_weight, current_tuple, _, _ = current
            for nxt in range(n):
                if mask & (1 << nxt):
                    continue
                edge = edge_lookup.get((ids[last], ids[nxt]))
                gain = edge.weight if edge is not None else 0.0
                new_weight = round(current_weight + gain, 6)
                edge_key = _edge_tie_key(
                    edge, sentence_lookup[ids[nxt]], connective_rank
                )
                new_tuple = current_tuple + (edge_key,)
                new_mask = mask | (1 << nxt)
                key = (new_mask, nxt)
                incumbent = state.get(key)
                if incumbent is None or _prefer(new_weight, new_tuple, incumbent):
                    state[key] = (new_weight, new_tuple, mask, last)

    full_mask = (1 << n) - 1
    best_last = None
    best_record = None
    for last in range(n):
        record = state[(full_mask, last)]
        if best_record is None or _prefer(record[0], record[1], best_record):
            best_record = record
            best_last = last

    order_indices: list[int] = []
    mask, last = full_mask, best_last
    while last != -1:
        order_indices.append(last)
        _, _, parent_mask, parent_last = state[(mask, last)]
        mask, last = parent_mask, parent_last
    order_indices.reverse()
    order = [ids[idx] for idx in order_indices]
    return order, best_record[0]


def _prefer(weight: float, tie_tuple: tuple, incumbent: tuple) -> bool:
    if weight > incumbent[0] + 1e-9:
        return True
    if weight < incumbent[0] - 1e-9:
        return False
    return tie_tuple < incumbent[1]


def _greedy(graph: GraphResult) -> tuple[list[str], float]:
    sentences = graph.sentences
    sentence_lookup = {sentence.sent_id: sentence for sentence in sentences}
    connective_rank = _connective_rank(graph)
    incoming = {edge.target for edge in graph.edges}
    starts = sorted(
        (sentence for sentence in sentences if sentence.sent_id not in incoming),
        key=lambda sentence: (
            sentence.item_no if sentence.item_no is not None else MISSING_ITEM_RANK,
            sentence.sent_id,
        ),
    )
    pool = list(starts) + [
        sentence
        for sentence in sentences
        if sentence.sent_id in incoming
    ]
    ordered_ids: list[str] = []
    used: set[str] = set()
    total = 0.0
    for candidate in pool:
        if candidate.sent_id in used:
            continue
        current = candidate
        while current is not None and current.sent_id not in used:
            ordered_ids.append(current.sent_id)
            used.add(current.sent_id)
            outgoing = [
                edge
                for edge in graph.edges
                if edge.source == current.sent_id
                and edge.target not in used
            ]
            if not outgoing:
                current = None
                break
            best_edge = max(
                outgoing,
                key=lambda edge: (
                    edge.weight,
                    -connective_rank.get(
                        (edge.source, edge.target),
                        CONNECTIVE_PRIORITY["other"],
                    ),
                ),
            )
            total += best_edge.weight
            current = sentence_lookup[best_edge.target]
    return ordered_ids, round(total, 6)


def _diff_against_original(
    sentences: list[Sentence], order: list[str]
) -> list[dict]:
    original_order = [
        sentence.sent_id
        for sentence in sorted(sentences, key=lambda item: item.original_index)
    ]
    new_position = {sent_id: idx for idx, sent_id in enumerate(order)}
    changes = []
    for original_position, sent_id in enumerate(original_order):
        if new_position[sent_id] != original_position:
            changes.append(
                {
                    "sent_id": sent_id,
                    "original_position": original_position,
                    "new_position": new_position[sent_id],
                }
            )
    return changes


def _package(
    graph: GraphResult,
    order: list[str],
    total: float,
    method: str,
    diff: list[dict],
) -> dict:
    return {
        "order": order,
        "total_weight": round(total, 6),
        "method": method,
        "moved_positions": diff,
        "move_count": len(diff),
    }
