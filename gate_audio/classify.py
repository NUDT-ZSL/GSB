"""事件归类：声学先验 + 设备运行日志 / 闸门启闭记录交叉验证。"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .features import FeatureSequence
from .generator import EVENT_HOIST, EVENT_KNOCK, EVENT_SURGE
from .refine import RefinedEvent

LOG_TOLERANCE_S = 5.0


@dataclass
class LogRecord:
    time_s: float
    source: str
    device: str
    action: str


@dataclass
class ClassifiedEvent:
    refined: RefinedEvent
    type: str
    confidence: float
    acoustic_scores: dict
    evidence: list = field(default_factory=list)
    review_priority: bool = False


def load_log(path: Path, source: str) -> list:
    records = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            records.append(LogRecord(float(row["time_s"]), source,
                                     row.get("device") or row.get("sensor") or "",
                                     row.get("action", "")))
    return records


def acoustic_scores(feats: FeatureSequence, ev: RefinedEvent) -> dict:
    s, e = ev.start_frame, max(ev.end_frame, ev.start_frame + 1)
    dur = ev.end_s - ev.start_s
    flat = float(np.mean(feats.flatness[s:e]))
    centroid = float(np.mean(feats.centroid_hz[s:e]))
    ratio_max = float(np.max(feats.band_ratio_db[s:e]))
    ratio_med = float(np.median(feats.band_ratio_db[s:e]))
    crest = float(np.max(feats.energy_db[s:e]) - np.median(
        feats.energy_db[max(0, s - 30):s + 1])) if s > 0 else 0.0
    knock = 0.0
    knock += 0.40 if dur < 0.7 else max(0.0, 0.40 - 0.3 * (dur - 0.7))
    knock += 0.35 if ratio_max > -6.0 else 0.0
    knock += 0.25 if crest > 6.0 else 0.25 * max(crest, 0.0) / 6.0
    hoist = 0.0
    hoist += 0.35 if 1.0 <= dur <= 8.0 else 0.1
    hoist += 0.35 if flat < 0.02 else 0.05
    hoist += 0.30 if ratio_med < -10.0 else 0.05
    surge = 0.0
    surge += 0.30 if dur >= 1.5 else 0.05
    surge += 0.40 if flat >= 0.03 else 0.05
    surge += 0.30 if ratio_med > -6.0 else 0.05
    total = knock + hoist + surge
    return {
        EVENT_KNOCK: knock / total,
        EVENT_HOIST: hoist / total,
        EVENT_SURGE: surge / total,
        "_duration_s": dur,
        "_flatness": flat,
        "_centroid_hz": centroid,
        "_crest_db": crest,
        "_band_ratio_max_db": ratio_max,
        "_band_ratio_med_db": ratio_med,
    }


def _nearest(records: list, t_s: float) -> tuple:
    best, best_dt = None, None
    for rec in records:
        dt = abs(rec.time_s - t_s)
        if best is None or dt < best_dt:
            best, best_dt = rec, dt
    return best, best_dt


def classify_events(feats: FeatureSequence, refined: list,
                    gate_log: list, device_log: list,
                    tolerance_s: float = LOG_TOLERANCE_S) -> list:
    results = []
    for ev in refined:
        scores = acoustic_scores(feats, ev)
        mid_t = (ev.start_s + ev.end_s) / 2.0
        acoustic_type = max((EVENT_KNOCK, EVENT_HOIST, EVENT_SURGE),
                            key=lambda k: scores[k])
        confidence = 0.45 + 0.45 * scores[acoustic_type]
        final_type = acoustic_type
        evidence = [f"声学先验: {acoustic_type} (时长 {scores['_duration_s']:.2f}s, "
                    f"平稳度 {scores['_flatness']:.3f}, 质心 {scores['_centroid_hz']:.0f}Hz, "
                    f"频带比峰值 {scores['_band_ratio_max_db']:.1f}dB, "
                    f"能量超底 {scores['_crest_db']:.1f}dB)"]
        if acoustic_type == EVENT_HOIST:
            rec, dt = _nearest(gate_log, mid_t)
            if rec is not None and dt <= tolerance_s:
                confidence = min(0.98, confidence + 0.25)
                evidence.append(f"闸门启闭记录匹配: {rec.action} @ {rec.time_s:.3f}s, 偏差 {dt:.2f}s")
            elif rec is not None:
                confidence *= 0.6
                evidence.append(f"闸门记录偏差超窗: 最近记录 @ {rec.time_s:.3f}s, "
                                f"偏差 {dt:.2f}s > 容忍 {tolerance_s:.1f}s，置信度下调")
            else:
                confidence *= 0.7
                evidence.append("无闸门启闭记录可交叉验证，置信度下调")
        elif acoustic_type == EVENT_SURGE:
            rec, dt = _nearest(device_log, mid_t)
            if rec is not None and dt <= tolerance_s:
                confidence = min(0.98, confidence + 0.25)
                evidence.append(f"设备日志匹配: {rec.device} {rec.action} @ {rec.time_s:.3f}s, "
                                f"偏差 {dt:.2f}s")
            elif rec is not None:
                confidence *= 0.6
                evidence.append(f"设备日志偏差超窗: 最近记录 @ {rec.time_s:.3f}s, "
                                f"偏差 {dt:.2f}s > 容忍 {tolerance_s:.1f}s，置信度下调")
            else:
                confidence *= 0.7
                evidence.append("无设备状态变更记录可交叉验证，置信度下调")
        else:
            rec, dt = _nearest(gate_log + device_log, mid_t)
            if ev.sub.overlap:
                confidence = min(0.95, confidence + 0.10)
                evidence.append("叠加在持续事件上的敲击，邻近日志记录归属父事件，"
                                "不作为正常动作声依据")
            elif rec is not None and dt <= 1.0:
                confidence *= 0.7
                evidence.append(f"敲击时刻与日志记录 {rec.action} 过近（{dt:.2f}s），"
                                f"可能为设备正常动作声，置信度下调")
            else:
                confidence = min(0.97, confidence + 0.15)
                evidence.append("日志中无对应设备动作记录，符合异常敲击特征")
        results.append(ClassifiedEvent(
            refined=ev, type=final_type, confidence=round(float(confidence), 3),
            acoustic_scores={k: round(float(v), 3) for k, v in scores.items()},
            evidence=evidence))
    return results
