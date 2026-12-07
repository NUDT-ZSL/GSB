"""单样本分析编排与全量运行入口。

两趟离线处理（确定性、无循环依赖）：
1. tracking_pass：延迟对齐 + NLMS 持续跟踪回声路径，计算逐帧残差/相关/能量特征，
   经多线索判决与双向滞后得到状态序列，再聚合双讲区间。
2. freeze_replay：按聚合后的正式双讲区间回放同一 NLMS 模型，区间内冻结系数、
   区间后以受控小步长恢复，产出路径保持记录（冻结前后延迟/耦合/系数快照/恢复）。
"""
from __future__ import annotations

import platform
import sys
from pathlib import Path

import numpy as np

from . import __version__
from .adaptive import (
    MODE_FROZEN,
    MODE_NORMAL,
    MODE_RECOVERY,
    NLMSPathModel,
    build_far_padding,
)
from .attribution import attribute_segments
from .classify import DoubleHysteresis, classify_raw
from .config import DEFAULT_CONFIG, INPUT_DIR, OUTPUT_DIR, AuditConfig
from .delay import DelayResult, estimate_delays
from .framing import gather_frames, make_window, normalized_rms, window_energy
from .intervals import aggregate_double_intervals, final_state_sequence
from .io_utils import (
    clear_dir,
    directory_fingerprint,
    read_json,
    read_wav,
    sha256_file,
    write_csv,
    write_json,
)
from .review import build_checklist_rows, write_review_outputs
from .schedule import load_schedule

FRAME_FIELDS = [
    "sample_id", "frame", "frame_start_sample", "block_end_sample",
    "delay_est_samples", "delay_status", "delay_confidence", "delay_prominence",
    "delay_scan_peak_samples", "delay_scan_peak_confidence",
    "energy_near_windowed", "energy_far_windowed", "energy_res_windowed",
    "near_rms", "far_rms", "resid_rms", "far_align_rms", "modeled_echo_rms",
    "nf_ratio_db", "res_atten_db", "resid_far_corr", "near_far_corr",
    "resid_far_corr_aligned", "coupling_hat", "filter_norm", "align_delay_samples",
    "alignment_held", "adapt_mode", "step_mu", "recovery_remaining",
    "raw_state", "hyst_state", "final_state", "state_transition", "cues",
]

TRANSITION_FIELDS = [
    "sample_id", "frame", "start_sample", "from_state", "to_state",
    "nf_ratio_db", "res_atten_db", "resid_far_corr",
    "delay_est_samples", "delay_status", "cues",
]

FREEZE_FIELDS = [
    "sample_id", "freeze_id", "interval_id", "start_frame", "end_frame",
    "start_sample", "end_sample", "duration_samples", "duration_sec", "frame_count",
    "delay_before_freeze_samples", "delay_before_source",
    "delay_at_freeze_onset_samples", "coupling_before_freeze", "coeff_norm_before",
    "coeff_norm_after", "coupling_after_recovery",
    "delay_values_during_freeze", "delay_jump_during_freeze",
    "recovery_frames_observed", "recovery_start_sample", "recovery_end_sample",
    "recovery_step_factor", "notes",
]

ATTRIB_FIELDS = [
    "sample_id", "segment_id", "start_frame", "end_frame", "start_sample",
    "end_sample", "duration_samples", "duration_sec", "segment_frames",
    "dominant_state", "state_purity", "near_fraction", "far_fraction",
    "double_fraction", "near_rms_median", "far_rms_median", "resid_rms_median",
    "nf_ratio_median_db", "res_atten_median_db",
    "resid_far_corr_frame_median", "resid_far_corr_segment",
    "near_far_corr_segment", "consensus_delay_samples", "delay_consistency",
    "delay_valid_fraction", "attribution_category", "confidence",
    "suggested_action", "review_priority", "rule_path", "evidence_basis",
    "inspection_ids", "inspection_times_sec", "linked_double_interval_ids",
]


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.sqrt(np.sum(a * a) * np.sum(b * b))) + 1e-12
    return float(np.sum(a * b) / denom)


def _r6(value: float) -> float:
    return round(float(value), 6)


