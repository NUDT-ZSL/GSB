"""分析主管线：分帧 -> CQT -> 显著性 -> 音符事件 -> 和弦 -> 分段 -> 复核。"""
from __future__ import annotations

import json

import numpy as np

from .chords import ChordMatcher, NO_CHORD
from .dsp import ConstantQTransform, frame_region
from .notes import active_events_at, cluster_note_events
from .salience import SalienceEstimator
from .segment import build_segments

E_NOSIGNAL = "E_NOSIGNAL"
E_OK = "OK"


def load_config(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def measure_energy(region: np.ndarray):
    if len(region) == 0:
        return 0.0, 0.0
    rms = float(np.sqrt(np.mean(region.astype(np.float64) ** 2)))
    peak = float(np.max(np.abs(region)))
    return rms, peak


def analyze(samples: np.ndarray, sample_rate: int, config: dict,
            region_offset: int = 0, confirmed=None):
    """对采样区间执行完整分析，返回结果字典（含业务码）。"""
    frame_length = int(config["frame_length"])
    hop_size = int(config["hop_size"])
    result = {"code": E_OK, "region_samples": int(len(samples))}

    rms, peak = measure_energy(samples)
    result["energy"] = {"rms": round(rms, 8), "peak": round(peak, 8)}

    # 业务码 E_NOSIGNAL：区间不足以估计任何音高
    if len(samples) < int(config["min_signal_samples"]):
        result["code"] = E_NOSIGNAL
        result["reason"] = "region_too_short"
        return result

    # 1) 分帧 + 恒Q变换
    frames, frame_metas = frame_region(samples, frame_length, hop_size, region_offset)
    cqt = ConstantQTransform(
        sample_rate=sample_rate,
        fmin=config["cqt"]["fmin"],
        bins_per_octave=config["cqt"]["bins_per_octave"],
        n_bins=config["cqt"]["n_bins"],
        frame_length=frame_length)
    spectra = np.stack([cqt.transform(f) for f in frames]) if frames else \
        np.zeros((0, cqt.n_bins))
    frame_energies = [float(np.sum(s)) for s in spectra]
    result["frame_metas"] = frame_metas
    result["frame_energies"] = frame_energies
    result["spectra"] = spectra
    result["cqt_freqs"] = cqt.freqs

    # 2) 谐波模板显著性 + 半频/倍频抑制
    estimator = SalienceEstimator(cqt, config["salience"])
    saliences, matches, frame_candidates = [], [], []
    for spec in spectra:
        sal, mat, cands = estimator.frame_candidates(spec)
        saliences.append(sal)
        matches.append(mat)
        frame_candidates.append(cands)
    result["saliences"] = np.stack(saliences) if saliences else None
    result["harmonic_matches"] = np.stack(matches) if matches else None
    result["frame_candidates"] = frame_candidates

    # 3) 跨帧音高聚类 -> 音符事件（弱声部保留并标记）
    events = cluster_note_events(frame_candidates, frame_metas, hop_size,
                                 config["notes"])
    result["note_events"] = events
    strong = [e for e in events if not e["weak"]]
    if not strong:
        result["code"] = E_NOSIGNAL
        result["reason"] = "no_pitch_detected"
        return result

    # 4) 逐帧音级集合 -> 和弦模板匹配
    matcher = ChordMatcher(config["chords"])
    review_cfg = config["review"]
    conflict_margin = float(review_cfg["conflict_margin"])
    strength_ref = float(review_cfg["weak_strength_ratio"]) * float(
        np.median([e["mean_salience"] for e in strong]))
    strength_ref = max(strength_ref, 1e-12)
    frame_labels, frame_confs, frame_margins, frame_alts = [], [], [], []
    for meta in frame_metas:
        center = meta["start_sample"] + hop_size // 2
        active = active_events_at(events, center)
        pcs = {e["midi"] % 12 for e in active}
        bass_pc = (min(e["midi"] for e in active) % 12) if active else None
        label, conf, alts, margin = matcher.match(pcs, bass_pc)
        if active:
            # 弱声部掩盖与同构冲突都会拉低置信度
            mean_sal = sum(e["mean_salience"] for e in active) / len(active)
            conf *= min(1.0, mean_sal / strength_ref)
            conf *= min(1.0, margin / conflict_margin)
        frame_labels.append(label)
        frame_confs.append(conf)
        frame_margins.append(margin)
        frame_alts.append(alts)

    # 5) 段合并 + 最短时长 + 边界对齐
    event_edges = sorted({e["start_sample"] for e in events}
                         | {e["end_sample"] for e in events})
    segments = build_segments(
        frame_labels, frame_confs, hop_size, sample_rate,
        region_offset=region_offset,
        region_end=region_offset + len(samples),
        event_edges=event_edges,
        cfg=config["segment"])

    # 段级候选替代标签：段内各帧替代标签按出现频次聚合
    for seg in segments:
        f0, f1 = seg["frame_range"]
        tally = {}
        for alts in frame_alts[f0:f1]:
            for alt in alts:
                if alt["label"] == seg["label"]:
                    continue
                tally[alt["label"]] = tally.get(alt["label"], 0) + 1
        seg["alternatives"] = [
            {"label": lab, "votes": n}
            for lab, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        ]
        seg["mean_margin"] = round(
            float(np.mean(frame_margins[f0:f1])) if f1 > f0 else 0.0, 6)

    # 已确认标签沿用：与确认项重叠过半的段直接采用确认标签
    confirmed = confirmed or []
    for seg in segments:
        for entry in confirmed:
            overlap = min(seg["end_sec"], entry["end_sec"]) \
                - max(seg["start_sec"], entry["start_sec"])
            if overlap > 0 and overlap >= 0.5 * seg["duration_sec"]:
                seg["label"] = entry["label"]
                seg["confidence"] = 1.0
                seg["status"] = "confirmed"
                break
        else:
            seg["status"] = "pending"

    # 6) 低置信度段 -> 复核清单（含判低依据）
    threshold = float(review_cfg["confidence_threshold"])
    short_sec = float(config["segment"]["short_segment_sec"])
    reviews = []
    for seg in segments:
        if seg["status"] == "confirmed" or seg["label"] == NO_CHORD:
            continue
        if seg["confidence"] >= threshold:
            continue
        reasons = []
        seg_events = [e for e in events
                      if e["start_sample"] < seg["end_sample"]
                      and e["end_sample"] > seg["start_sample"]]
        if seg["mean_margin"] < conflict_margin:
            reasons.append("harmonic_conflict")
        if any(e["weak"] for e in seg_events):
            reasons.append("weak_voice_masking")
        if seg["duration_sec"] < short_sec:
            reasons.append("short_boundary")
        if not reasons:
            reasons.append("low_confidence")
        reviews.append({
            "start_sec": seg["start_sec"],
            "end_sec": seg["end_sec"],
            "label": seg["label"],
            "confidence": seg["confidence"],
            "reason": ",".join(reasons),
            "primary_reason": reasons[0],
            "alternatives": seg["alternatives"],
        })
        seg["status"] = "review"

    result["segments"] = segments
    result["reviews"] = reviews
    result["frame_labels"] = frame_labels
    result["frame_confidences"] = frame_confs

    # 8) 复核摘要
    reason_counts = {}
    for r in reviews:
        reason_counts[r["primary_reason"]] = reason_counts.get(r["primary_reason"], 0) + 1
    result["summary"] = {
        "processed_duration_sec": round(len(samples) / sample_rate, 6),
        "n_segments": len(segments),
        "n_review": len(reviews),
        "review_reason_counts": reason_counts,
        "segments": [
            {"start_sec": s["start_sec"], "end_sec": s["end_sec"],
             "label": s["label"], "confidence": s["confidence"],
             "status": s["status"]}
            for s in segments
        ],
    }
    return result
