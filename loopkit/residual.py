"""接合处节奏残差与电平跃变检测、归因。

对每个接合块在循环时间线上取环形邻域，计算：
- 相邻采样差分能量（``adj_diff_rms`` / 高分位）；
- 滑动窗短时电平的帧间最大跳变（``level_jump_db``）；
- 削波/平顶采样计数（``clip_count``）；
- 修正后鼓轨/贝斯轨在接合处的分拍相位偏差（``phase_residual_samples``）。

超过配置阈值的接合写入残差清单，并按证据优先级归因到
``peak_limiter_truncation``（峰值限制截断）、``phase_misalignment``
（相位未对齐）或 ``fade_window_insufficient``（淡化窗长不足）之一。
"""
from __future__ import annotations

import numpy as np

from .analysis import circular_take_local, post_alignment_residual
from .gains import short_time_rms

CAUSE_PHASE = "phase_misalignment"
CAUSE_FADE = "fade_window_insufficient"
CAUSE_CLIP = "peak_limiter_truncation"
CAUSE_LABELS = {
    CAUSE_PHASE: "相位未对齐",
    CAUSE_FADE: "淡化窗长不足",
    CAUSE_CLIP: "峰值限制截断",
}


def circular_take(x: np.ndarray, start: int, length: int) -> np.ndarray:
    """从环形数组 ``x`` 的 ``start`` 位置取 ``length`` 个采样（自动回绕）。"""
    n = len(x)
    start = int(start) % n
    idx = (np.arange(length) + start) % n
    return np.asarray(x)[idx]


def measure_joint(
    loop_mix: np.ndarray,
    loop_drums: np.ndarray | None,
    loop_bass: np.ndarray | None,
    block: dict,
    cfg: dict,
    beat_samples: int,
    phase_override: float | None = None,
) -> dict:
    """测量单个接合的残差特征。

    指标（均在循环时间线上按接合块位置环形取窗）：
    - ``adj_diff_rms``：淡化块内相邻采样差分能量，短淡化/接缝click会显著升高；
    - ``level_jump_db``：淡化区前后各一个拍长窗的短时电平差（跨缝电平跃变）；
    - ``clip_count/flat_top_samples``：近满幅平顶/削波签名；
    - ``phase_residual_samples``：修正后鼓/贝斯分拍偏差，可由管线在修正后
      偏移片段上精确复测后通过 ``phase_override`` 传入。
    """
    tol = cfg["tolerances"]
    start = int(block["fade_start"])
    end = int(block["fade_end"])
    fade_len = int(block["fade_length"])
    n = len(loop_mix)

    # 淡化块本身（环形）。
    block_audio = circular_take_local(loop_mix, start, fade_len)
    block_diff = np.diff(block_audio)
    adj_diff_rms = float(np.sqrt(np.mean(block_diff ** 2) + 1e-18)) if len(block_diff) else 0.0
    adj_diff_p99 = float(np.percentile(np.abs(block_diff), 99)) if len(block_diff) else 0.0

    # 跨缝短时电平差：淡化块前/后各取一个拍长窗的 RMS 电平。
    beat_win = int(beat_samples)
    before = circular_take_local(loop_mix, start - beat_win, beat_win)
    after = circular_take_local(loop_mix, end, beat_win)
    level_before_db = float(20.0 * np.log10(np.sqrt(np.mean(before ** 2)) + 1e-12))
    level_after_db = float(20.0 * np.log10(np.sqrt(np.mean(after ** 2)) + 1e-12))
    level_jump_db = float(abs(level_after_db - level_before_db))
    level_section_delta_db = level_jump_db

    # 接合邻域（块前后各一拍）用于削波签名统计。
    region = circular_take_local(loop_mix, start - beat_win, fade_len + 2 * beat_win)

    clip_ceiling = 0.98
    clip_count = int(np.sum(np.abs(region) >= clip_ceiling))
    flat_runs = 0
    high = np.abs(region) >= clip_ceiling
    if np.any(high):
        equal_flat = (np.diff(region) == 0) & high[:-1] & high[1:]
        flat_runs = int(np.sum(equal_flat))

    phase_residual = 0.0
    phase_detail = None
    if phase_override is not None:
        phase_residual = float(phase_override)
        phase_detail = {"source": "corrected_fragment_remeasure", "residual_samples": phase_residual}
    elif loop_drums is not None and loop_bass is not None:
        phase_detail = post_alignment_residual(
            loop_drums,
            loop_bass,
            start,
            int(beat_samples),
            sample_rate=int(cfg.get("sample_rate", 44100)),
            window_beats=4,
        )
        phase_residual = float(phase_detail["residual_samples"])

    return {
        "joint_id": block["joint_id"],
        "seam_sample": start,
        "fade_start": start,
        "fade_end": end if end <= n else end % n,
        "fade_length": fade_len,
        "wrap": bool(block.get("wrap", False)),
        "adj_diff_rms": adj_diff_rms,
        "adj_diff_p99": adj_diff_p99,
        "level_jump_db": level_jump_db,
        "level_section_delta_db": level_section_delta_db,
        "level_before_db": level_before_db,
        "level_after_db": level_after_db,
        "clip_count": clip_count,
        "flat_top_samples": flat_runs,
        "phase_residual_samples": phase_residual,
        "phase_detail": phase_detail,
        "thresholds": {
            "adj_diff_rms": float(tol["residual_adj_diff"]),
            "level_jump_db": float(tol["residual_level_jump_db"]),
            "phase_samples": float(tol["residual_phase_samples"]),
            "clip_samples": int(tol["residual_clip_samples"]),
        },
    }


