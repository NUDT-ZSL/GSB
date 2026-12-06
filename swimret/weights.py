"""查询自适应融合权重：字段覆盖度 × 分量稳定性。"""
from __future__ import annotations
from typing import Any

from . import FIELD_ORDER

# 稳定性方差的参考尺度：分量均值落在 [0,1]，bootstrap 方差典型在 1e-3~4e-3。
# 取 0.002 使稳定性差异在权重中可辨识（方差翻倍 -> 稳定因子明显下降）。
VARIANCE_REFERENCE = 0.002
WEIGHT_EPS = 1e-12


class WeightError(Exception):
    def __init__(self, query_id: str, coverage: dict[str, float]):
        self.query_id = query_id
        self.coverage = coverage
        super().__init__(f"E_WEIGHT query={query_id} coverage={coverage}")

    def envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": "E_WEIGHT",
                "message": "全部字段在候选集与查询中均无有效覆盖，无法确定融合权重",
                "query_id": self.query_id,
                "coverage": self.coverage,
            },
        }


def compute_weights(bundle: dict[str, Any]) -> dict[str, Any]:
    """根据分量账目计算四字段权重，归一到和为 1。

    每个权重保留两项来源数值：
    - coverage：该字段在候选集有效且被查询槽位激活的候选比例；
    - stability_variance：该分量在固定种子重复采样上的均值方差估计。
    权重原始分 ``raw = coverage / (1 + variance / VARIANCE_REFERENCE)``。
    """
    query_id = bundle["query_id"]
    rows: list[dict[str, Any]] = []
    raw_scores: dict[str, float] = {}
    coverages: dict[str, float] = {}

    for field in FIELD_ORDER:
        provenance = bundle["provenance"].get(field, {})
        active = bool(provenance.get("active"))
        availability = bundle["availability_matrix"].get(field, [])
        n_total = len(bundle.get("clip_ids", [])) or len(availability)
        valid_clips = sum(1 for value in availability if value > 0)
        coverage = round(float(sum(availability) / n_total), 6) if active and n_total else 0.0
        coverages[field] = coverage
        stability = bundle["stability"].get(field, {})
        variance = float(stability.get("variance", 0.0) or 0.0)
        stability_factor = 1.0 / (1.0 + variance / VARIANCE_REFERENCE)
        raw = coverage * stability_factor
        raw_scores[field] = raw
        rows.append({
            "field": field,
            "field_zh": {"stroke": "泳姿标签", "cycle": "动作周期编号",
                          "split": "分段计时", "cadence_turn": "划频与转身标记"}[field],
            "active_in_query": active,
            "coverage": coverage,
            "coverage_source": {
                "definition": "查询激活该字段时，候选片段中该字段（或激活子信号）有效比例的均值",
                "valid_clip_units": valid_clips,
                "total_clips": n_total,
                "mean_availability": coverage,
            },
            "stability_variance": variance,
            "stability_source": stability,
            "variance_reference": VARIANCE_REFERENCE,
            "stability_factor": round(stability_factor, 8),
            "raw_score": round(raw, 10),
            "weight": 0.0,
        })

    total_raw = sum(raw_scores.values())
    if total_raw <= WEIGHT_EPS:
        raise WeightError(query_id, coverages)

    for row in rows:
        row["weight"] = round(raw_scores[row["field"]] / total_raw, 10)
    # 修正四舍五入导致的和误差，保证严格和为 1
    weight_sum = sum(row["weight"] for row in rows)
    if abs(weight_sum - 1.0) > 1e-9:
        leader = max(rows, key=lambda row: row["weight"])
        leader["weight"] = round(leader["weight"] + (1.0 - weight_sum), 10)

    return {
        "query_id": query_id,
        "formula": f"w_f = (coverage_f * (1 + var_f/{VARIANCE_REFERENCE})^-1) / sum_g(...)",
        "variance_reference": VARIANCE_REFERENCE,
        "weights": rows,
        "weight_map": {row["field"]: row["weight"] for row in rows},
        "coverage": coverages,
        "sum_weight": round(sum(row["weight"] for row in rows), 12),
        "status": "ok",
    }
