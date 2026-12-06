"""敏感听觉事件区间的平滑量化与重叠窗过渡。

核心思想：量化步长不应在标注区间边界处瞬时跳变（否则量化噪声台阶会在
事件边缘产生可闻突变）。这里为每个 MDCT 块计算一个连续的灵敏度系数
``g_k∈[0,1]``：区间外 g=0（使用名义步长 q_b），区间内 g=1（使用更细的
``q_b*SENS_Q_FACTOR``），两侧在 ``SENS_TRANSITION_MS`` 的重叠窗内用
raised-cosine 平滑过渡。MDCT 的 50% 重叠相加进一步平滑块间接力。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C


def sample_sensitivity_curve(n_samples: int, annotations: List[Dict[str, Any]],
                              transition_samples: int = C.SENS_TRANSITION_SAMPLES
                              ) -> np.ndarray:
    """逐样本灵敏度 g[n]∈[0,1]，所有区间取最大值。"""
    g = np.zeros(n_samples, dtype=np.float64)
    w = max(1, int(transition_samples))
    for ann in annotations:
        start = int(ann["start"])
        end = int(ann["end"])
        start = min(max(start, 0), n_samples)
        end = min(max(end, 0), n_samples)
        if end <= start:
            continue
        # 区间内部
        g[start:end] = np.maximum(g[start:end], 1.0)
        # 进入过渡 [start-w, start]：0 -> 1 raised-cosine
        e0, e1 = max(0, start - w), start
        if e1 > e0:
            u = np.arange(e1 - e0) / max(1, e1 - e0)
            ramp = 0.5 - 0.5 * np.cos(np.pi * u)
            g[e0:e1] = np.maximum(g[e0:e1], ramp)
        # 退出过渡 [end, end+w]：1 -> 0
        x0, x1 = end, min(n_samples, end + w)
        if x1 > x0:
            u = np.arange(x1 - x0) / max(1, x1 - x0)
            ramp = 0.5 + 0.5 * np.cos(np.pi * u)
            g[x0:x1] = np.maximum(g[x0:x1], ramp)
    return np.clip(g, 0.0, 1.0)


def block_sensitivity(g_sample: np.ndarray, n_samples: int,
                     H: int = C.MDCT_BINS) -> np.ndarray:
    """把逐样本灵敏度平均到每个 MDCT 块的时间支撑上，返回 g_k (K,)。

    块 k 在原始段坐标中覆盖 [kH-H, kH+H)（分析缓冲在 x 前补了 H 零）。
    """
    k_frames = int(np.ceil(n_samples / H)) + 1
    g_k = np.zeros(k_frames, dtype=np.float64)
    for k in range(k_frames):
        lo = max(0, k * H - H)
        hi = min(n_samples, k * H + H)
        if hi > lo:
            g_k[k] = float(np.mean(g_sample[lo:hi]))
    return g_k


def sensitivity_profile(annotations: List[Dict[str, Any]], n_samples: int
                         ) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (逐样本 g, 逐块 g_k)。"""
    g_sample = sample_sensitivity_curve(n_samples, annotations)
    g_k = block_sensitivity(g_sample, n_samples)
    return g_sample, g_k


def smooth_step_for_nominal(q_nominal: int, g_k: np.ndarray,
                             factor: float = C.SENS_Q_FACTOR) -> np.ndarray:
    """名义步长 + 块灵敏度 -> 每块有效整数步长 (K,)，保证 >=1 且不粗于名义值。"""
    q = int(max(1, q_nominal))
    q_eff_float = q * (1.0 - g_k * (1.0 - factor))
    q_eff = np.maximum(1, np.round(q_eff_float)).astype(np.int64)
    q_eff = np.minimum(q_eff, q)  # 平滑只可能更细或相等
    return q_eff


def build_smooth_q_kb(q_b: np.ndarray, g_k: np.ndarray, n_bands: int,
                       factor: float = C.SENS_Q_FACTOR) -> np.ndarray:
    """名义每带步长 q_b (B,) + g_k (K,) -> 调度表 q_kb (K,B) int64。"""
    k_frames = g_k.shape[0]
    q_kb = np.empty((k_frames, n_bands), dtype=np.int64)
    for b, q in enumerate(q_b):
        q_kb[:, b] = smooth_step_for_nominal(int(q), g_k, factor)
    return q_kb


def interval_frame_stats(annotations: List[Dict[str, Any]],
                         frame_centers: np.ndarray,
                         margin_samples: int = C.SENS_TRANSITION_SAMPLES
                         ) -> Dict[str, Any]:
    """把标注区间映射到 STFT 帧序号（供敏感局部评分）。"""
    frames = []
    for ann in annotations:
        lo = int(ann["start"]) - margin_samples
        hi = int(ann["end"]) + margin_samples
        idx = np.where((frame_centers >= lo) & (frame_centers <= hi))[0]
        frames.append({
            "id": ann.get("id", "?"),
            "start": int(ann["start"]),
            "end": int(ann["end"]),
            "kind": ann.get("kind", "event"),
            "frame_indices": [int(i) for i in idx],
        })
    union = sorted({i for item in frames for i in item["frame_indices"]})
    return {"intervals": frames, "sensitive_frame_indices": union}


def schedule_summary(q_b: np.ndarray, q_kb: np.ndarray,
                     annotations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """生成可读的调度摘要（每带名义/最细步长、过渡块数等）。"""
    k_frames, n_bands = q_kb.shape
    touched = int(np.count_nonzero(q_kb < np.asarray(q_b)[None, :]))
    return {
        "n_blocks": int(k_frames),
        "n_bands": int(n_bands),
        "n_annotations": len(annotations),
        "transition_ms": C.SENS_TRANSITION_MS,
        "sens_q_factor": C.SENS_Q_FACTOR,
        "blocks_with_finer_quant": touched,
        "q_nominal": [int(x) for x in q_b],
        "q_min_per_band": [int(x) for x in q_kb.min(axis=0)],
        "q_max_per_band": [int(x) for x in q_kb.max(axis=0)],
    }
