"""主流程编排：特征 → 初切分 → 重叠分离 → 边界细化 → 归类 → 告警 → 参考比对。"""

from __future__ import annotations

import json
from pathlib import Path

from .alerts import build_alerts
from .classify import classify_events, load_log
from .features import FrameConfig, compute_features
from .generator import read_wav
from .reference import compare_with_main, detect_reference
from .refine import refine_all
from .segmentation import SegmentConfig, detect_candidates
from .separate import separate_candidates


def run_pipeline(data_dir: Path, out_dir: Path,
                 frame_cfg: FrameConfig | None = None,
                 seg_cfg: SegmentConfig | None = None) -> dict:
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    frame_cfg = frame_cfg or FrameConfig()
    signal, sr = read_wav(data_dir / "recording.wav")
    frame_cfg = FrameConfig(sample_rate=sr, frame_length=frame_cfg.frame_length,
                            hop=frame_cfg.hop, n_mels=frame_cfg.n_mels)
    feats = compute_features(signal, frame_cfg)
    candidates, floor = detect_candidates(feats, seg_cfg)
    subs = separate_candidates(feats, candidates, floor)
    refined = refine_all(feats, subs, floor)
    gate_log = load_log(data_dir / "gate_log.csv", "gate")
    device_log = load_log(data_dir / "device_log.csv", "device")
    level_log = load_log(data_dir / "water_level.csv", "level")
    classified = classify_events(feats, refined, gate_log, device_log)
    alerts = build_alerts(classified, level_log)
    ref_events = detect_reference(feats)
    ref_compare = compare_with_main(ref_events, refined)
    result = {
        "frame": {"sample_rate": frame_cfg.sample_rate,
                  "frame_length": frame_cfg.frame_length,
                  "hop": frame_cfg.hop, "n_mels": frame_cfg.n_mels},
        "num_frames": feats.n_frames,
        "candidates": [{"start_frame": s, "end_frame": e,
                        "start_s": feats.sample_of_frame(s) / sr,
                        "end_s": feats.sample_of_frame(e) / sr}
                       for s, e in candidates],
        "events": [{
            "type": ce.type,
            "confidence": ce.confidence,
            "start_s": round(ce.refined.start_s, 4),
            "end_s": round(ce.refined.end_s, 4),
            "start_sample": ce.refined.start_sample,
            "end_sample": ce.refined.end_sample,
            "overlap": ce.refined.sub.overlap,
            "contains_overlap": ce.refined.sub.contains_overlap,
            "note": ce.refined.sub.note,
            "shrink_start_s": round(ce.refined.shrink_start_s, 4),
            "shrink_end_s": round(ce.refined.shrink_end_s, 4),
            "review_priority": ce.review_priority,
            "evidence": ce.evidence,
        } for ce in classified],
        "alerts": [{
            "level": a.level,
            "action": a.action,
            "reason": a.reason,
            "event_start_s": round(a.event.refined.start_s, 4),
            "event_end_s": round(a.event.refined.end_s, 4),
            "near_water_level_change": a.near_water_level_change,
            "level_record_time": a.level_record_time,
        } for a in alerts],
        "reference_compare": ref_compare,
    }
    (out_dir / "events.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(_render_report(result), encoding="utf-8")
    return result


def _render_report(result: dict) -> str:
    lines = [
        "# 闸站声事件边界核对报告",
        "",
        f"- 采样率 {result['frame']['sample_rate']} Hz，帧长 "
        f"{result['frame']['frame_length']}，帧移 {result['frame']['hop']}，"
        f"共 {result['num_frames']} 帧",
        f"- 初切分候选 {len(result['candidates'])} 段，细化后事件 {len(result['events'])} 个",
        "",
        "## 事件明细",
        "",
        "| # | 类型 | 置信度 | 起始(s) | 终止(s) | 起点收缩(s) | 终点收缩(s) | 标注 | 优先复核 |",
        "|---|------|--------|---------|---------|-------------|-------------|------|----------|",
    ]
    for i, ev in enumerate(result["events"], 1):
        flags = []
        if ev["overlap"]:
            flags.append("重叠子事件")
        if ev["contains_overlap"]:
            flags.append("含叠加敲击")
        if ev["note"] == "valley_split":
            flags.append("紧邻分离")
        lines.append(
            f"| {i} | {ev['type']} | {ev['confidence']:.2f} | {ev['start_s']:.3f} | "
            f"{ev['end_s']:.3f} | {ev['shrink_start_s']:.3f} | {ev['shrink_end_s']:.3f} | "
            f"{'、'.join(flags) or '-'} | {'是' if ev['review_priority'] else '否'} |")
    lines += ["", "## 交叉验证依据", ""]
    for i, ev in enumerate(result["events"], 1):
        lines.append(f"- 事件 {i}（{ev['type']} @ {ev['start_s']:.3f}s）：")
        for e in ev["evidence"]:
            lines.append(f"  - {e}")
    lines += ["", "## 联动告警建议", ""]
    if not result["alerts"]:
        lines.append("- 无达到告警阈值的异常敲击事件。")
    for a in result["alerts"]:
        star = "（与水位突变时间接近，优先复核）" if a["near_water_level_change"] else ""
        lines.append(
            f"- [{a['level']}] {a['event_start_s']:.3f}s–{a['event_end_s']:.3f}s "
            f"{a['reason']}；建议动作：{a['action']}{star}")
    rc = result["reference_compare"]
    lines += [
        "",
        "## 独立参考检测器比对",
        "",
        f"- 配对事件 {rc['num_pairs']} 个，参考检测器未匹配 {rc['num_unmatched_reference']} 个，"
        f"主结果未配对 {rc['num_unmatched_main']} 个（多为叠加短促敲击，参考门限不敏感）",
    ]
    if rc["num_pairs"]:
        lines.append(
            f"- 起点偏差均值 {rc['start_dev_mean_s']:+.3f}s（标准差 "
            f"{rc['start_dev_std_s']:.3f}s），终点偏差均值 {rc['end_dev_mean_s']:+.3f}s"
            f"（标准差 {rc['end_dev_std_s']:.3f}s），最大绝对偏差 {rc['max_abs_dev_s']:.3f}s")
    if rc["out_of_tolerance"]:
        lines.append(f"- 超出容差（{rc['tolerance_s']:.2f}s）的事件：")
        for o in rc["out_of_tolerance"]:
            lines.append(
                f"  - 主结果 {o['main_start_s']:.3f}–{o['main_end_s']:.3f}s，"
                f"参考 {o['ref_start_s']:.3f}–{o['ref_end_s']:.3f}s，"
                f"最大偏差 {o['max_abs_dev_s']:.3f}s")
    else:
        lines.append("- 无超出容差的事件。")
    lines.append("")
    return "\n".join(lines)
