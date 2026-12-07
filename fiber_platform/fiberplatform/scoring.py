"""初检分计算：人工构造跨模态相似度向量 + 牌号家族平滑先验。

数学定义（固定常量，验收脚本按同一规格独立复算）
------------------------------------------------
维度空间 D=6，每个维度取值归一化到 [0,1]：

1. 相似度（加权统计距离）
   ``delta_d = m_d - q_d``（材料构造向量 vs 查询意图目标向量）
   ``D_w = sqrt( sum_d w_d * delta_d^2 )``   # 固定权重的加权欧氏统计距离
   权重和为 1 且坐标在 [0,1]，故 ``D_w ∈ [0,1]``。
   ``similarity = clip(1 - D_w, 0, 1)``。
   逐维度输出 ``w_d * delta_d^2`` 距离分项，便于审计。

2. 牌号家族先验（同家族历史材料的层级分布 + 拉普拉斯平滑）
   ``prior(f, node) = (count_f(node) + alpha) / (N_f + alpha * L)``
   其中 L 为标签树细类节点数，alpha=1。输出先验所依据的家族样本数 N_f。

3. 初检分
   ``initial_score = W_SIM * similarity + W_PRIOR * prior``
   两个分项贡献分别为 ``W_SIM*similarity`` 与 ``W_PRIOR*prior``，求和即总分。
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

import numpy as np

from .taxonomy import LEAF_NODES

# 固定跨模态维度顺序（生成器向量、查询向量、报告均按此顺序）
DIMENSIONS: tuple[str, ...] = (
    "tensile_strength",
    "modulus",
    "lightweight",
    "heat_resistance",
    "toughness",
    "cost_access",
)

DIM_LABELS_ZH: Dict[str, str] = {
    "tensile_strength": "拉伸强度",
    "modulus": "模量",
    "lightweight": "轻量化/密度",
    "heat_resistance": "耐温",
    "toughness": "韧性/抗冲击",
    "cost_access": "成本/可得性",
}

# 各维度固定权重（和为 1）：强度与模量主导选材，其余维度均衡约束
DIM_WEIGHTS: np.ndarray = np.array(
    [0.25, 0.20, 0.15, 0.15, 0.15, 0.10], dtype=float
)

SIM_WEIGHT = 0.70       # 相似度在初检分中的权重
PRIOR_WEIGHT = 0.30     # 牌号家族先验在初检分中的权重
PRIOR_ALPHA = 1.0       # 拉普拉斯平滑系数
SCORE_ENTRY_GATE = 0.60  # 层级进入门槛：层级最高初检分低于此值判为分数整体偏低

# 选择器常量（selection.py 使用，集中声明便于验收核对）
UCB_C = 0.20                 # UCB 探索奖金系数（零曝光材料奖金上限 = UCB_C）
GAP_LAMBDA = 0.80            # 层级覆盖缺口加权系数
SATURATION_PULLS = 3        # 充分曝光阈值：累计曝光 >= 3 不再消耗探索预算
MIN_UNCOVERED_STREAK = 2     # 连续未覆盖多少个已接受批次后出归因


def weighted_distance(material_vector: Sequence[float],
                      query_vector: Sequence[float]) -> tuple[float, np.ndarray, np.ndarray]:
    """返回 (加权欧氏距离, 逐维权重平方项, 逐维差值)。"""
    vec_m = np.asarray(material_vector, dtype=float)
    vec_q = np.asarray(query_vector, dtype=float)
    if vec_m.shape != DIM_WEIGHTS.shape or vec_q.shape != DIM_WEIGHTS.shape:
        raise ValueError(
            f"向量维度应为 {len(DIMENSIONS)}，得到 material={vec_m.shape} "
            f"query={vec_q.shape}"
        )
    delta = vec_m - vec_q
    terms = DIM_WEIGHTS * delta ** 2
    distance = float(math.sqrt(float(terms.sum())))
    return distance, terms, delta


def similarity_from_distance(distance: float) -> float:
    return max(0.0, min(1.0, 1.0 - distance))


def build_family_priors(history_records: Sequence[dict],
                        leaf_nodes: Sequence[str] = LEAF_NODES,
                        alpha: float = PRIOR_ALPHA) -> Dict[str, dict]:
    """按家族汇总历史材料的层级分布并做拉普拉斯平滑。

    返回 ``family_id -> {sample_count, counts, distribution}``，
    distribution 覆盖全部细类节点（未观测节点得到 alpha 平滑质量）。
    """
    leaf_list = list(leaf_nodes)
    priors: Dict[str, dict] = {}
    for record in history_records:
        family_id = record["family_id"]
        node_id = record["node_id"]
        bucket = priors.setdefault(family_id, {
            "sample_count": 0,
            "counts": {nid: 0 for nid in leaf_list},
            "raw_node_counts": {},
        })
        bucket["sample_count"] += 1
        if node_id in bucket["counts"]:
            bucket["counts"][node_id] += 1
        else:
            bucket["raw_node_counts"][node_id] = bucket["raw_node_counts"].get(node_id, 0) + 1

    total_vocab = len(leaf_list)
    for family_id, bucket in priors.items():
        n_family = bucket["sample_count"]
        denom = n_family + alpha * total_vocab
        distribution = {
            nid: (bucket["counts"][nid] + alpha) / denom for nid in leaf_list
        }
        bucket["distribution"] = distribution
    return priors


def prior_for_node(priors: Dict[str, dict], family_id: Optional[str],
                   node_id: Optional[str]) -> tuple[float, int, str]:
    """取某材料在其家族分布下、其解析层级节点的平滑先验。

    家族或节点缺失时回退到全局均匀平滑先验（样本数记 0、scope=global）。
    返回 (prior_value, family_sample_count, scope)。
    """
    if family_id and family_id in priors and node_id in priors[family_id]["distribution"]:
        bucket = priors[family_id]
        return (float(bucket["distribution"][node_id]),
                int(bucket["sample_count"]), "family")
    # 回退：在全部细类上均匀的弱先验
    return (1.0 / len(LEAF_NODES), 0, "global_fallback")


def score_material(material_id: str,
                   material_vector: Sequence[float],
                   query: dict,
                   priors: Dict[str, dict],
                   family_id: Optional[str],
                   node_id: Optional[str]) -> dict:
    """计算单材料初检分与完整分项贡献。"""
    query_vector = query["target_vector"]
    distance, terms, delta = weighted_distance(material_vector, query_vector)
    similarity = similarity_from_distance(distance)
    prior_value, family_n, prior_scope = prior_for_node(priors, family_id, node_id)

    sim_component = SIM_WEIGHT * similarity
    prior_component = PRIOR_WEIGHT * prior_value
    score = sim_component + prior_component

    dim_breakdown = []
    for idx, dim in enumerate(DIMENSIONS):
        dim_breakdown.append({
            "dim": dim,
            "label_zh": DIM_LABELS_ZH[dim],
            "weight": float(DIM_WEIGHTS[idx]),
            "material_value": float(material_vector[idx]),
            "query_value": float(query_vector[idx]),
            "delta": float(delta[idx]),
            "weighted_sq_term": float(terms[idx]),
        })

    return {
        "material_id": material_id,
        "query_id": query["query_id"],
        "query_text": query.get("text", ""),
        "dimensions": dim_breakdown,
        "weighted_distance": round(distance, 12),
        "similarity": round(similarity, 12),
        "similarity_component": round(sim_component, 12),
        "family_id": family_id,
        "prior_node": node_id,
        "family_sample_count": family_n,
        "prior_scope": prior_scope,
        "prior_value": round(prior_value, 12),
        "prior_component": round(prior_component, 12),
        "initial_score": round(score, 12),
        "score_components": {
            "similarity": round(sim_component, 12),
            "family_prior": round(prior_component, 12),
        },
    }


def score_all(materials: Sequence[dict],
              vectors_by_id: Dict[str, List[float]],
              query: dict,
              priors: Dict[str, dict],
              enriched_by_id: Optional[Dict[str, dict]] = None) -> List[dict]:
    """对一批材料按指定查询计算初检分。

    ``enriched_by_id`` 为抽取结果字典（含 family_id / leaf_node_id）；
    缺省时使用材料记录内嵌的 ``truth`` 字段（仅用于生成器自检场景）。
    """
    results: List[dict] = []
    for material in materials:
        mid = material["material_id"]
        if mid not in vectors_by_id:
            continue
        if enriched_by_id is not None and mid in enriched_by_id:
            ext = enriched_by_id[mid]
            family_id = ext.get("family_id")
            node_id = ext.get("leaf_node_id") or ext.get("top_node_id")
        else:
            truth = material.get("truth", {})
            family_id = truth.get("family_id")
            node_id = truth.get("node_id")
        results.append(score_material(
            mid, vectors_by_id[mid], query, priors, family_id, node_id
        ))
    results.sort(key=lambda r: (-r["initial_score"], r["material_id"]))
    return results


def query_similarity_matrix(materials: Sequence[dict],
                            vectors_by_id: Dict[str, List[float]],
                            queries: Sequence[dict]) -> List[dict]:
    """材料 x 查询意图的相似度矩阵（不含先验），用于展示查询意图用途。"""
    rows = []
    for material in materials:
        mid = material["material_id"]
        if mid not in vectors_by_id:
            continue
        row = {"material_id": mid}
        for query in queries:
            distance, _terms, _delta = weighted_distance(
                vectors_by_id[mid], query["target_vector"]
            )
            row[query["query_id"]] = round(similarity_from_distance(distance), 6)
        rows.append(row)
    return rows
