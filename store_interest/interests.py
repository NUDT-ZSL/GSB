"""会话兴趣计算（业务要求 2）。

权重口径（验收独立核算也按此口径）：
    dwell_norm_i = dwell_i / max_j dwell_j            （会话内最大停留归一）
    weight_i     = dwell_norm_i * click_multiplier    （click 事件额外加权）
商品兴趣 = 引用该商品的事件权重之和；
主题兴趣 = 事件对应商品主主题标签的权重之和；
主导主题@k = 前 k 个事件的前缀主题累计得分 argmax（平局取主题标识字典序）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import SolverConfig
from .models import Product, SessionEvent


@dataclass
class EventWeight:
    seq: int
    event_id: str
    product_id: str
    event_type: str
    dwell_seconds: float
    dwell_norm: float
    click_multiplier_used: float
    weight: float
    topic_id: str


@dataclass
class DominantPoint:
    seq: int
    event_id: str
    event_topic: str
    dominant_topic: str
    prev_dominant_topic: str | None
    switched: bool


@dataclass
class SessionInterest:
    session_id: str
    events: list[SessionEvent]
    weight_rows: list[EventWeight]
    dwell_max: float
    product_scores: dict[str, float]
    topic_scores: dict[str, float]
    topic_shares: dict[str, float]
    dominant_sequence: list[DominantPoint]
    switch_seqs: list[int]
    ranked_topics: list[str]
    ranked_products: list[tuple[str, float]]

    def topic_score(self, topic_id: str) -> float:
        return self.topic_scores.get(topic_id, 0.0)

    def top_topics(self, k: int) -> list[str]:
        return self.ranked_topics[:k]

    def to_summary(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "event_count": len(self.events),
            "dwell_max_seconds": self.dwell_max,
            "topic_distribution": [
                {"topic_id": t, "score": self.topic_scores[t], "share": self.topic_shares[t]}
                for t in self.ranked_topics
            ],
            "switch_seqs": self.switch_seqs,
            "dominant_sequence": [
                {
                    "seq": p.seq,
                    "dominant_topic": p.dominant_topic,
                    "prev_dominant_topic": p.prev_dominant_topic,
                    "switched": p.switched,
                }
                for p in self.dominant_sequence
            ],
        }


def sorted_events(events: list[SessionEvent]) -> list[SessionEvent]:
    return sorted(events, key=lambda e: (e.seq, e.timestamp, e.event_id))


def compute_event_weights(
    events: list[SessionEvent],
    products: dict[str, Product],
    click_multiplier: float,
) -> list[EventWeight]:
    ordered = sorted_events(events)
    dwells = np.asarray([max(float(e.dwell_seconds), 0.0) for e in ordered], dtype=float)
    dwell_max = float(dwells.max()) if dwells.size else 0.0
    if dwell_max <= 0.0:
        # 所有停留为 0 的退化情况：退化为等权，保证流程可复算
        dwell_norm = np.ones_like(dwells)
        dwell_max = 1.0
    else:
        dwell_norm = dwells / dwell_max

    rows: list[EventWeight] = []
    for idx, event in enumerate(ordered):
        multiplier = click_multiplier if event.event_type == "click" else 1.0
        product = products.get(event.product_id)
        topic_id = product.primary_topic if product is not None else "T_UNKNOWN"
        rows.append(
            EventWeight(
                seq=event.seq,
                event_id=event.event_id,
                product_id=event.product_id,
                event_type=event.event_type,
                dwell_seconds=float(event.dwell_seconds),
                dwell_norm=float(dwell_norm[idx]),
                click_multiplier_used=multiplier,
                weight=float(dwell_norm[idx] * multiplier),
                topic_id=topic_id,
            )
        )
    return rows


def compute_session_interest(
    events: list[SessionEvent],
    products: dict[str, Product],
    solver: SolverConfig,
) -> SessionInterest:
    ordered = sorted_events(events)
    weight_rows = compute_event_weights(ordered, products, solver.click_multiplier)
    dwell_max = max((r.dwell_seconds for r in weight_rows), default=0.0)
    if dwell_max <= 0:
        dwell_max = 1.0

    product_scores: dict[str, float] = {}
    topic_scores: dict[str, float] = {}
    for row in weight_rows:
        product_scores[row.product_id] = product_scores.get(row.product_id, 0.0) + row.weight
        topic_scores[row.topic_id] = topic_scores.get(row.topic_id, 0.0) + row.weight

    total_topic = sum(topic_scores.values())
    topic_shares = {
        t: (score / total_topic if total_topic > 0 else 0.0) for t, score in topic_scores.items()
    }
    ranked_topics = sorted(topic_scores, key=lambda t: (-topic_scores[t], t))
    ranked_products = sorted(product_scores.items(), key=lambda kv: (-kv[1], kv[0]))

    # 前缀主导主题转移序列
    prefix_acc: dict[str, float] = {}
    dominant_sequence: list[DominantPoint] = []
    switch_seqs: list[int] = []
    previous_dominant: str | None = None
    for row in weight_rows:
        prefix_acc[row.topic_id] = prefix_acc.get(row.topic_id, 0.0) + row.weight
        dominant = min(sorted(prefix_acc), key=lambda t: (-prefix_acc[t], t))
        switched = previous_dominant is not None and dominant != previous_dominant
        point = DominantPoint(
            seq=row.seq,
            event_id=row.event_id,
            event_topic=row.topic_id,
            dominant_topic=dominant,
            prev_dominant_topic=previous_dominant,
            switched=switched,
        )
        dominant_sequence.append(point)
        if switched:
            switch_seqs.append(row.seq)
        previous_dominant = dominant

    return SessionInterest(
        session_id=ordered[0].session_id if ordered else "",
        events=ordered,
        weight_rows=weight_rows,
        dwell_max=dwell_max,
        product_scores=product_scores,
        topic_scores=topic_scores,
        topic_shares=topic_shares,
        dominant_sequence=dominant_sequence,
        switch_seqs=switch_seqs,
        ranked_topics=ranked_topics,
        ranked_products=ranked_products,
    )


def transition_run_map(interest: SessionInterest) -> dict[int, str]:
    """每个事件序号对应的“流内主题段”主题（事件商品主主题）。"""
    return {row.seq: row.topic_id for row in interest.weight_rows}
