"""歧义与冲突检测，输出人工复核清单，未解决冲突只降级不裁定。"""

from __future__ import annotations

from .config import AMBIGUITY_RATIO
from .graph import GraphResult
from .models import ReviewItem


def build_review_list(graph: GraphResult, order: list[str]) -> list[ReviewItem]:
    reviews: list[ReviewItem] = []
    reviews.extend(_detect_ambiguity(graph, direction="predecessor"))
    reviews.extend(_detect_ambiguity(graph, direction="successor"))
    reviews.extend(_detect_anchor_conflicts(graph))
    reviews = _dedupe(reviews)
    order_rank = {sent_id: idx for idx, sent_id in enumerate(order)}
    reviews.sort(key=lambda item: (order_rank.get(item.sent_id, 10**9), item.kind))
    return reviews


def _detect_ambiguity(
    graph: GraphResult, direction: str
) -> list[ReviewItem]:
    items: list[ReviewItem] = []
    grouped: dict[str, list] = {}
    for edge in graph.edges:
        key = edge.target if direction == "predecessor" else edge.source
        grouped.setdefault(key, []).append(edge)
    for sent_id, edges in grouped.items():
        ranked = sorted(edges, key=lambda edge: edge.weight, reverse=True)
        if len(ranked) < 2:
            continue
        strongest = ranked[0].weight
        nearest = ranked[1].weight
        threshold = strongest * AMBIGUITY_RATIO
        if strongest <= 0 or strongest - nearest > threshold:
            continue
        candidate_ids = [
            edge.source if direction == "predecessor" else edge.target
            for edge in ranked
        ]
        items.append(
            ReviewItem(
                sent_id=sent_id,
                kind="ambiguity",
                severity="soft",
                candidates=candidate_ids,
                reason=(
                    f"候选{('前驱' if direction == 'predecessor' else '后继')}边权重 "
                    f"{strongest} 与 {nearest} 差距不超过 {AMBIGUITY_RATIO:.0%} 阈值"
                ),
                suggested_action=(
                    "人工核对候选次序"
                    + ("，确认回指先行语归属" if direction == "predecessor" else "")
                ),
                downgraded=True,
            )
        )
    return items


def _detect_anchor_conflicts(graph: GraphResult) -> list[ReviewItem]:
    items: list[ReviewItem] = []
    owners: dict[str, list[str]] = {}
    for sentence in graph.sentences:
        for anchor in sentence.anchors:
            if anchor.resolved_sentence:
                owners.setdefault(anchor.resolved_sentence, []).append(
                    f"{sentence.sent_id}:{anchor.anchor_id}"
                )
            else:
                items.append(
                    ReviewItem(
                        sent_id=sentence.sent_id,
                        kind="anchor_conflict",
                        severity="hard",
                        candidates=[],
                        reason=(
                            f"锚点 {anchor.anchor_id}（{anchor.surface}）"
                            "在候选窗口内无明显先行语"
                        ),
                        suggested_action="人工补全先行语或修正引用缩写，期间保持降级标记",
                        downgraded=True,
                    )
                )
    for antecedent, dependents in owners.items():
        if len(dependents) >= 2:
            primary = dependents[0].split(":", 1)[0]
            items.append(
                ReviewItem(
                    sent_id=primary,
                    kind="anchor_monopoly",
                    severity="hard",
                    candidates=dependents,
                    reason=(
                        f"先行语 {antecedent} 被 {len(dependents)} 个引用锚点独占式指向："
                        + "、".join(dependents)
                    ),
                    suggested_action="核对各锚点是否应指向不同先行语，冲突句暂不强行裁定",
                    downgraded=True,
                )
            )
    return items


def _dedupe(items: list[ReviewItem]) -> list[ReviewItem]:
    seen: set[tuple[str, str, tuple[str, ...]]] = set()
    unique: list[ReviewItem] = []
    for item in items:
        key = (item.sent_id, item.kind, tuple(item.candidates))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique
