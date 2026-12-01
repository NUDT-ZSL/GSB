"""逐句可信度与整体篇章连贯得分（解析式、可复算）。"""

from __future__ import annotations

from .config import (
    WEIGHT_ANAPHORA,
    WEIGHT_CONNECTIVE,
    WEIGHT_SHARED_TERM,
)
from .graph import GraphResult
from .models import Edge

# 归一化基准：一条边最多可积累的线索权重
MAX_EDGE_WEIGHT = WEIGHT_ANAPHORA + WEIGHT_CONNECTIVE + WEIGHT_SHARED_TERM


def selected_edges(
    order: list[str], edge_map: dict[tuple[str, str], Edge]
) -> list[Edge | None]:
    """取重排序列上实际选中的衔接边（首句前驱为 None）。"""

    edges: list[Edge | None] = []
    previous = None
    for sent_id in order:
        edges.append(edge_map.get((previous, sent_id)) if previous else None)
        previous = sent_id
    return edges


def edge_contribution(edge: Edge | None) -> float:
    if edge is None:
        return 0.0
    penalty = 0.5 if edge.weak else 1.0
    return edge.weight * penalty


def confidence_report(
    graph: GraphResult, order: list[str]
) -> tuple[list[dict], dict]:
    """逐句可信度与整体连贯得分，所有数值均由选中边解析式聚合。"""

    edge_map = graph.edge_map
    clue_index = {clue.clue_id: clue for clue in graph.clues}
    sentence_index = {sentence.sent_id: sentence for sentence in graph.sentences}
    edges = selected_edges(order, edge_map)

    per_sentence: list[dict] = []
    raw_total = 0.0
    supported_count = 0
    for sent_id, incoming in zip(order, edges):
        contribution = edge_contribution(incoming)
        raw_total += contribution
        if incoming is not None:
            supported_count += 1
        supporting = []
        if incoming is not None:
            for clue_id in incoming.clue_ids:
                clue = clue_index[clue_id]
                supporting.append(
                    {
                        "clue_id": clue_id,
                        "clue_type": clue.clue_type,
                        "evidence": clue.evidence,
                        "weight": clue.weight,
                    }
                )
        unresolved = [
            anchor.anchor_id
            for anchor in sentence_index[sent_id].anchors
            if anchor.resolved_sentence is None
        ]
        normalized = contribution / MAX_EDGE_WEIGHT
        if unresolved:
            normalized *= 0.6
        confidence = round(min(1.0, normalized), 6)
        per_sentence.append(
            {
                "sent_id": sent_id,
                "position": len(per_sentence),
                "incoming_edge": (
                    {
                        "from": incoming.source,
                        "weight": incoming.weight,
                        "weak": incoming.weak,
                        "cross_item": incoming.cross_item,
                    }
                    if incoming is not None
                    else None
                ),
                "confidence": confidence,
                "supporting_clues": supporting,
                "unresolved_anchors": unresolved,
                "downgraded": bool(unresolved)
                or bool(incoming and incoming.weak),
            }
        )

    gaps = len(order) - 1
    coverage = supported_count / gaps if gaps else 1.0
    mean_strength = (raw_total / gaps / MAX_EDGE_WEIGHT) if gaps else 1.0
    coherence_score = round(100.0 * 0.6 * coverage + 40.0 * mean_strength, 4)
    summary = {
        "coherence_score": coherence_score,
        "raw_selected_weight": round(raw_total, 6),
        "coverage": round(coverage, 6),
        "mean_edge_strength": round(mean_strength, 6),
        "formula": (
            "coherence=100*(0.6*选中边数/(n-1)+0.4*选中边折扣权重和/"
            "((n-1)*%.1f))" % MAX_EDGE_WEIGHT
        ),
    }
    return per_sentence, summary


def baseline_report(graph: GraphResult) -> tuple[list[dict], dict]:
    """原始输入顺序下的对照得分。"""

    original_order = [
        sentence.sent_id
        for sentence in sorted(graph.sentences, key=lambda item: item.original_index)
    ]
    return confidence_report(graph, original_order)
