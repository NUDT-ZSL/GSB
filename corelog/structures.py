"""构造突变判定：区分缺失段两侧层理方向突变属于岩芯实际构造还是生成漂移。"""

from __future__ import annotations

import numpy as np

from .conditions import dominant_orientation, orientation_histogram
from .continuity import WINDOW, circular_diff

JUMP_MIN_DEG = 8.0    # 邻居间方向突变判定阈值
EDGE_OK_DEG = 10.0    # 生成带边缘与邻居吻合阈值
DRIFT_MIN_DEG = 10.0  # 生成漂移判定阈值


def _dom(gray):
    return dominant_orientation(orientation_histogram(gray))


def judge_interval(completed: np.ndarray, y0: int, y1: int, window: int = WINDOW) -> dict:
    """判定单个缺失段的方向突变来源，输出判定结果与保留/复核建议。"""
    gray = completed.astype(np.float64).mean(axis=2)
    h = gray.shape[0]
    above = gray[max(0, y0 - window): y0, :]
    below = gray[y1: min(h, y1 + window), :]
    mid = max(1, (y1 - y0) // 2)
    top_half = gray[y0: y0 + mid, :]
    bot_half = gray[y0 + mid: y1, :]

    dom_above, dom_below = _dom(above), _dom(below)
    dom_top, dom_bot = _dom(top_half), _dom(bot_half)
    delta_neighbors = circular_diff(dom_above, dom_below)
    edge_top = circular_diff(dom_top, dom_above)
    edge_bot = circular_diff(dom_bot, dom_below)

    if delta_neighbors >= JUMP_MIN_DEG and edge_top <= EDGE_OK_DEG and edge_bot <= EDGE_OK_DEG:
        verdict = "actual"
        advice = "保留"
        rationale = (
            f"上下邻居主方向突变 {delta_neighbors:.1f}°>={JUMP_MIN_DEG}°，"
            f"生成带上/下边缘与对应邻居偏差 {edge_top:.1f}°/{edge_bot:.1f}° 均在 "
            f"{EDGE_OK_DEG}° 内，突变来自岩芯实际构造（断层），补全过渡与两侧一致。"
        )
    elif delta_neighbors < JUMP_MIN_DEG and max(edge_top, edge_bot) > DRIFT_MIN_DEG:
        verdict = "drift"
        advice = "人工复核"
        rationale = (
            f"上下邻居方向一致（突变 {delta_neighbors:.1f}°<{JUMP_MIN_DEG}°），"
            f"但生成带边缘偏差达 {max(edge_top, edge_bot):.1f}°>{DRIFT_MIN_DEG}°，"
            f"突变为补全过程的生成漂移（条件文本与结构条件不符），需人工复核。"
        )
    else:
        verdict = "consistent"
        advice = "保留"
        rationale = (
            f"邻居突变 {delta_neighbors:.1f}°，生成带边缘偏差 "
            f"{edge_top:.1f}°/{edge_bot:.1f}°，未见显著突变或漂移。"
        )
    return {
        "verdict": verdict,
        "advice": advice,
        "delta_neighbors_deg": round(delta_neighbors, 4),
        "edge_top_deg": round(edge_top, 4),
        "edge_bottom_deg": round(edge_bot, 4),
        "rationale": rationale,
    }
