"""以生成器真值逐片段核对切分边界、二分标签与可信度排序。"""
from __future__ import annotations

from typing import Any


def temporal_iou(seg: dict[str, Any], truth: dict[str, Any]) -> float:
    s0, s1 = seg["t0"], seg["t1"]
    t0, t1 = int(truth["start_frame"]), int(truth["end_frame"])
    inter = max(0, min(s1, t1) - max(s0, t0) + 1)
    union = (s1 - s0 + 1) + (t1 - t0 + 1) - inter
    return float(inter / max(union, 1))


def match_segments_to_truth(
    segments: list[dict[str, Any]], truth_events: list[dict[str, Any]], eval_cfg: dict[str, Any]
) -> dict[str, Any]:
    """贪心最大 IoU 匹配（时间区间 IoU + 频率中心通道约束）。"""
    tol_frames = int(eval_cfg.get("boundary_tol_frames", 8))
    iou_thr = float(eval_cfg.get("iou_hit_threshold", 0.55))
    freq_tol = float(eval_cfg.get("freq_center_tol_channels", 5))

    candidates = []
    for seg in segments:
        seg_fc = 0.5 * (seg["f0"] + seg["f1"])
        for truth in truth_events:
            tiou = temporal_iou(seg, truth)
            freq_err = abs(seg_fc - float(truth["freq_channel_center"]))
            if tiou >= 0.25 and freq_err <= freq_tol + 3:
                candidates.append(
                    {
                        "segment_id": seg["segment_id"],
                        "truth_event_id": truth["event_id"],
                        "tiou": tiou,
                        "start_err": abs(seg["t0"] - int(truth["start_frame"])),
                        "end_err": abs(seg["t1"] - int(truth["end_frame"])),
                        "freq_center_err_ch": round(freq_err, 2),
                    }
                )
    candidates.sort(key=lambda c: (-c["tiou"], c["start_err"] + c["end_err"]))

    used_segments: set[str] = set()
    used_truth: set[str] = set()
    matches: list[dict[str, Any]] = []
    for cand in candidates:
        if cand["segment_id"] in used_segments or cand["truth_event_id"] in used_truth:
            continue
        seg = next(s for s in segments if s["segment_id"] == cand["segment_id"])
        truth = next(t for t in truth_events if t["event_id"] == cand["truth_event_id"])
        boundary_hit = (
            cand["tiou"] >= iou_thr
            and cand["start_err"] <= tol_frames
            and cand["end_err"] <= tol_frames
            and cand["freq_center_err_ch"] <= freq_tol
        )
        pred_label = seg["classification"]["label"]
        matches.append(
            {
                **cand,
                "boundary_hit": bool(boundary_hit),
                "truth_label": truth["truth_label"],
                "scenario": truth.get("scenario", ""),
                "pred_label": pred_label,
                "label_match": bool(pred_label == truth["truth_label"]),
                "confidence": seg["classification"]["confidence"],
                "has_contradiction": seg["classification"]["has_contradiction"],
                "unresolved_contradiction": seg["classification"]["unresolved_contradiction"],
                "segment_freq_range": [seg["f0"], seg["f1"]],
                "segment_time_range": [seg["t0"], seg["t1"]],
            }
        )
        used_segments.add(cand["segment_id"])
        used_truth.add(cand["truth_event_id"])

    return {
        "matches": matches,
        "unmatched_segment_ids": [s["segment_id"] for s in segments if s["segment_id"] not in used_segments],
        "unmatched_truth_event_ids": [t["event_id"] for t in truth_events if t["event_id"] not in used_truth],
        "n_truth": len(truth_events),
        "n_segments": len(segments),
    }


def confusion_stats(matching: dict[str, Any]) -> dict[str, Any]:
    confusion = {"astro": {"pred_astro": 0, "pred_rfi": 0}, "rfi": {"pred_astro": 0, "pred_rfi": 0}}
    for match in matching["matches"]:
        confusion[match["truth_label"]][f"pred_{match['pred_label']}"] += 1
    matched = len(matching["matches"])
    correct = sum(1 for m in matching["matches"] if m["label_match"])
    boundary_hits = sum(1 for m in matching["matches"] if m["boundary_hit"])

    def prf(label: str) -> dict[str, float]:
        tp = confusion[label][f"pred_{label}"]
        fp = sum(1 for m in matching["matches"] if m["pred_label"] == label and m["truth_label"] != label)
        other = "rfi" if label == "astro" else "astro"
        fn = confusion[label][f"pred_{other}"]
        precision = tp / max(tp + fp, 1)
        recall = tp / max(tp + fn, 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-9)
        return {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}

    return {
        "confusion": confusion,
        "matched": matched,
        "correct_labels": correct,
        "label_accuracy": round(correct / max(matched, 1), 4),
        "boundary_hits": boundary_hits,
        "boundary_hit_rate": round(boundary_hits / max(matching["n_truth"], 1), 4),
        "match_rate": round(matched / max(matching["n_truth"], 1), 4),
        "segment_precision": round(matched / max(matching["n_segments"], 1), 4),
        "astro": prf("astro"),
        "rfi": prf("rfi"),
    }


def render_verification_table(matching: dict[str, Any]) -> str:
    lines = [
        "| 真值事件 | 情形 | 真值标签 | 匹配片段 | 片段帧范围 | 帧误差(起/止) | 时间IoU | 边界命中 | 预测标签 | 可信度 | 矛盾 |",
        "|---|---|---|---|---|---|---:|---|---|---:|---|",
    ]
    for m in sorted(matching["matches"], key=lambda x: x["truth_event_id"]):
        lines.append(
            f"| `{m['truth_event_id']}` | {m['scenario']} | {m['truth_label']} | `{m['segment_id']}` | "
            f"{m['segment_time_range'][0]}–{m['segment_time_range'][1]} | {m['start_err']}/{m['end_err']} | "
            f"{m['tiou']:.3f} | {'是' if m['boundary_hit'] else '否'} | {m['pred_label']} | "
            f"{m['confidence']:.3f} | {'⚠' if m['has_contradiction'] else ''} |"
        )
    if matching["unmatched_truth_event_ids"]:
        lines.append(f"| 未匹配真值 | — | — | — | — | — | — | — | — | — | {matching['unmatched_truth_event_ids']} |")
    if matching["unmatched_segment_ids"]:
        lines.append(f"| 多余片段 | — | — | {matching['unmatched_segment_ids']} | — | — | — | — | — | — | — |")
    return "\n".join(lines)
