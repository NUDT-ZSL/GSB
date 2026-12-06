"""低连续性缺失段的候选替代条件建议与人工复核区间清单。"""

from __future__ import annotations

from .conditions import extract_dip
from .continuity import SCORE_THRESHOLD
from .generator import GRAIN_ORDER

MAX_DIP_ADJUST_DEG = 30.0  # 层理倾角可控调整范围


def _signed_dip_delta(current: float, target: float) -> float:
    """轴对称意义下从 current 到 target 的最小有符号调整量。"""
    d = (target - current + 90.0) % 180.0 - 90.0
    return max(-MAX_DIP_ADJUST_DEG, min(MAX_DIP_ADJUST_DEG, d))


def suggest_alternatives(interval_record: dict, text: str) -> list:
    """对评分低于阈值的缺失段给出候选替代条件说明（可控范围内）。"""
    candidates = []
    if interval_record["deviation_deg"] > 10.0:
        dip = extract_dip(text)
        observed = 0.5 * (
            interval_record["dom_above"] + interval_record["dom_below"]
        )
        if dip is not None:
            delta = _signed_dip_delta(dip, observed)
            new_dip = dip + delta
            candidates.append(
                {
                    "field": "层理倾角",
                    "current": f"{dip:.0f}°",
                    "suggested": f"{new_dip:.0f}°",
                    "adjust_deg": round(delta, 2),
                    "within_limit": abs(delta) <= MAX_DIP_ADJUST_DEG,
                    "expected": "方向偏差减小，层理方向直方图相似度提高",
                }
            )
    if interval_record["texture_similarity"] < 0.9:
        grain_now = next((g for g in GRAIN_ORDER if g in text), None)
        if grain_now is not None:
            idx = GRAIN_ORDER.index(grain_now)
            direction = 1 if interval_record["texture_similarity"] < 0.8 else -1
            new_idx = max(0, min(len(GRAIN_ORDER) - 1, idx + direction))
            if new_idx != idx:
                candidates.append(
                    {
                        "field": "颗粒大小",
                        "current": grain_now,
                        "suggested": GRAIN_ORDER[new_idx],
                        "adjust_deg": None,
                        "within_limit": True,
                        "expected": "纹理灰度共生矩阵相似度提高",
                    }
                )
    return candidates


def review_intervals(score_records: list) -> list:
    """需人工复核的岩芯段区间清单。"""
    out = []
    for rec in score_records:
        if rec["score"] < SCORE_THRESHOLD or rec.get("verdict") == "drift":
            out.append(
                {
                    "segment": rec["segment"],
                    "interval": [rec["y0"], rec["y1"]],
                    "score": rec["score"],
                    "reason": "连续性评分低于阈值" if rec["score"] < SCORE_THRESHOLD else "判定为生成漂移",
                }
            )
    return out
