"""相邻事件图像余弦召回、多主题合并与序列证据分解（业务要求 3、5）。

召回打分（每条边都可回溯到一对相邻事件；余弦先单调映射到 [0,1] 强度）：
    cos(x,y) 为 L2 归一向量的点积，取值 [-1,1]
    sim01(x)  = clip((x + 1) / 2, 0, 1)
    edge_cos_i = cos(f_{p_i}, f_{p_{i+1}})          （原始值写入来源/证据留痕）
    s_i        = sim01(edge_cos_i)                  （相邻事件余弦召回强度）
    g(c, e_i)  = (cos(f_c, f_{p_i}) + cos(f_c, f_{p_{i+1}})) / 2
    a(c, e_i)  = sim01(g(c, e_i))
    term(c, τ, e_i) = s_i * sqrt(w_i * w_{i+1}) * a(c, e_i) * share(τ)
    score(c, τ) = Σ_{e_i 至少一端事件主题为 τ} term(c, τ, e_i)
    recall_score(c) = Σ_{τ ∈ tags(c) ∩ topTopics} score(c, τ)

跨主题转移边的原始余弦通常较低（合成特征中约 -0.3~+0.2），映射后仍有
小而正的强度，因此切换事件能保留非零“主题转移贡献”。
同一商品带多个主题标签时，跨主题的重复命中在此合并，贡献主题全部保留。

证据分解：每条边的 term 按两端事件权重比例拆分到事件，
聚合得到每个事件对该推荐项的贡献，所有事件贡献之和恒等于 recall_score。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import SolverConfig
from .models import Dataset, Product
from .interests import SessionInterest


def sim01(value: float) -> float:
    """余弦相似度 [-1,1] 到非负强度 [0,1] 的单调映射。"""
    return max(0.0, min(1.0, 0.5 * (float(value) + 1.0)))


@dataclass
class EdgeInfo:
    edge_index: int
    seq_a: int
    seq_b: int
    event_id_a: str
    event_id_b: str
    topic_a: str
    topic_b: str
    cosine: float
    is_topic_boundary: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_index": self.edge_index,
            "event_seq_pair": [self.seq_a, self.seq_b],
            "event_id_pair": [self.event_id_a, self.event_id_b],
            "topic_pair": [self.topic_a, self.topic_b],
            "edge_cos": round(self.cosine, 6),
            "is_topic_boundary": self.is_topic_boundary,
        }


@dataclass
class RecallSource:
    topic_scope: str
    edge_index: int
    event_seq_pair: list[int]
    edge_cos: float
    endpoint_topics: list[str]
    is_topic_boundary: bool
    candidate_edge_affinity: float
    contribution: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic_scope": self.topic_scope,
            "edge_index": self.edge_index,
            "event_seq_pair": self.event_seq_pair,
            "edge_cos": round(self.edge_cos, 6),
            "endpoint_topics": self.endpoint_topics,
            "is_topic_boundary": self.is_topic_boundary,
            "candidate_edge_affinity": round(self.candidate_edge_affinity, 6),
            "contribution": round(self.contribution, 9),
        }


@dataclass
class EvidenceRow:
    event_seq: int
    event_id: str
    event_type: str
    dwell_seconds: float
    dwell_weight: float
    click_multiplier: float
    topic_id: str
    similarity: float
    incident_edge_cos: float
    is_stream_boundary: bool
    is_transition_entry: bool
    is_dominant_switch: bool
    transition_contribution: float
    contribution: float
    topic_scopes: list[str]
    evidence_rank: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_rank": self.evidence_rank,
            "event_seq": self.event_seq,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "dwell_seconds": self.dwell_seconds,
            "dwell_weight": round(self.dwell_weight, 6),
            "click_multiplier": self.click_multiplier,
            "topic_id": self.topic_id,
            "similarity": round(self.similarity, 6),
            "incident_edge_cos": round(self.incident_edge_cos, 6),
            "is_stream_boundary": self.is_stream_boundary,
            "is_transition_entry": self.is_transition_entry,
            "is_dominant_switch": self.is_dominant_switch,
            "transition_contribution": round(self.transition_contribution, 9),
            "contribution": round(self.contribution, 9),
            "topic_scopes": self.topic_scopes,
        }


@dataclass
class CandidateRecall:
    product: Product
    rec_rank: int
    recall_score: float
    topic_scores: dict[str, float]
    contributing_topics: list[str]
    sources: list[RecallSource] = field(default_factory=list)
    evidence: list[EvidenceRow] = field(default_factory=list)

    def to_record(self) -> dict[str, Any]:
        return {
            "rec_rank": self.rec_rank,
            "product_id": self.product.product_id,
            "product_name": self.product.name,
            "category": self.product.category,
            "primary_topic": self.product.primary_topic,
            "topic_tags": self.product.topic_tags,
            "recall_score": self.recall_score,
            "topic_scores": {k: v for k, v in self.topic_scores.items()},
            "contributing_topics": self.contributing_topics,
            "sources": [s.to_dict() for s in self.sources],
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass
class RecallResult:
    session_id: str
    top_topics: list[str]
    edges: list[EdgeInfo]
    candidates: list[CandidateRecall]  # 已按 recall_score 降序、product_id 字典序

    def ranked(self, top_n: int) -> list[CandidateRecall]:
        return self.candidates[:top_n]

    def by_product(self, product_id: str) -> CandidateRecall | None:
        for cand in self.candidates:
            if cand.product.product_id == product_id:
                return cand
        return None


def build_edges(interest: SessionInterest, products: dict[str, Product]) -> list[EdgeInfo]:
    rows = interest.weight_rows
    edges: list[EdgeInfo] = []
    for idx in range(len(rows) - 1):
        row_a, row_b = rows[idx], rows[idx + 1]
        prod_a = products[row_a.product_id]
        prod_b = products[row_b.product_id]
        cosine = float(np.dot(prod_a.feature, prod_b.feature))
        edges.append(
            EdgeInfo(
                edge_index=idx,
                seq_a=row_a.seq,
                seq_b=row_b.seq,
                event_id_a=row_a.event_id,
                event_id_b=row_b.event_id,
                topic_a=row_a.topic_id,
                topic_b=row_b.topic_id,
                cosine=cosine,
                is_topic_boundary=row_a.topic_id != row_b.topic_id,
            )
        )
    return edges


def recall_session(
    interest: SessionInterest,
    dataset: Dataset,
    solver: SolverConfig,
) -> RecallResult:
    session_id = interest.session_id
    top_topics = interest.top_topics(solver.top_topics_k)
    top_set = set(top_topics)
    edges = build_edges(interest, dataset.products)
    weight_by_seq = {row.seq: row for row in interest.weight_rows}

    # 流内主题切换“新主题进入事件”序号集合（边界边的右端点）
    transition_entry_seqs = {
        e.seq_b for e in edges if e.is_topic_boundary
    }
    boundary_endpoint_seqs = set()
    for e in edges:
        if e.is_topic_boundary:
            boundary_endpoint_seqs.add(e.seq_a)
            boundary_endpoint_seqs.add(e.seq_b)
    dominant_switch_seqs = set(interest.switch_seqs)

    candidate_products = sorted(
        (p for p in dataset.products.values() if set(p.topic_tags) & top_set),
        key=lambda p: p.product_id,
    )

    candidates: list[CandidateRecall] = []
    for product in candidate_products:
        topic_scores: dict[str, float] = {}
        sources: list[RecallSource] = []
        # 事件级证据聚合器
        agg: dict[int, dict[str, Any]] = {}

        def bucket(seq: int) -> dict[str, Any]:
            if seq not in agg:
                row = weight_by_seq[seq]
                agg[seq] = {
                    "contribution": 0.0,
                    "transition": 0.0,
                    "edge_cos_num": 0.0,
                    "edge_cos_den": 0.0,
                    "scopes": set(),
                    "similarity": float(np.dot(product.feature, dataset.products[row.product_id].feature)),
                }
            return agg[seq]

        for tau in product.topic_tags:
            if tau not in top_set:
                continue
            share_tau = max(interest.topic_shares.get(tau, 0.0), solver.score_eps)
            score_tau = 0.0
            for edge in edges:
                if tau not in (edge.topic_a, edge.topic_b):
                    continue
                prod_a = dataset.products[weight_by_seq[edge.seq_a].product_id]
                prod_b = dataset.products[weight_by_seq[edge.seq_b].product_id]
                sim_a = float(np.dot(product.feature, prod_a.feature))
                sim_b = float(np.dot(product.feature, prod_b.feature))
                affinity = 0.5 * (sim_a + sim_b)
                edge_strength = sim01(edge.cosine)
                affinity_strength = sim01(affinity)
                w_a = weight_by_seq[edge.seq_a].weight
                w_b = weight_by_seq[edge.seq_b].weight
                pair_weight = float(np.sqrt(max(w_a, 0.0) * max(w_b, 0.0)))
                term = edge_strength * pair_weight * affinity_strength * share_tau
                if term <= solver.score_eps:
                    continue
                score_tau += term
                sources.append(
                    RecallSource(
                        topic_scope=tau,
                        edge_index=edge.edge_index,
                        event_seq_pair=[edge.seq_a, edge.seq_b],
                        edge_cos=edge.cosine,
                        endpoint_topics=[edge.topic_a, edge.topic_b],
                        is_topic_boundary=edge.is_topic_boundary,
                        candidate_edge_affinity=affinity,
                        contribution=term,
                    )
                )
                # 按两端事件权重比例拆分贡献
                total_w = w_a + w_b
                share_a = term * (w_a / total_w) if total_w > 0 else term / 2
                share_b = term - share_a
                ba = bucket(edge.seq_a)
                bb = bucket(edge.seq_b)
                ba["contribution"] += share_a
                bb["contribution"] += share_b
                ba["scopes"].add(tau)
                bb["scopes"].add(tau)
                ba["edge_cos_num"] += share_a * edge.cosine
                ba["edge_cos_den"] += share_a
                bb["edge_cos_num"] += share_b * edge.cosine
                bb["edge_cos_den"] += share_b
                if edge.is_topic_boundary:
                    ba["transition"] += share_a
                    bb["transition"] += share_b
            topic_scores[tau] = score_tau

        recall_score = sum(topic_scores.values())
        contributing_topics = [t for t, s in topic_scores.items() if s > solver.score_eps]

        evidence: list[EvidenceRow] = []
        for seq, data in agg.items():
            row = weight_by_seq[seq]
            denom = data["edge_cos_den"]
            incident_cos = data["edge_cos_num"] / denom if denom > 0 else 0.0
            evidence.append(
                EvidenceRow(
                    event_seq=seq,
                    event_id=row.event_id,
                    event_type=row.event_type,
                    dwell_seconds=row.dwell_seconds,
                    dwell_weight=row.dwell_norm,
                    click_multiplier=row.click_multiplier_used,
                    topic_id=row.topic_id,
                    similarity=data["similarity"],
                    incident_edge_cos=incident_cos,
                    is_stream_boundary=seq in boundary_endpoint_seqs,
                    is_transition_entry=seq in transition_entry_seqs,
                    is_dominant_switch=seq in dominant_switch_seqs,
                    transition_contribution=data["transition"],
                    contribution=data["contribution"],
                    topic_scopes=sorted(data["scopes"]),
                )
            )
        evidence.sort(key=lambda e: (-e.contribution, e.event_seq))
        for rank, ev in enumerate(evidence, start=1):
            ev.evidence_rank = rank

        candidates.append(
            CandidateRecall(
                product=product,
                rec_rank=0,
                recall_score=recall_score,
                topic_scores=topic_scores,
                contributing_topics=contributing_topics,
                sources=sources,
                evidence=evidence,
            )
        )

    candidates.sort(key=lambda c: (-c.recall_score, c.product.product_id))
    for rank, cand in enumerate(candidates, start=1):
        cand.rec_rank = rank

    return RecallResult(
        session_id=session_id,
        top_topics=top_topics,
        edges=edges,
        candidates=candidates,
    )
