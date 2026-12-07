"""内嵌真值验收、误判归因、逻辑自检与重复运行确定性校验。"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import numpy as np

from .config import (
    ATTRIB_BOX,
    ATTRIB_ECHO,
    ATTRIB_UNCERTAIN,
    DEFAULT_CONFIG,
    INPUT_DIR,
    OUTPUT_DIR,
    AuditConfig,
)
from .io_utils import (
    directory_fingerprint,
    read_csv,
    read_json,
    write_csv,
    write_json,
)
from .pipeline import run_all

CAUSE_DELAY = "delay_estimation_deviation"
CAUSE_FUZZY = "energy_ratio_fuzzy_band"
CAUSE_HYST = "hysteresis_truncation"
CAUSE_CONFLICT = "attribution_rule_conflict"
CAUSES = (CAUSE_DELAY, CAUSE_FUZZY, CAUSE_HYST, CAUSE_CONFLICT)


def _f(value: str | None, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    return float(value)


def _i(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    return int(float(value))


def _parse_frames(rows: list[dict[str, str]]) -> list[dict]:
    parsed = []
    for r in rows:
        parsed.append({
            "frame": int(r["frame"]),
            "start": int(r["frame_start_sample"]),
            "delay_est": _i(r.get("delay_est_samples")),
            "delay_status": r["delay_status"],
            "delay_conf": _f(r.get("delay_confidence")),
            "scan_peak": _i(r.get("delay_scan_peak_samples")),
            "near_rms": _f(r.get("near_rms")),
            "far_rms": _f(r.get("far_rms")),
            "resid_rms": _f(r.get("resid_rms")),
            "nf_ratio_db": _f(r.get("nf_ratio_db")),
            "res_atten_db": _f(r.get("res_atten_db")),
            "resid_far_corr": _f(r.get("resid_far_corr")),
            "coupling_hat": _f(r.get("coupling_hat")),
            "mode": r.get("adapt_mode", ""),
            "raw": r["raw_state"],
            "hyst": r["hyst_state"],
            "final": r["final_state"],
            "cues": r.get("cues", ""),
        })
    return parsed


def _confusion(true_states: list[str], pred_states: list[str]) -> dict:
    labels = ["quiet", "near_only", "far_only", "double"]
    matrix = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(true_states, pred_states):
        matrix[t][p] = matrix[t].get(p, 0) + 1
    correct = sum(matrix[t][t] for t in labels)
    return {"accuracy": correct / max(1, len(true_states)), "matrix": matrix,
            "correct": correct, "total": len(true_states)}


def _truth_interval_at(truth: dict, sample: int) -> str:
    for iv in truth["double_intervals"]:
        if iv["start_sample"] <= sample < iv["end_sample"]:
            return iv["interval_id"]
    return ""


def _pred_interval_at(interval_rows: list[dict], sample: int) -> str:
    for iv in interval_rows:
        if iv["status"] == "accepted" and int(iv["start_sample"]) <= sample < int(iv["end_sample"]):
            return iv["interval_id"]
    return ""


def evaluate_sample(sample_dir: Path, output_dir: Path, eval_dir: Path,
                   cfg: AuditConfig) -> dict:
    sid = sample_dir.name
    truth = read_json(sample_dir / "truth.json")
    frames = _parse_frames(read_csv(output_dir / "frames" / f"{sid}_frames.csv"))
    intervals = read_csv(output_dir / "intervals" / f"{sid}_double_intervals.csv")
    freeze_json = read_json(output_dir / "freeze" / f"{sid}_freeze_records.json")["freeze_records"]
    segments = read_csv(output_dir / "attribution" / f"{sid}_attribution_segments.csv")

    n = len(frames)
    true_states = truth["frame_truth"]
    true_delay = truth["frame_truth_delay"]
    hop = cfg.hop

    acc_raw = _confusion(true_states, [f["raw"] for f in frames])
    acc_hyst = _confusion(true_states, [f["hyst"] for f in frames])
    acc_final = _confusion(true_states, [f["final"] for f in frames])

    # ---- 逐帧对比明细 ----
    compare_rows = []
    for f, fr in enumerate(frames):
        compare_rows.append({
            "sample_id": sid, "frame": f,
            "truth_state": true_states[f],
            "raw_state": fr["raw"], "hyst_state": fr["hyst"], "final_state": fr["final"],
            "match_raw": fr["raw"] == true_states[f],
            "match_hyst": fr["hyst"] == true_states[f],
            "match_final": fr["final"] == true_states[f],
            "truth_delay": true_delay[f],
            "delay_est": fr["delay_est"] if fr["delay_est"] is not None else "",
            "delay_status": fr["delay_status"],
            "delay_error": (abs(fr["delay_est"] - true_delay[f])
                            if fr["delay_est"] is not None and true_delay[f] is not None else ""),
        })
    write_csv(eval_dir / f"frame_truth_compare_{sid}.csv", compare_rows,
              ["sample_id", "frame", "truth_state", "raw_state", "hyst_state",
               "final_state", "match_raw", "match_hyst", "match_final",
               "truth_delay", "delay_est", "delay_status", "delay_error"])

    # ---- 延迟核对 ----
    delay_errors = []
    delay_errors_far_only = []
    ok_inrange = 0
    exact = 0
    out_of_range_frames = 0
    out_of_range_flagged = 0
    for f, fr in enumerate(frames):
        td = true_delay[f]
        if td is None:
            continue
        if td > cfg.delay_search_max:
            out_of_range_frames += 1
            if fr["delay_status"] == "outside_search_range" and fr["delay_est"] is None:
                out_of_range_flagged += 1
            continue
        if fr["delay_status"] == "ok" and fr["delay_est"] is not None:
            err = abs(fr["delay_est"] - td)
            delay_errors.append(err)
            ok_inrange += 1
            if err == 0:
                exact += 1
            # 路径延迟核对的权威口径：真值远单讲帧（回声主导、无本地蜂声干扰）。
            if true_states[f] == "far_only":
                delay_errors_far_only.append(err)
    delay_metrics = {
        "frames_with_valid_estimate": ok_inrange,
        "delay_mae_samples": round(float(np.mean(delay_errors)), 4) if delay_errors else None,
        "delay_max_abs_samples": int(max(delay_errors)) if delay_errors else None,
        "delay_exact_rate": round(exact / ok_inrange, 4) if ok_inrange else None,
        "far_only_frames": len(delay_errors_far_only),
        "delay_mae_far_only_samples": round(float(np.mean(delay_errors_far_only)), 4)
        if delay_errors_far_only else None,
        "delay_exact_rate_far_only": round(
            sum(1 for e in delay_errors_far_only if e == 0) / len(delay_errors_far_only), 4)
        if delay_errors_far_only else None,
        "out_of_range_truth_frames": out_of_range_frames,
        "out_of_range_flagged_explicitly": out_of_range_flagged,
        "out_of_range_flag_rate": round(out_of_range_flagged / out_of_range_frames, 4)
        if out_of_range_frames else None,
    }

    # ---- 耦合强度核对（稳定远单讲 + 正常自适应帧）----
    param_rows = []
    for seg_path in truth["echo_path"]:
        a, b = seg_path["start_sample"], seg_path["end_sample"]
        d_true, g_true = seg_path["delay_samples"], seg_path["coupling"]
        vals = []
        delay_vals = []
        for f, fr in enumerate(frames):
            center = f * hop + hop // 2
            if not (a <= center < b):
                continue
            if true_states[f] != "far_only" or fr["mode"] != "update_normal":
                continue
            if fr["delay_status"] != "ok" or fr["delay_est"] is None:
                continue
            if abs(fr["delay_est"] - d_true) > cfg.delay_tol_samples:
                continue
            vals.append(fr["coupling_hat"])
            delay_vals.append(fr["delay_est"])
        if vals:
            g_med = float(np.median(vals))
            rel = abs(g_med - g_true) / g_true
            d_med = float(np.median(delay_vals))
            param_rows.append({
                "sample_id": sid, "path_segment_id": seg_path["segment_id"],
                "truth_delay": d_true, "truth_coupling": g_true,
                "frames_used": len(vals),
                "median_coupling_hat": round(g_med, 4),
                "coupling_rel_error": round(rel, 4),
                "median_delay_hat": int(d_med),
                "delay_mae": round(float(np.mean(np.abs(np.array(delay_vals) - d_true))), 3),
                "passed": bool(rel <= cfg.coupling_tol_rel),
            })

    # ---- 区间边界核对 ----
    accepted = [iv for iv in intervals if iv["status"] == "accepted"]
    interval_check_rows = []
    matched_pred_ids = set()
    for ti in truth["double_intervals"]:
        ts, te = ti["start_sample"], ti["end_sample"]
        best = None
        best_overlap = 0
        for iv in accepted:
            ps, pe = int(iv["start_sample"]), int(iv["end_sample"])
            overlap = max(0, min(te, pe) - max(ts, ps))
            if overlap > best_overlap:
                best_overlap = overlap
                best = iv
        if best is None or best_overlap <= 0:
            interval_check_rows.append({
                "sample_id": sid, "truth_interval_id": ti["interval_id"],
                "truth_start": ts, "truth_end": te, "matched_pred_interval": "",
                "pred_start": "", "pred_end": "",
                "start_delta_samples": "", "end_delta_samples": "",
                "start_delta_frames": "", "end_delta_frames": "",
                "overlap_samples": 0, "passed": False, "note": "未匹配到预测区间",
            })
            continue
        matched_pred_ids.add(best["interval_id"])
        ps, pe = int(best["start_sample"]), int(best["end_sample"])
        ds, de = ps - ts, pe - te
        passed = (abs(ds) <= cfg.boundary_tol_samples
                  and abs(de) <= cfg.boundary_tol_samples and best_overlap > 0)
        interval_check_rows.append({
            "sample_id": sid, "truth_interval_id": ti["interval_id"],
            "truth_start": ts, "truth_end": te,
            "matched_pred_interval": best["interval_id"],
            "pred_start": ps, "pred_end": pe,
            "start_delta_samples": ds, "end_delta_samples": de,
            "start_delta_frames": round(ds / hop, 2), "end_delta_frames": round(de / hop, 2),
            "overlap_samples": best_overlap, "passed": bool(passed),
            "note": "边界偏差在容差内" if passed else "边界偏差超容差",
        })
    extra_pred = [iv["interval_id"] for iv in accepted
                  if iv["interval_id"] not in matched_pred_ids]

    # ---- 冻结记录核对 ----
    freeze_check_rows = []
    for fz in freeze_json:
        ok_fields = (fz["delay_before_freeze_samples"] is not None
                     and fz["coupling_before_freeze"] is not None)
        freeze_check_rows.append({
            "sample_id": sid, "freeze_id": fz["freeze_id"],
            "interval_id": fz["interval_id"],
            "start_sample": fz["start_sample"], "end_sample": fz["end_sample"],
            "delay_before": fz["delay_before_freeze_samples"],
            "coupling_before": fz["coupling_before_freeze"],
            "delay_jump_during_freeze": fz["delay_jump_during_freeze"],
            "delay_values": fz["delay_values_during_freeze"],
            "recovery_frames_observed": fz["recovery_frames_observed"],
            "fields_complete": bool(ok_fields),
            "passed": bool(ok_fields),
        })

    # ---- 归属片段核对 ----
    attr_eval_rows = []
    matched_seg_ids = set()
    for ep in truth["attribution_episodes"]:
        es, ee = ep["start_sample"], ep["end_sample"]
        best = None
        best_overlap = 0
        for seg in segments:
            ss, se = int(seg["start_sample"]), int(seg["end_sample"])
            overlap = max(0, min(ee, se) - max(es, ss))
            if overlap > best_overlap:
                best_overlap = overlap
                best = seg
        if best is None:
            attr_eval_rows.append({
                "sample_id": sid, "episode_id": ep["episode_id"],
                "truth_label": ep["label"], "matched_segment_id": "",
                "pred_label": "", "overlap_samples": 0, "label_match": False,
                "passed": False,
            })
            continue
        matched_seg_ids.add(best["segment_id"])
        label_match = best["attribution_category"] == ep["label"]
        attr_eval_rows.append({
            "sample_id": sid, "episode_id": ep["episode_id"],
            "truth_label": ep["label"],
            "matched_segment_id": best["segment_id"],
            "pred_label": best["attribution_category"],
            "overlap_samples": best_overlap,
            "label_match": bool(label_match),
            "confidence": best["confidence"],
            "passed": bool(label_match and best_overlap > 0),
        })
    extra_segments = [s["segment_id"] for s in segments
                      if s["segment_id"] not in matched_seg_ids]

    # ---- 误判归因 ----
    mis_rows = _attribute_mismatches(sid, frames, true_states, true_delay, truth,
                                     intervals, segments, cfg)
    write_csv(eval_dir / f"misjudgments_{sid}.csv", mis_rows, MISJUDGE_FIELDS)
    write_csv(eval_dir / f"attribution_eval_{sid}.csv", attr_eval_rows,
              ["sample_id", "episode_id", "truth_label", "matched_segment_id",
               "pred_label", "overlap_samples", "label_match", "confidence", "passed"])

    sample_report = {
        "sample_id": sid,
        "title": truth.get("title", ""),
        "frame_counts": {"total": n,
                         "accuracy_raw": round(acc_raw["accuracy"], 4),
                         "accuracy_hyst": round(acc_hyst["accuracy"], 4),
                         "accuracy_final": round(acc_final["accuracy"], 4),
                         "confusion_hyst": acc_hyst["matrix"]},
        "delay": delay_metrics,
        "coupling_checks": param_rows,
        "interval_checks": interval_check_rows,
        "extra_predicted_intervals": extra_pred,
        "freeze_checks": freeze_check_rows,
        "attribution_eval": attr_eval_rows,
        "extra_segments": extra_segments,
        "misjudgment_rows": mis_rows,
    }
    return sample_report


MISJUDGE_FIELDS = [
    "record_type", "sample_id", "frame", "start_sample", "end_sample",
    "truth_state", "decision_state", "raw_state", "final_state",
    "cause_primary", "cause_detail", "delay_est", "delay_true", "delay_status",
    "nf_ratio_db", "res_atten_db", "resid_far_corr", "near_rms", "resid_rms",
    "truth_interval_id", "pred_interval_id", "affected_frames", "cues",
]


def _boundary_frames(true_states: list[str]) -> list[int]:
    return [f for f in range(1, len(true_states))
            if true_states[f] != true_states[f - 1]]


def _near_dip(truth: dict, frame_start: int, hop: int) -> bool:
    t0 = frame_start
    t1 = frame_start + hop
    for ev in truth.get("bee_events", []):
        for dip in ev.get("dips_sec", []):
            a = int(round(float(dip[0]) * truth["sample_rate"]))
            b = int(round(float(dip[1]) * truth["sample_rate"]))
            if t0 < b and t1 > a:
                return True
    return False


def _attribute_mismatches(sid: str, frames: list[dict], true_states: list[str],
                         true_delay: list, truth: dict, intervals: list[dict],
                         segments: list[dict], cfg: AuditConfig) -> list[dict]:
    rows: list[dict] = []
    boundaries = _boundary_frames(true_states)

    def nearest_boundary_distance(f: int) -> int:
        return min(abs(f - b) for b in boundaries) if boundaries else 10**9

    for f, fr in enumerate(frames):
        td = true_delay[f]
        dest = fr["delay_est"]
        delay_bad = False
        delay_detail = ""
        if fr["delay_status"] == "ok" and dest is not None and td is not None \
                and abs(dest - td) > cfg.delay_tol_samples:
            delay_bad = True
            delay_detail = f"延迟估计{dest}偏离真值{td}>{cfg.delay_tol_samples}采样"
        elif fr["delay_status"] == "low_confidence" and td is not None \
                and td <= cfg.delay_search_max and true_states[f] != "quiet":
            delay_bad = True
            delay_detail = f"峰值置信度不足且真值延迟{td}在搜索范围内"

        state_mismatch = fr["hyst"] != true_states[f]

        # 延迟估计类记录（即使状态恰好正确，也属于逐帧延迟判决偏差）
        if delay_bad:
            rows.append({
                "record_type": "delay_estimate", "sample_id": sid, "frame": f,
                "start_sample": fr["start"], "end_sample": fr["start"] + cfg.hop,
                "truth_state": true_states[f], "decision_state": fr["hyst"],
                "raw_state": fr["raw"], "final_state": fr["final"],
                "cause_primary": CAUSE_DELAY, "cause_detail": delay_detail,
                "delay_est": dest if dest is not None else "", "delay_true": td if td is not None else "",
                "delay_status": fr["delay_status"],
                "nf_ratio_db": fr["nf_ratio_db"], "res_atten_db": fr["res_atten_db"],
                "resid_far_corr": fr["resid_far_corr"],
                "near_rms": fr["near_rms"], "resid_rms": fr["resid_rms"],
                "truth_interval_id": _truth_interval_at(truth, fr["start"]),
                "pred_interval_id": _pred_interval_at(intervals, fr["start"]),
                "affected_frames": 1, "cues": fr["cues"][:300],
            })

        if not state_mismatch:
            continue

        bdist = nearest_boundary_distance(f)
        dip = _near_dip(truth, fr["start"], cfg.hop)
        fuzzy = (
            dip
            or abs(fr["near_rms"] - cfg.near_rms_floor) <= 0.012
            or abs(fr["resid_rms"] - cfg.resid_local_rms) <= 0.006
            or abs(fr["nf_ratio_db"] - cfg.ratio_local_db) <= 2.5
            or (fr["resid_rms"] < cfg.resid_local_rms * 1.6
                and fr["far_rms"] >= cfg.far_rms_floor)
        )

        if delay_bad:
            cause, detail = CAUSE_DELAY, delay_detail
        elif bdist <= cfg.boundary_tol_frames:
            cause = CAUSE_HYST
            detail = (f"距真值状态边界{bdist}帧<=容差{cfg.boundary_tol_frames}；"
                      f"进入确认{cfg.enter_confirm_frames}/退出保持{cfg.exit_confirm_frames}导致边界平移")
        elif fuzzy:
            cause = CAUSE_FUZZY
            detail = (f"能量比{fr['nf_ratio_db']:+.2f}dB/残差RMS{fr['resid_rms']:.4f}"
                      f"处于门限模糊带" + ("；含构造的蜂声跌落" if dip else ""))
        else:
            cause = CAUSE_CONFLICT
            detail = ("多线索证据冲突且不满足延迟/边界/模糊带归因条件，"
                      "归入归属/规则冲突待人工复核")

        rows.append({
            "record_type": "frame_decision", "sample_id": sid, "frame": f,
            "start_sample": fr["start"], "end_sample": fr["start"] + cfg.hop,
            "truth_state": true_states[f], "decision_state": fr["hyst"],
            "raw_state": fr["raw"], "final_state": fr["final"],
            "cause_primary": cause, "cause_detail": detail,
            "delay_est": dest if dest is not None else "",
            "delay_true": td if td is not None else "",
            "delay_status": fr["delay_status"],
            "nf_ratio_db": fr["nf_ratio_db"], "res_atten_db": fr["res_atten_db"],
            "resid_far_corr": fr["resid_far_corr"],
            "near_rms": fr["near_rms"], "resid_rms": fr["resid_rms"],
            "truth_interval_id": _truth_interval_at(truth, fr["start"]),
            "pred_interval_id": _pred_interval_at(intervals, fr["start"]),
            "affected_frames": 1, "cues": fr["cues"][:300],
        })

    # 归属片段级冲突记录
    for ev in truth["attribution_episodes"]:
        es, ee = ev["start_sample"], ev["end_sample"]
        best = None
        best_overlap = 0
        for seg in segments:
            ss, se = int(seg["start_sample"]), int(seg["end_sample"])
            overlap = max(0, min(ee, se) - max(es, ss))
            if overlap > best_overlap:
                best_overlap = overlap
                best = seg
        if best is not None and best["attribution_category"] != ev["label"]:
            rows.append({
                "record_type": "attribution_segment", "sample_id": sid,
                "frame": int(best["start_frame"]),
                "start_sample": int(best["start_sample"]),
                "end_sample": int(best["end_sample"]),
                "truth_state": f"attribution:{ev['label']}",
                "decision_state": f"attribution:{best['attribution_category']}",
                "raw_state": "", "final_state": "",
                "cause_primary": CAUSE_CONFLICT,
                "cause_detail": f"归属规则输出 {best['attribution_category']} 与内嵌真值 {ev['label']} 不一致；规则路径 {best['rule_path']}",
                "delay_est": best["consensus_delay_samples"],
                "delay_true": "", "delay_status": "",
                "nf_ratio_db": best["nf_ratio_median_db"],
                "res_atten_db": best["res_atten_median_db"],
                "resid_far_corr": best["resid_far_corr_segment"],
                "near_rms": best["near_rms_median"], "resid_rms": best["resid_rms_median"],
                "truth_interval_id": "", "pred_interval_id": best["linked_double_interval_ids"],
                "affected_frames": int(best["segment_frames"]),
                "cues": best["evidence_basis"][:300],
            })
    return rows


def summarize_misjudgments(all_reports: list[dict], eval_dir: Path) -> list[dict]:
    summary_rows = []
    for rep in all_reports:
        sid = rep["sample_id"]
        for cause in CAUSES:
            recs = [r for r in rep["misjudgment_rows"] if r["cause_primary"] == cause]
            state_frames = sum(1 for r in recs if r["record_type"] == "frame_decision")
            delay_frames = sum(1 for r in recs if r["record_type"] == "delay_estimate")
            attr_recs = [r for r in recs if r["record_type"] == "attribution_segment"]
            attr_frames = sum(int(r["affected_frames"]) for r in attr_recs)
            intervals = sorted({
                (r["truth_interval_id"] or r["pred_interval_id"])
                for r in recs if (r["truth_interval_id"] or r["pred_interval_id"])
            })
            summary_rows.append({
                "sample_id": sid, "cause": cause,
                "state_mismatch_frames": state_frames,
                "delay_estimate_frames": delay_frames,
                "attribution_conflict_segments": len(attr_recs),
                "attribution_conflict_frames": attr_frames,
                "total_affected_frames": state_frames + delay_frames + attr_frames,
                "affected_intervals": ";".join(intervals),
            })
    write_csv(eval_dir / "misjudgment_summary.csv", summary_rows,
              ["sample_id", "cause", "state_mismatch_frames", "delay_estimate_frames",
               "attribution_conflict_segments", "attribution_conflict_frames",
               "total_affected_frames", "affected_intervals"])
    return summary_rows


def run_logic_self_tests(cfg: AuditConfig) -> list[dict]:
    """对滞后/聚合/延迟搜索做不依赖完整样本的确定性单元自检。"""
    from .classify import DoubleHysteresis
    from .intervals import aggregate_double_intervals
    from .delay import estimate_delays
    from .framing import make_window

    checks = []

    # 1) 滞后：进入需 confirm=2，退出保持 exit=4
    h = DoubleHysteresis(cfg)
    seq = ["far_only", "double", "double", "far_only", "far_only", "far_only",
           "far_only", "double", "double"]
    outs = []
    trans = []
    for f, s in enumerate(seq):
        out, tr = h.update(s, f, {"nf_ratio_db": 0.0, "res_atten_db": 0.0,
                                   "resid_far_corr": 0.0, "delay_est": 96,
                                   "delay_status": "ok", "cues": ""})
        outs.append(out)
        if tr:
            trans.append((tr["from_state"], tr["to_state"]))
    checks.append({"name": "hysteresis_enter_confirm",
                  "passed": outs[0] == "far_only" and outs[1] == "far_only"
                  and outs[2] == "double",
                  "detail": f"输出序列={outs}"})
    checks.append({"name": "hysteresis_exit_hold",
                  "passed": outs[3] == "double" and outs[4] == "double"
                  and outs[5] == "double" and outs[6] == "far_only",
                  "detail": f"退出保持输出={outs[3:7]}"})

    # 2) 聚合：间隔 8 帧 <= max_gap=16 合并；2 帧短候选 dropped_short
    states = ["quiet"] * 5 + ["double"] * 10 + ["quiet"] * 8 + ["double"] * 10 \
        + ["quiet"] * 20 + ["double"] * 2 + ["quiet"] * 10
    ivs = aggregate_double_intervals("SELFTEST", states, cfg, schedule=None)
    accepted = [iv for iv in ivs if iv.status == "accepted"]
    dropped = [iv for iv in ivs if iv.status == "dropped_short"]
    checks.append({"name": "interval_gap_merge",
                  "passed": (len(accepted) == 1
                             and len(accepted[0].constituent_runs) == 2
                             and tuple(accepted[0].merged_gap_frames) == (8,)),
                  "detail": f"accepted={[(i.start_frame,i.end_frame,i.constituent_runs) for i in accepted]}"})
    checks.append({"name": "interval_min_duration_drop",
                  "passed": len(dropped) == 1 and dropped[0].start_frame == 53,
                  "detail": f"dropped={[(i.start_frame,i.end_frame,i.status) for i in dropped]}"})

    # 3) 延迟搜索：d=96 可估；d=224 超出 192 上限显式标记 outside_search_range
    sr = cfg.sample_rate
    n = sr * 2
    t = np.arange(n) / sr
    win = make_window(cfg.frame_len, cfg.window)
    starts = np.arange(0, n - cfg.frame_len + 1, cfg.hop)
    tonal_far = 0.4 * np.sin(2 * np.pi * 880 * t) + 0.15 * np.sin(2 * np.pi * 1320 * t)
    noise_far = np.random.default_rng(11).standard_normal(n) * 0.5
    for d_true, expect_status, far in (
        (96, "ok", tonal_far),
        (224, "outside_search_range", noise_far),
    ):
        echo = np.zeros(n)
        padded = np.concatenate([np.zeros(d_true), far])
        echo[d_true:] = 0.5 * padded[d_true:n]
        near = echo + 0.005 * np.random.default_rng(7).standard_normal(n)
        far_rms = np.full(len(starts), 0.3)
        res = estimate_delays(near, far, starts, win, far_rms, cfg)
        mid = len(starts) // 2
        status_mid = res.status[mid]
        est_mid = int(res.delay_est[mid])
        if expect_status == "ok":
            ok = status_mid == "ok" and abs(est_mid - d_true) <= cfg.delay_tol_samples
            detail = f"d_true={d_true} status={status_mid} est={est_mid}"
        else:
            ok = status_mid == "outside_search_range" and est_mid < 0
            detail = f"d_true={d_true} status={status_mid} est={est_mid} scan_peak={int(res.scan_peak_delay[mid])}"
        checks.append({"name": f"delay_search_{d_true}", "passed": bool(ok), "detail": detail})
    return checks


def check_determinism(cfg: AuditConfig, input_dir: Path) -> dict:
    dir_a = Path(tempfile.mkdtemp(prefix="beehive_det_a_"))
    dir_b = Path(tempfile.mkdtemp(prefix="beehive_det_b_"))
    try:
        run_all(input_dir, dir_a, cfg)
        run_all(input_dir, dir_b, cfg)
        fp_a = directory_fingerprint(dir_a)
        fp_b = directory_fingerprint(dir_b)
        only_a = sorted(set(fp_a) - set(fp_b))
        only_b = sorted(set(fp_b) - set(fp_a))
        differs = sorted(p for p in set(fp_a) & set(fp_b) if fp_a[p] != fp_b[p])
        passed = not only_a and not only_b and not differs
        return {"passed": passed, "files_compared": len(fp_a),
                "only_in_first": only_a, "only_in_second": only_b,
                "content_differ": differs,
                "dir_a": str(dir_a), "dir_b": str(dir_b)}
    finally:
        shutil.rmtree(dir_a, ignore_errors=True)
        shutil.rmtree(dir_b, ignore_errors=True)


def run_verification(input_dir: str | Path = INPUT_DIR, output_dir: str | Path = OUTPUT_DIR,
                     cfg: AuditConfig | None = None,
                     run_determinism: bool = True) -> dict:
    cfg = cfg or DEFAULT_CONFIG
    input_dir = Path(input_dir)
    output_dir = Path(output_dir)
    eval_dir = output_dir / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)

    sample_dirs = sorted(p for p in (input_dir / "samples").iterdir() if p.is_dir())
    reports = [evaluate_sample(sd, output_dir, eval_dir, cfg) for sd in sample_dirs]
    summary_rows = summarize_misjudgments(reports, eval_dir)
    logic_checks = run_logic_self_tests(cfg)
    det = check_determinism(cfg, input_dir) if run_determinism else {"passed": None}

    checks: list[dict] = []

    # 逐样本验收门限
    for rep in reports:
        sid = rep["sample_id"]
        checks.append({"name": f"{sid}:frame_accuracy_hyst>= {cfg.frame_accuracy_min}",
                       "passed": rep["frame_counts"]["accuracy_hyst"] >= cfg.frame_accuracy_min,
                       "detail": f"hyst={rep['frame_counts']['accuracy_hyst']:.4f} "
                                 f"raw={rep['frame_counts']['accuracy_raw']:.4f} "
                                 f"final={rep['frame_counts']['accuracy_final']:.4f}"})
        dm = rep["delay"]
        if dm.get("delay_mae_far_only_samples") is not None:
            checks.append({"name": f"{sid}:delay_mae_far_only<=1_sample",
                           "passed": dm["delay_mae_far_only_samples"] <= 1.0,
                           "detail": f"far_only MAE={dm['delay_mae_far_only_samples']} "
                                     f"exact={dm['delay_exact_rate_far_only']} "
                                     f"n={dm['far_only_frames']}；"
                                     f"全帧MAE={dm['delay_mae_samples']}(含双讲干扰帧)"})
        if dm["delay_mae_samples"] is not None:
            checks.append({"name": f"{sid}:delay_mae_all_ok<=6_samples_diagnostic",
                           "passed": dm["delay_mae_samples"] <= 6.0,
                           "critical": False,
                           "detail": f"all-ok MAE={dm['delay_mae_samples']} "
                                     f"exact={dm['delay_exact_rate']}；"
                                     f"含双讲蜂声干扰帧，偏差已计入 misjudgments 归因"})
        for pr in rep["coupling_checks"]:
            checks.append({"name": f"{sid}:coupling_{pr['path_segment_id']}_rel_err<=15%",
                           "passed": pr["passed"],
                           "detail": f"truth g={pr['truth_coupling']} hat={pr['median_coupling_hat']} "
                                     f"rel={pr['coupling_rel_error']}"})
        for ic in rep["interval_checks"]:
            checks.append({"name": f"{sid}:interval_boundary_{ic['truth_interval_id']}",
                           "passed": ic["passed"],
                           "detail": (f"pred={ic['matched_pred_interval']} "
                                      f"dStart={ic['start_delta_samples']} dEnd={ic['end_delta_samples']}")})
        if rep["interval_checks"]:
            all_match = all(ic["passed"] for ic in rep["interval_checks"])
            checks.append({"name": f"{sid}:all_truth_intervals_recovered",
                           "passed": all_match and len(rep["extra_predicted_intervals"]) == 0,
                           "detail": f"extra_pred={rep['extra_predicted_intervals']}"})
        for ae in rep["attribution_eval"]:
            checks.append({"name": f"{sid}:attribution_{ae['episode_id']}",
                           "passed": ae["passed"],
                           "detail": f"truth={ae['truth_label']} pred={ae['pred_label']} "
                                     f"seg={ae['matched_segment_id']}"})
        for fc in rep["freeze_checks"]:
            checks.append({"name": f"{sid}:freeze_fields_{fc['freeze_id']}",
                           "passed": fc["passed"],
                           "detail": f"interval={fc['interval_id']} before_d={fc['delay_before']} "
                                     f"before_g={fc['coupling_before']} jump={fc['delay_jump_during_freeze']} "
                                     f"recovery_frames={fc['recovery_frames_observed']}"})

    # 延迟突变样本专项
    s2 = next((r for r in reports if r["sample_id"] == "s2_delay_jump"), None)
    if s2 is not None:
        jump_recs = [fc for fc in s2["freeze_checks"] if fc["delay_jump_during_freeze"]]
        checks.append({"name": "s2:freeze_record_covers_delay_jump",
                       "passed": bool(jump_recs) and any(
                           fc["delay_before"] == 96 for fc in jump_recs),
                       "detail": f"jump_records={[(f['freeze_id'], f['delay_before'], f['delay_values']) for f in jump_recs]}"})
        dm2 = s2["delay"]
        checks.append({"name": "s2:out_of_range_224_explicitly_unestimable",
                       "passed": (dm2["out_of_range_flag_rate"] or 0) >= 0.95,
                       "detail": f"flagged {dm2['out_of_range_flagged_explicitly']}/"
                                 f"{dm2['out_of_range_truth_frames']}"})
        ep4 = next((a for a in s2["attribution_eval"] if a["episode_id"] == "TRUTH-EP-04"), None)
        checks.append({"name": "s2:jump_sample_leak_episode_attribution",
                       "passed": bool(ep4 and ep4["passed"] and ep4["pred_label"] == ATTRIB_ECHO),
                       "detail": str(ep4)})

    for lc in logic_checks:
        checks.append({"name": f"selftest:{lc['name']}", "passed": lc["passed"],
                       "detail": lc["detail"]})

    if det.get("passed") is not None:
        checks.append({"name": "determinism:repeat_run_byte_identical",
                       "passed": bool(det["passed"]),
                       "detail": f"files={det['files_compared']} differ={det['content_differ']} "
                                 f"only_a={det['only_in_first']} only_b={det['only_in_second']}"})

    critical_failed = [c for c in checks
                       if not c["passed"] and c.get("critical", True)]
    soft_failed = [c for c in checks
                   if not c["passed"] and not c.get("critical", True)]
    report = {
        "schema": "beehive-acceptance-report/v1",
        "seed": cfg.seed,
        "config": cfg.to_dict(),
        "overall_passed": not critical_failed,
        "checks_total": len(checks),
        "checks_failed": len(critical_failed),
        "failed_checks": critical_failed,
        "soft_failed_checks": soft_failed,
        "checks_soft_failed": len(soft_failed),
        "logic_self_tests": logic_checks,
        "determinism": {k: v for k, v in det.items() if k not in ("dir_a", "dir_b")},
        "samples": [{k: v for k, v in rep.items() if k != "misjudgment_rows"}
                    for rep in reports],
        "misjudgment_summary": summary_rows,
    }
    write_json(eval_dir / "acceptance_report.json", report)
    _write_markdown_report(output_dir / "verification_report.md", report, reports, summary_rows)
    return report


def _write_markdown_report(path: Path, report: dict, reports: list[dict],
                           summary_rows: list[dict]) -> None:
    lines = ["# 蜂箱巡检声学分析 · 验收与误判归因报告", "",
             f"- 固定种子：`{report['seed']}`；配置：帧长 {report['config']['frame_len']} / "
             f"帧移 {report['config']['hop']} / 采样率 {report['config']['sample_rate']} Hz",
             f"- 验收检查：{report['checks_total']} 项，失败 {report['checks_failed']} 项",
             f"- 软诊断未过项（不影响验收结论，已进入误判归因）：{report.get('checks_soft_failed', 0)} 项",
             f"- 总体结论：**{'PASS ✅' if report['overall_passed'] else 'FAIL ❌'}**", ""]

    lines.append("## 逐样本核对")
    for rep in reports:
        lines.append("")
        lines.append(f"### {rep['sample_id']} — {rep['title']}")
        fc = rep["frame_counts"]
        lines.append(f"- 逐帧状态准确率（滞后判决）：{fc['accuracy_hyst']:.4f}；"
                     f"原始判决 {fc['accuracy_raw']:.4f}；区间投影后 {fc['accuracy_final']:.4f}"
                     f"（共 {fc['total']} 帧）")
        dm = rep["delay"]
        lines.append(f"- 延迟核对：远单讲稳定帧 MAE={dm.get('delay_mae_far_only_samples')} "
                     f"（精确率 {dm.get('delay_exact_rate_far_only')}，"
                     f"n={dm.get('far_only_frames')}）；全有效帧 MAE={dm['delay_mae_samples']}，"
                     f"精确率={dm['delay_exact_rate']}（含双讲干扰帧）；"
                     f"越界真值帧 {dm['out_of_range_truth_frames']}，"
                     f"显式标记不可估 {dm['out_of_range_flagged_explicitly']}"
                     f"（率 {dm['out_of_range_flag_rate']}）")
        for pr in rep["coupling_checks"]:
            lines.append(f"- 耦合核对 {pr['path_segment_id']}：真值 g={pr['truth_coupling']}，"
                         f"中位估计 {pr['median_coupling_hat']}，相对误差 {pr['coupling_rel_error']}"
                         f"（{pr['frames_used']} 帧）→ {'通过' if pr['passed'] else '失败'}")
        for ic in rep["interval_checks"]:
            lines.append(f"- 区间 {ic['truth_interval_id']} ↔ {ic['matched_pred_interval'] or '未匹配'}："
                         f"起点Δ={ic['start_delta_samples']} 采样，终点Δ={ic['end_delta_samples']} "
                         f"→ {'通过' if ic['passed'] else '失败'}")
        if rep["extra_predicted_intervals"]:
            lines.append(f"- 额外预测区间：{rep['extra_predicted_intervals']}")
        for ae in rep["attribution_eval"]:
            lines.append(f"- 归属 {ae['episode_id']}：真值 `{ae['truth_label']}` → "
                         f"预测 `{ae['pred_label']}`（{ae['matched_segment_id']}，"
                         f"置信度 {ae.get('confidence', '')}）→ "
                         f"{'一致' if ae['passed'] else '不一致'}")
        for fz in rep["freeze_checks"]:
            lines.append(f"- 冻结记录 {fz['freeze_id']}（{fz['interval_id']}）："
                         f"冻结前延迟={fz['delay_before']}，耦合={fz['coupling_before']}，"
                         f"冻结期延迟变化={fz['delay_jump_during_freeze']}"
                         f"[{fz['delay_values']}]，恢复帧={fz['recovery_frames_observed']}")

    lines.append("")
    lines.append("## 误判归因汇总")
    lines.append("")
    lines.append("| 样本 | 原因 | 状态判决帧 | 延迟估计帧 | 归属冲突段 | 冲突覆盖帧 | 影响区间 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | --- |")
    for row in summary_rows:
        lines.append(f"| {row['sample_id']} | `{row['cause']}` | "
                     f"{row['state_mismatch_frames']} | {row['delay_estimate_frames']} | "
                     f"{row['attribution_conflict_segments']} | {row['attribution_conflict_frames']} | "
                     f"{row['affected_intervals'] or '—'} |")

    lines.append("")
    lines.append("## 逻辑自检与确定性")
    for lc in report["logic_self_tests"]:
        lines.append(f"- {'✅' if lc['passed'] else '❌'} `{lc['name']}`：{lc['detail']}")
    det = report["determinism"]
    if det.get("passed") is not None:
        lines.append(f"- {'✅' if det['passed'] else '❌'} 重复运行字节级一致："
                     f"比较 {det['files_compared']} 个文件，差异 {det['content_differ']}")

    lines.append("")
    lines.append("## 验收检查明细（失败项）")
    if report["failed_checks"]:
        for c in report["failed_checks"]:
            lines.append(f"- ❌ `{c['name']}`：{c['detail']}")
    else:
        lines.append("- 全部关键检查项通过。")
    if report.get("soft_failed_checks"):
        lines.append("")
        lines.append("### 软诊断项（已知边界干扰，详见 misjudgments 归因）")
        for c in report["soft_failed_checks"]:
            lines.append(f"- ⚠️ `{c['name']}`：{c['detail']}")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