def _frame_feature_bundle(near: np.ndarray, far: np.ndarray, starts: np.ndarray,
                           window: np.ndarray, cfg: AuditConfig):
    near_mat = gather_frames(near, starts, cfg.frame_len)
    far_mat = gather_frames(far, starts, cfg.frame_len)
    near_win_mat = near_mat * window[None, :]
    far_win_mat = far_mat * window[None, :]
    e_near = window_energy(near_win_mat)
    e_far = window_energy(far_win_mat)
    near_rms = normalized_rms(e_near, window)
    far_rms = normalized_rms(e_far, window)
    return near_mat, far_mat, near_win_mat, far_win_mat, e_near, e_far, near_rms, far_rms


def tracking_pass(sample_id: str, near: np.ndarray, far: np.ndarray,
                  starts: np.ndarray, window: np.ndarray, cfg: AuditConfig,
                  delay_result: DelayResult):
    """第一趟：持续跟踪 NLMS + 逐帧特征 + 原始判决 + 双向滞后。"""
    n_samples = near.shape[0]
    n_frames = starts.shape[0]
    (near_mat, _far_mat, near_win_mat, _far_win_mat,
     e_near, e_far, near_rms, far_rms) = _frame_feature_bundle(
        near, far, starts, window, cfg)

    model = NLMSPathModel(cfg)
    far_pad = build_far_padding(far, cfg)
    hysteresis = DoubleHysteresis(cfg)
    residual_full = np.zeros(n_samples, dtype=np.float64)
    win_energy_sum = float(np.sum(window * window))

    frame_records: list[dict] = []
    transition_rows: list[dict] = []
    hyst_states: list[str] = []

    for f in range(n_frames):
        s = int(starts[f])
        d_est = int(delay_result.delay_est[f])
        d_status = delay_result.status[f]
        d_align, alignment_held = model.align_delay(d_est if d_est >= 0 else -1, d_status)

        x_matrix = model.regressor_matrix(far_pad, s, d_align, cfg.frame_len)
        near_seg = near_mat[f]
        residual, e_win, y_win = model.residual_window(near_seg, x_matrix, window)

        e_res = float(np.sum(e_win * e_win))
        far_align_w = x_matrix[:, 0] * window
        e_far_align = float(np.sum(far_align_w * far_align_w))
        e_echo = float(np.sum(y_win * y_win))
        resid_rms = float(np.sqrt(max(e_res, 0.0) / win_energy_sum))
        far_align_rms = float(np.sqrt(max(e_far_align, 0.0) / win_energy_sum))
        modeled_echo_rms = float(np.sqrt(max(e_echo, 0.0) / win_energy_sum))

        e_near_f = float(e_near[f])
        e_far_f = float(e_far[f])
        nf_ratio_db = 10.0 * np.log10((e_near_f + 1e-12) / (e_far_f + 1e-12))
        res_atten_db = 10.0 * np.log10((e_near_f + 1e-12) / (e_res + 1e-12))

        d_scan = int(delay_result.scan_peak_delay[f])
        scan_ref = model.regressor_matrix(far_pad, s, d_scan, cfg.frame_len)[:, 0]
        far_scan_w = scan_ref * window
        resid_far_corr = _cosine(e_win, far_scan_w)
        resid_far_corr_aligned = _cosine(e_win, far_align_w)
        near_far_corr = _cosine(near_win_mat[f], far_align_w)

        features = {
            "far_rms": float(far_rms[f]),
            "near_rms": float(near_rms[f]),
            "resid_rms": resid_rms,
            "nf_ratio_db": float(nf_ratio_db),
            "res_atten_db": float(res_atten_db),
            "resid_far_corr": resid_far_corr,
            "delay_status": d_status,
        }
        raw = classify_raw(features, cfg)
        evidence = {
            "nf_ratio_db": round(float(nf_ratio_db), 3),
            "res_atten_db": round(float(res_atten_db), 3),
            "resid_far_corr": round(float(resid_far_corr), 3),
            "delay_est": (d_est if d_est >= 0 else None),
            "delay_status": d_status,
            "cues": "; ".join(raw.cues),
        }
        hyst_state, transition = hysteresis.update(raw.state, f, evidence)
        hyst_states.append(hyst_state)
        if transition is not None:
            transition_rows.append({
                "sample_id": sample_id,
                "frame": f,
                "start_sample": s,
                "from_state": transition["from_state"],
                "to_state": transition["to_state"],
                "nf_ratio_db": transition["nf_ratio_db"],
                "res_atten_db": transition["res_atten_db"],
                "resid_far_corr": transition["resid_far_corr"],
                "delay_est_samples": transition["delay_est"],
                "delay_status": transition["delay_status"],
                "cues": transition["cues"],
            })

        # 跟踪趟：系数持续以固定步长更新（不冻结），保证回声模型收敛。
        model.adapt_block(near_seg, x_matrix, cfg.hop, cfg.nlms_mu)
        block_end = min(n_samples, s + cfg.hop)
        residual_full[s:block_end] = residual[:block_end - s]
        g_hat, h_norm = model.coupling_estimate()

        frame_records.append({
            "sample_id": sample_id,
            "frame": f,
            "frame_start_sample": s,
            "block_end_sample": block_end,
            "delay_est_samples": (d_est if d_est >= 0 else None),
            "delay_status": d_status,
            "delay_confidence": _r6(delay_result.confidence[f]),
            "delay_prominence": _r6(delay_result.prominence[f]),
            "delay_scan_peak_samples": d_scan,
            "delay_scan_peak_confidence": _r6(delay_result.scan_peak_conf[f]),
            "energy_near_windowed": _r6(e_near_f),
            "energy_far_windowed": _r6(e_far_f),
            "energy_res_windowed": _r6(e_res),
            "near_rms": _r6(near_rms[f]),
            "far_rms": _r6(far_rms[f]),
            "resid_rms": _r6(resid_rms),
            "far_align_rms": _r6(far_align_rms),
            "modeled_echo_rms": _r6(modeled_echo_rms),
            "nf_ratio_db": _r6(nf_ratio_db),
            "res_atten_db": _r6(res_atten_db),
            "resid_far_corr": _r6(resid_far_corr),
            "near_far_corr": _r6(near_far_corr),
            "resid_far_corr_aligned": _r6(resid_far_corr_aligned),
            "coupling_hat": _r6(g_hat),
            "filter_norm": _r6(h_norm),
            "align_delay_samples": d_align,
            "alignment_held": bool(alignment_held),
            "adapt_mode": MODE_NORMAL,
            "step_mu": _r6(cfg.nlms_mu),
            "recovery_remaining": 0,
            "raw_state": raw.state,
            "hyst_state": hyst_state,
            "final_state": hyst_state,
            "state_transition": (f"{transition['from_state']}->{transition['to_state']}"
                                 if transition is not None else ""),
            "cues": "; ".join(raw.cues),
        })

    return frame_records, transition_rows, residual_full, hyst_states


