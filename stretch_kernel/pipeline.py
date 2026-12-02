"""段级伸缩编排: 校验 -> 超限判定 -> PSOLA -> 重映射 -> 能量对齐 -> 报告。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

from .alignment import validate_annotations
from .config import E_ALIGN, E_PARAM, OK, StretchConfig
from .pitch import word_pitch_stats
from .psola import (
    StretchResult,
    build_uniform_region,
    build_word_regions,
    stretch,
)


@dataclass
class SegmentRequest:
    seg_id: str
    start: int
    end: int
    target_duration_s: float
    word_targets: dict | None = None  # {词文本: 目标时长秒}


def _sha256_f64(pcm: np.ndarray) -> str:
    return hashlib.sha256(pcm.astype(np.float64).tobytes()).hexdigest()


def energy_onset(pcm: np.ndarray,
                 mapped_start: int,
                 cfg: StretchConfig) -> dict:
    """在重映射起点附近窗口寻找能量起点。

    以短窗能量相对本底噪声的跃升位置作为能量起点, 不做整句平移。
    """
    n = pcm.size
    # 回扫只允许进入词前的短静音区, 不允许追到上一个词的能量峰
    lo = max(0, mapped_start - min(cfg.onset_search_before, 160))
    hi = min(n, mapped_start + cfg.onset_search_after)
    win = 64
    if hi - lo < win:
        return {"onset": int(mapped_start), "error_samples": 0, "in_tolerance": True}

    seg = pcm[lo:hi]
    n_frames = (seg.size - win) // win + 1
    energy = np.empty(n_frames, dtype=np.float64)
    for k in range(n_frames):
        block = seg[k * win:(k + 1) * win]
        energy[k] = float(np.mean(block * block) + 1e-12)

    # 阈值只由映射起点之前的本底窗决定, 避免被前词能量抬高
    pre_frames = max(1, (mapped_start - lo) // win)
    pre = energy[:pre_frames]
    floor = float(np.median(pre))
    mad = float(np.median(np.abs(pre - np.median(pre))) + 1e-12)
    threshold = max(floor * 3.0, floor + 6.0 * mad)
    hits = np.flatnonzero(energy > threshold)
    if hits.size == 0:
        onset = int(mapped_start)
    else:
        first = int(hits[0])
        onset = lo + first * win + win // 2
        # 起点不应落在映射起点之前过远 (能量可能来自前词), 向后夹回
        if onset < mapped_start - 160:
            onset = mapped_start
    error = int(onset - mapped_start)
    return {
        "onset": int(onset),
        "mapped_start": int(mapped_start),
        "error_samples": error,
        "abs_error_samples": abs(error),
        "in_tolerance": abs(error) <= cfg.align_tol_samples,
    }


def _pitch_compare(ref_pcm: np.ndarray,
                   out_pcm: np.ndarray,
                   sr: int,
                   word: dict,
                   mapped_start: int,
                   mapped_end: int,
                   cfg: StretchConfig) -> dict:
    """逐词比较伸缩前后浊音帧基频。"""
    ref_stats = word_pitch_stats(ref_pcm, sr, word["start"], word["end"])
    out_stats = word_pitch_stats(out_pcm, sr, mapped_start, mapped_end)
    ref_med = ref_stats["median_f0"]
    out_med = out_stats["median_f0"]
    if ref_med <= 0.0 or out_med <= 0.0:
        rel = 0.0
        in_tol = True
    else:
        rel = abs(out_med - ref_med) / ref_med
        in_tol = rel <= cfg.pitch_tol
    return {
        "text": word["text"],
        "ref_median_f0": round(ref_med, 3),
        "out_median_f0": round(out_med, 3),
        "delta_f0": round(out_med - ref_med, 3),
        "relative_deviation": round(rel, 5),
        "in_tolerance": in_tol,
        "ref_voiced_frames": ref_stats["voiced_frames"],
        "out_voiced_frames": out_stats["voiced_frames"],
        "ref_p05": ref_stats.get("p05", 0.0),
        "ref_p95": ref_stats.get("p95", 0.0),
        "out_p05": out_stats.get("p05", 0.0),
        "out_p95": out_stats.get("p95", 0.0),
    }


def process_segment(pcm: np.ndarray,
                    sample_rate: int,
                    words: list[dict],
                    request: SegmentRequest,
                    cfg: StretchConfig) -> dict:
    """处理单个画面段, 返回完整可追溯报告 dict。"""
    start, end = int(request.start), int(request.end)
    if end <= start or start < 0 or end > pcm.size:
        return {
            "code": E_PARAM,
            "seg_id": request.seg_id,
            "message": "段区间非法",
            "start": start,
            "end": end,
            "pcm_length": int(pcm.size),
        }

    seg_pcm = pcm[start:end].copy()
    seg_words = [
        {
            "index": w["index"],
            "text": w["text"],
            "kind": w.get("kind", "voiced"),
            "start": int(w["start"]) - start,
            "end": int(w["end"]) - start,
        }
        for w in words
        if int(w["start"]) >= start and int(w["end"]) <= end
    ]

    check = validate_annotations(
        seg_pcm, sample_rate,
        [{"index": w["index"], "start": w["start"], "end": w["end"]} for w in seg_words],
    )
    if check["code"] != OK:
        return {
            "code": E_ALIGN,
            "seg_id": request.seg_id,
            "problems": check["problems"],
            "message": "标注校验失败, 已阻止伸缩",
        }

    original_samples = seg_pcm.size
    original_duration_s = original_samples / sample_rate
    requested_ratio = float(request.target_duration_s) / original_duration_s

    # ---- 段级超限 ----
    seg_dir = cfg.check_segment_ratio(requested_ratio)
    applied_segment_ratio = cfg.clamp_segment_ratio(requested_ratio)
    segment_limit_hit = seg_dir != 0

    # ---- 词级比例与超限 ----
    word_limit_rows = []
    word_bounds = [(w["start"], w["end"]) for w in seg_words]
    requested_word_ratios = []
    applied_word_ratios = []
    for w in seg_words:
        word_len = w["end"] - w["start"]
        if request.word_targets and w["text"] in request.word_targets:
            req_ratio = float(request.word_targets[w["text"]]) / (word_len / sample_rate)
        else:
            req_ratio = requested_ratio
        direction = cfg.check_word_ratio(req_ratio)
        applied = cfg.clamp_word_ratio(req_ratio)
        requested_word_ratios.append(req_ratio)
        applied_word_ratios.append(applied)
        if direction != 0:
            bound = cfg.max_word_ratio if direction > 0 else cfg.min_word_ratio
            exceed = abs(req_ratio - bound)
            word_limit_rows.append({
                "index": w["index"],
                "text": w["text"],
                "direction": "over_max" if direction > 0 else "under_min",
                "requested_ratio": round(req_ratio, 5),
                "reachable_ratio": round(bound, 5),
                "applied_ratio": round(applied, 5),
                "exceed_amount": round(exceed, 5),
                "split_advice": (
                    f"将「{w['text']}」拆为 {int(np.ceil(req_ratio / cfg.max_word_ratio)) + 1} 个画面分镜"
                    if direction > 0
                    else f"将「{w['text']}」与其相邻停顿合并后再压缩, 最低可达 {cfg.min_word_ratio:.2f} 倍"
                ),
            })

    # ---- 构造分段 warp 并执行 PSOLA ----
    if request.word_targets:
        regions = build_word_regions(word_bounds, applied_word_ratios, original_samples)
    else:
        regions = build_uniform_region(original_samples, applied_segment_ratio)
    result: StretchResult = stretch(seg_pcm, regions, sample_rate)
    out_pcm = result.pcm

    # ---- 逐词重映射 / 能量对齐 / 音高核验 ----
    word_rows = []
    pitch_failures = []
    align_failures = []
    for w, req_w_ratio, applied_w_ratio in zip(
        seg_words, requested_word_ratios, applied_word_ratios
    ):
        m_start = int(round(result.map_source_to_output(float(w["start"]))))
        m_end = int(round(result.map_source_to_output(float(w["end"]))))
        onset = energy_onset(out_pcm, m_start, cfg)
        pitch_row = _pitch_compare(
            seg_pcm, out_pcm, sample_rate, w, m_start, m_end, cfg
        )
        row = {
            "index": w["index"],
            "text": w["text"],
            "kind": w["kind"],
            "original_start": int(w["start"]),
            "original_end": int(w["end"]),
            "mapped_start": m_start,
            "mapped_end": m_end,
            "requested_ratio": round(req_w_ratio, 5),
            "applied_ratio": round(applied_w_ratio, 5),
            "onset": onset["onset"],
            "alignment_error_samples": onset["error_samples"],
            "alignment_abs_error_samples": onset["abs_error_samples"],
            "alignment_in_tolerance": onset["in_tolerance"],
            "pitch": pitch_row,
        }
        word_rows.append(row)
        if not pitch_row["in_tolerance"]:
            pitch_failures.append(pitch_row)
        if not onset["in_tolerance"]:
            align_failures.append({
                "index": w["index"],
                "text": w["text"],
                "mapped_start": m_start,
                "onset": onset["onset"],
                "error_samples": onset["error_samples"],
            })

    # 超限词按超出程度降序
    word_limit_rows.sort(key=lambda r: r["exceed_amount"], reverse=True)

    target_samples = int(round(float(request.target_duration_s) * sample_rate))
    report = {
        "code": OK,
        "seg_id": request.seg_id,
        "sample_rate": int(sample_rate),
        "original_samples": int(original_samples),
        "target_samples": target_samples,
        "output_samples": int(out_pcm.size),
        "original_duration_s": round(original_duration_s, 5),
        "target_duration_s": round(float(request.target_duration_s), 5),
        "output_duration_s": round(out_pcm.size / sample_rate, 5),
        "requested_ratio": round(requested_ratio, 5),
        "applied_segment_ratio": round(applied_segment_ratio, 5),
        "segment_limit_hit": segment_limit_hit,
        "segment_limit": {
            "max_stretch_ratio": cfg.max_stretch_ratio,
            "min_stretch_ratio": cfg.min_stretch_ratio,
        },
        "pitch_tol": cfg.pitch_tol,
        "align_tol_samples": cfg.align_tol_samples,
        "words": word_rows,
        "pitch_failures": pitch_failures,
        "alignment_failures": align_failures,
        "over_limit_words": word_limit_rows,
        "input_sha256": _sha256_f64(seg_pcm),
        "output_sha256": _sha256_f64(out_pcm),
    }
    if segment_limit_hit:
        bound = cfg.max_stretch_ratio if seg_dir > 0 else cfg.min_stretch_ratio
        report["segment_limit_advice"] = {
            "direction": "over_max" if seg_dir > 0 else "under_min",
            "reachable_ratio": round(bound, 5),
            "split_advice": (
                "把该画面段拆成多个分镜, 每段伸缩比例保持在上界内"
                if seg_dir > 0
                else "放宽目标时长或并入相邻停顿, 压缩比例不得低于下界"
            ),
        }
    return {"report": report, "output_pcm": out_pcm, "regions": regions}