def classify_joint(metrics: dict, cfg: dict, fade_ratio: float) -> str | None:
    """按证据优先级归因；未超阈值返回 None。"""
    tol = cfg["tolerances"]
    clip_exceed = metrics["clip_count"] >= int(tol["residual_clip_samples"]) or metrics["flat_top_samples"] >= int(
        tol["residual_clip_samples"]
    )
    phase_exceed = metrics["phase_residual_samples"] > float(tol["residual_phase_samples"])
    level_exceed = (
        metrics["level_jump_db"] > float(tol["residual_level_jump_db"])
        or metrics["adj_diff_rms"] > float(tol["residual_adj_diff"])
    )
    if not (clip_exceed or phase_exceed or level_exceed):
        return None
    if clip_exceed:
        return CAUSE_CLIP
    if phase_exceed:
        return CAUSE_PHASE
    return CAUSE_FADE


def scan_residuals(
    loops: dict[str, np.ndarray],
    layout: list[dict],
    joint_meta: dict[str, dict],
    cfg: dict,
    beat_samples: int,
    phase_residual_by_joint: dict[str, float] | None = None,
) -> tuple[list[dict], list[dict]]:
    """扫描全部接合，返回 (残差清单, 逐接合指标表)。"""
    metrics_rows: list[dict] = []
    residual_list: list[dict] = []
    for block in layout:
        if block.get("kind") != "block":
            continue
        jid = block["joint_id"]
        meta = joint_meta.get(jid, {})
        metrics = measure_joint(
            loops["mix"],
            loops.get("drums"),
            loops.get("bass"),
            block,
            cfg,
            beat_samples,
            phase_override=(phase_residual_by_joint or {}).get(jid),
        )
        cause = classify_joint(metrics, cfg, float(meta.get("fade_ratio", 0.5)))
        row = {k: v for k, v in metrics.items() if k != "phase_detail"}
        row["cause"] = cause
        row["cause_label"] = CAUSE_LABELS.get(cause) if cause else None
        row["fade_ratio"] = float(meta.get("fade_ratio", 0.5))
        row["segment_ids"] = [meta.get("from_section"), meta.get("to_section")]
        metrics_rows.append(row)
        if cause is not None:
            residual_list.append(
                {
                    "joint_id": jid,
                    "segment_ids": [meta.get("from_section"), meta.get("to_section")],
                    "seam_sample": int(metrics["seam_sample"]),
                    "fade_start_sample": int(metrics["fade_start"]),
                    "fade_end_sample": int(metrics["fade_end"]),
                    "fade_ratio": float(meta.get("fade_ratio", 0.5)),
                    "cause": cause,
                    "cause_label": CAUSE_LABELS[cause],
                    "metrics": {
                        "phase_residual_samples": round(metrics["phase_residual_samples"], 3),
                        "level_jump_db": round(metrics["level_jump_db"], 3),
                        "adj_diff_rms": round(metrics["adj_diff_rms"], 6),
                        "clip_count": metrics["clip_count"],
                        "flat_top_samples": metrics["flat_top_samples"],
                    },
                }
            )
    return residual_list, metrics_rows