def freeze_replay(sample_id: str, near: np.ndarray, far: np.ndarray,
                  starts: np.ndarray, window: np.ndarray, cfg: AuditConfig,
                  delay_result: DelayResult, intervals: list) -> tuple[list[str], dict]:
    """第二趟：按正式双讲区间冻结系数，区间后受控恢复；返回逐帧模式与区间快照。"""
    n_frames = starts.shape[0]
    near_mat = gather_frames(near, starts, cfg.frame_len)
    model = NLMSPathModel(cfg)
    far_pad = build_far_padding(far, cfg)

    frame_to_interval: dict[int, object] = {}
    for iv in intervals:
        if iv.status != "accepted":
            continue
        for f in range(iv.start_frame, iv.end_frame + 1):
            frame_to_interval[f] = iv

    modes: list[str] = []
    snapshots: dict[str, dict] = {}
    recovery_left = 0
    prev_frozen = False

    for f in range(n_frames):
        s = int(starts[f])
        d_est = int(delay_result.delay_est[f])
        d_status = delay_result.status[f]
        d_align, _held = model.align_delay(d_est if d_est >= 0 else -1, d_status)
        x_matrix = model.regressor_matrix(far_pad, s, d_align, cfg.frame_len)
        near_seg = near_mat[f]
        iv = frame_to_interval.get(f)

        if iv is not None:
            recovery_left = 0
            prev_frozen = True
            modes.append(MODE_FROZEN)
            cap = snapshots.setdefault(iv.interval_id, {
                "interval": iv, "start_frame": f, "end_frame": f,
                "h_before": model.coefficient_snapshot(),
                "coupling_before": model.coupling_estimate()[0],
                "norm_before": model.coupling_estimate()[1],
                "delay_at_onset": d_est if d_est >= 0 else None,
                "align_at_onset": d_align, "delays": [], "scan_peaks": [],
                "recovery_frames": 0, "recovery_start_frame": None,
            })
            cap["end_frame"] = f
            cap["delays"].append(d_est if d_est >= 0 else None)
            cap["scan_peaks"].append(int(delay_result.scan_peak_delay[f]))
            continue

        if prev_frozen:
            recovery_left = cfg.recovery_frames
            prev_frozen = False
        if recovery_left > 0:
            mode = MODE_RECOVERY
            mu = cfg.nlms_mu * cfg.recovery_mu_factor
            recovery_left -= 1
        else:
            mode = MODE_NORMAL
            mu = cfg.nlms_mu
        modes.append(mode)
        model.adapt_block(near_seg, x_matrix, cfg.hop, mu)

    for cap in snapshots.values():
        cap["h_after_freeze"] = cap["h_before"]  # 冻结期间系数不变
        cap["norm_after_freeze"] = cap["norm_before"]
        # 恢复结束后的系数（模型已继续更新；用当前 h 近似，记录恢复后增益）
        cap["coupling_after_recovery"] = model.coupling_estimate()[0]
        cap["h_final"] = model.coefficient_snapshot()
    return modes, snapshots


def build_freeze_records(sample_id: str, frame_records: list[dict],
                         delay_result: DelayResult, modes: list[str],
                         snapshots: dict, intervals: list,
                         cfg: AuditConfig) -> tuple[list[dict], list[dict]]:
    rows: list[dict] = []
    jsons: list[dict] = []
    for idx, iv in enumerate([i for i in intervals if i.status == "accepted"], start=1):
        cap = snapshots[iv.interval_id]
        a, b = iv.start_frame, iv.end_frame
        start_sample, end_sample = iv.start_sample, iv.end_sample

        prev = frame_records[a - 1] if a > 0 else None
        if prev is not None and prev["delay_est_samples"] is not None:
            delay_before = prev["delay_est_samples"]
            delay_before_source = "previous_frame_delay_estimate"
        elif prev is not None:
            delay_before = prev["align_delay_samples"]
            delay_before_source = "held_alignment_delay"
        else:
            delay_before = cap["align_at_onset"]
            delay_before_source = "onset_alignment"

        # 冻结期路径变化以宽扫描峰轨迹做稳健判定：把冻结区间按时间四等分，
        # 取每个四分位的延迟中位数（双讲蜂声干扰只产生零散离群峰，
        # 块中位数稳定反映真实路径）；比较首/尾四分位即可识别冻结期间的
        # 延迟突变。逐帧原始估计与扫描轨迹完整保存在 JSON 快照中。
        scan_during = [int(d) for d in cap["scan_peaks"] if d is not None and int(d) >= 0]
        if scan_during:
            quarters = [scan_during[q * len(scan_during) // 4:(q + 1) * len(scan_during) // 4]
                        for q in range(4)]
            q_med = [int(round(float(np.median(q)))) if q else None for q in quarters]
            d_first, d_last = q_med[0], q_med[3]
            jump = (d_first is not None and d_last is not None
                    and abs(d_last - d_first) >= cfg.freeze_jump_min_samples)
            delay_summary = ";".join(f"Q{i + 1}_median={v}" for i, v in enumerate(q_med)) \
                + f";n={len(scan_during)}"
            distinct_delays = sorted(set(scan_during))
        else:
            d_first = d_last = None
            jump = False
            delay_summary = "no_scan_peak"
            distinct_delays = []

        rec_frames = 0
        g = b + 1
        while g < len(modes) and modes[g] == MODE_RECOVERY:
            rec_frames += 1
            g += 1
        rec_start = (b + 1) * cfg.hop if rec_frames else None
        rec_end = g * cfg.hop if rec_frames else None

        notes = ["coefficients_frozen_for_aggregated_double_interval"]
        if jump:
            notes.append(f"path_delay_change_during_freeze:Q1={d_first}->Q4={d_last}samples")
        if rec_frames:
            notes.append(f"controlled_recovery_{rec_frames}_frames_mu_x{cfg.recovery_mu_factor}")

        freeze_id = f"FZ-{sample_id}-{idx:02d}"
        row = {
            "sample_id": sample_id,
            "freeze_id": freeze_id,
            "interval_id": iv.interval_id,
            "start_frame": a,
            "end_frame": b,
            "start_sample": start_sample,
            "end_sample": end_sample,
            "duration_samples": iv.duration_samples,
            "duration_sec": round(iv.duration_samples / cfg.sample_rate, 4),
            "frame_count": b - a + 1,
            "delay_before_freeze_samples": delay_before,
            "delay_before_source": delay_before_source,
            "delay_at_freeze_onset_samples": (cap["delay_at_onset"]
                                              if cap["delay_at_onset"] is not None
                                              else cap["align_at_onset"]),
            "coupling_before_freeze": round(float(cap["coupling_before"]), 6),
            "coeff_norm_before": round(float(cap["norm_before"]), 6),
            "coeff_norm_after": round(float(cap["norm_after_freeze"]), 6),
            "coupling_after_recovery": round(float(cap["coupling_after_recovery"]), 6),
            "delay_values_during_freeze": delay_summary,
            "delay_jump_during_freeze": bool(jump),
            "recovery_frames_observed": rec_frames,
            "recovery_start_sample": rec_start,
            "recovery_end_sample": rec_end,
            "recovery_step_factor": cfg.recovery_mu_factor,
            "notes": " | ".join(notes),
        }
        rows.append(row)
        jsons.append({**row,
                       "coefficient_snapshot_before": cap["h_before"],
                       "coefficient_snapshot_after_freeze": cap["h_after_freeze"],
                       "coefficient_snapshot_after_recovery_run": cap["h_final"],
                       "delay_est_trace": cap["delays"],
                       "scan_peak_trace": cap["scan_peaks"]})
    return rows, jsons


def analyze_sample(sample_dir: Path, out_dir: Path, cfg: AuditConfig,
                  schedule: list[dict]) -> dict:
    sample_id = sample_dir.name
    truth = read_json(sample_dir / "truth.json")
    sr_near, near = read_wav(sample_dir / "near.wav")
    sr_far, far = read_wav(sample_dir / "far.wav")
    if sr_near != cfg.sample_rate or sr_far != cfg.sample_rate:
        raise ValueError(f"{sample_id}: 采样率不一致 near={sr_near} far={sr_far}")
    if near.shape[0] != far.shape[0]:
        raise ValueError(f"{sample_id}: 近远端长度不一致")
    n_samples = near.shape[0]

    for sub in ("frames", "transitions", "intervals", "freeze", "attribution"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)

    window = make_window(cfg.frame_len, cfg.window)
    starts = np.arange(0, n_samples - cfg.frame_len + 1, cfg.hop, dtype=np.int64)

    _near_mat, _far_mat, _nw, _fw, e_near, e_far, near_rms, far_rms = \
        _frame_feature_bundle(near, far, starts, window, cfg)
    delay_result = estimate_delays(near, far, starts, window, far_rms, cfg)

    frame_records, transition_rows, residual_full, hyst_states = tracking_pass(
        sample_id, near, far, starts, window, cfg, delay_result)

    intervals = aggregate_double_intervals(sample_id, hyst_states, cfg, schedule)
    final_states = final_state_sequence(hyst_states, intervals)
    for record, final_state in zip(frame_records, final_states):
        record["final_state"] = final_state

    replay_modes, snapshots = freeze_replay(
        sample_id, near, far, starts, window, cfg, delay_result, intervals)
    freeze_rows, freeze_json = build_freeze_records(
        sample_id, frame_records, delay_result, replay_modes, snapshots, intervals, cfg)

    segments = attribute_segments(sample_id, frame_records, near, far,
                                  residual_full, cfg, schedule, intervals)

    write_csv(out_dir / "frames" / f"{sample_id}_frames.csv", frame_records, FRAME_FIELDS)
    write_csv(out_dir / "transitions" / f"{sample_id}_state_transitions.csv",
              transition_rows, TRANSITION_FIELDS)
    interval_rows = [iv.to_row() for iv in intervals]
    interval_fields = list(interval_rows[0].keys()) if interval_rows else [
        "sample_id", "interval_id", "start_frame", "end_frame", "start_sample",
        "end_sample", "duration_samples", "duration_sec", "frame_count",
        "constituent_hyst_runs", "merged_gap_frames", "min_duration_frames",
        "aggregation_basis", "inspection_ids", "inspection_times_sec",
        "inspection_count", "status"]
    write_csv(out_dir / "intervals" / f"{sample_id}_double_intervals.csv",
              interval_rows, interval_fields)
    write_json(out_dir / "intervals" / f"{sample_id}_double_intervals.json",
               {"sample_id": sample_id, "config": cfg.to_dict(), "intervals": interval_rows})
    write_csv(out_dir / "freeze" / f"{sample_id}_freeze_records.csv",
              freeze_rows, FREEZE_FIELDS)
    write_json(out_dir / "freeze" / f"{sample_id}_freeze_records.json",
               {"sample_id": sample_id, "config": cfg.to_dict(),
                "freeze_records": freeze_json})
    write_csv(out_dir / "attribution" / f"{sample_id}_attribution_segments.csv",
              segments, ATTRIB_FIELDS)
    for category, filename in (
        ("hive_activity", f"{sample_id}_box_activity.csv"),
        ("external_echo_leak", f"{sample_id}_echo_leak.csv"),
        ("uncertain", f"{sample_id}_uncertain.csv"),
    ):
        subset = [s for s in segments if s["attribution_category"] == category]
        write_csv(out_dir / "attribution" / filename, subset, ATTRIB_FIELDS)

    state_counts = {s: hyst_states.count(s)
                    for s in ("near_only", "far_only", "double", "quiet")}
    return {
        "sample_id": sample_id,
        "title": truth.get("title", ""),
        "n_frames": len(starts),
        "n_samples": n_samples,
        "state_counts_hyst": state_counts,
        "intervals": interval_rows,
        "freeze_rows": freeze_rows,
        "freeze_json": freeze_json,
        "segments": segments,
        "transitions": transition_rows,
        "frame_csv": str(out_dir / "frames" / f"{sample_id}_frames.csv"),
    }


def run_all(input_dir: str | Path = INPUT_DIR, output_dir: str | Path = OUTPUT_DIR,
            cfg: AuditConfig | None = None) -> dict:
    cfg = cfg or DEFAULT_CONFIG
    input_dir = Path(input_dir)
    output_dir = clear_dir(output_dir)
    schedule = load_schedule(input_dir)

    samples_root = input_dir / "samples"
    sample_dirs = sorted(p for p in samples_root.iterdir() if p.is_dir()
                         and (p / "truth.json").exists())
    if not sample_dirs:
        raise FileNotFoundError(f"未在 {samples_root} 找到样本，请先运行 01_generate_inputs.py")

    summaries = []
    all_segments: list[dict] = []
    for sample_dir in sample_dirs:
        result = analyze_sample(sample_dir, output_dir, cfg, schedule)
        all_segments.extend(result["segments"])
        summaries.append({
            "sample_id": result["sample_id"],
            "title": result["title"],
            "n_frames": result["n_frames"],
            "state_counts_hyst": result["state_counts_hyst"],
            "accepted_intervals": [iv["interval_id"] for iv in result["intervals"]
                                  if iv["status"] == "accepted"],
            "dropped_short_candidates": [iv["interval_id"] for iv in result["intervals"]
                                         if iv["status"] == "dropped_short"],
            "freeze_episodes": [f["freeze_id"] for f in result["freeze_rows"]],
            "attribution_counts": {
                cat: sum(1 for s in result["segments"] if s["attribution_category"] == cat)
                for cat in ("hive_activity", "external_echo_leak", "uncertain")
            },
        })

    checklist_rows = build_checklist_rows(all_segments)
    review_info = write_review_outputs(output_dir, checklist_rows, schedule, cfg.to_dict())
    review_info = {
        key: (str(Path(value).relative_to(output_dir))
              if isinstance(value, str) and Path(value).is_absolute()
              and Path(value).exists() else value)
        for key, value in review_info.items()
    }

    input_hashes = {}
    for path in sorted(input_dir.rglob("*")):
        if path.is_file() and path.name != "input_manifest.json":
            input_hashes[str(path.relative_to(input_dir))] = sha256_file(path)

    manifest = {
        "schema": "beehive-run-manifest/v1",
        "package_version": __version__,
        "seed": cfg.seed,
        "config": cfg.to_dict(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "numpy": np.__version__,
        },
        "input_files_sha256": input_hashes,
        "samples": summaries,
        "review": review_info,
        "output_files_sha256": directory_fingerprint(output_dir),
    }
    write_json(output_dir / "run_manifest.json", manifest)
    return manifest
