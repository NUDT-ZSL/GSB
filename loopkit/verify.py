"""验收检查：注入标记/正弦真值/相位/淡化权重/增益限幅/残差归因/增量一致性。"""
from __future__ import annotations

import copy
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import detect_joint_phase, section_beat_seconds, target_beat_samples
from .assembly import shift_fragment
from .assembly import build_ring
from .config_util import load_config, resolve_path
from .pcmio import read_f32_raw, read_int16_pcm, read_wav
from .pipeline import TRACK_IDS, run_pipeline
from .residual import CAUSE_FADE, CAUSE_PHASE, CAUSE_CLIP, scan_residuals
from .windows import raised_cosine_crossfade, fade_length_samples


def _load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_acceptance(root: str | Path | None = None, config_path: str | Path = "config.json") -> dict:
    cfg = load_config(root, config_path)
    root_path = Path(cfg["_root"])
    tol = cfg["tolerances"]
    sr = int(cfg["sample_rate"])
    beat_samples = target_beat_samples(cfg)
    out_dir = resolve_path(cfg, cfg["paths"]["output_dir"])
    markers = _load_json(resolve_path(cfg, cfg["paths"]["injected_markers"]))
    report: dict[str, Any] = {"passed": True, "checks": [], "summary": {}}

    def check(name: str, ok: bool, detail: str = "", data: Any = None) -> None:
        report["checks"].append({"name": name, "passed": bool(ok), "detail": detail, "data": data})
        if not ok:
            report["passed"] = False

    # ---- A0. 必备文件 ----
    required = [
        root_path / "main.py",
        root_path / "config.json",
        resolve_path(cfg, cfg["paths"]["drums_pcm"]),
        resolve_path(cfg, cfg["paths"]["bass_pcm"]),
        resolve_path(cfg, cfg["paths"]["keys_pcm"]),
        resolve_path(cfg, cfg["paths"]["sine_pcm"]),
        out_dir / "tables" / "section_remap.json",
        out_dir / "tables" / "phase_correction.json",
        out_dir / "tables" / "gains.json",
        out_dir / "tables" / "residual_list.json",
    ]
    missing = [str(p.relative_to(root_path)) for p in required if not p.exists()]
    check("必备文件齐全", not missing, "缺失: " + ", ".join(missing) if missing else "样本/配置/产物均存在")
    if missing:
        report["passed"] = False
        report["report_path"] = str(out_dir / "acceptance_report.json")
        (out_dir / "acceptance_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return report

    remap = _load_json(out_dir / "tables" / "section_remap.json")
    phase_tbl = _load_json(out_dir / "tables" / "phase_correction.json")
    gains_tbl = _load_json(out_dir / "tables" / "gains.json")
    residual_tbl = _load_json(out_dir / "tables" / "residual_list.json")
    inj_by_id = {s["id"]: s for s in markers["sections"]}
    remap_by_id = {s["id"]: s for s in remap["sections"]}

    # ---- A1. 拍长估计与注入标记一致 ----
    beat_results = []
    beat_ok = True
    for sec in cfg["sections"]:
        est = section_beat_seconds(sec, sr)
        inj = float(inj_by_id[sec["id"]]["beat_seconds"])
        err = abs(est - inj) / inj
        reported = float(remap_by_id[sec["id"]]["estimated_beat_seconds"])
        reported_err = float(remap_by_id[sec["id"]]["beat_error_rel"])
        ok = err <= float(tol["beat_estimate_rel"]) and abs(reported - est) < 1e-12 and reported_err <= float(tol["beat_estimate_rel"])
        beat_ok = beat_ok and ok
        beat_results.append(
            {"section": sec["id"], "estimated_beat_seconds": est, "injected_beat_seconds": inj, "rel_error": err, "passed": ok}
        )
    check("逐段拍长估计与注入拍速标记一致", beat_ok, f"容差 {tol['beat_estimate_rel']}", beat_results)

    # 切分边界与注入段落一致
    boundary_ok = all(
        int(inj_by_id[s["id"]]["start_sample"]) == int(s["start_sample"])
        and int(inj_by_id[s["id"]]["end_sample"]) == int(s["end_sample"])
        for s in cfg["sections"]
    )
    check("段落切分边界与注入标记一致", boundary_ok)

    # ---- A2. 正弦段伸缩后基频保持 ----
    sine_stretched_path = out_dir / "stretched" / "sine_check_stretched.pcm"
    sine_y = read_int16_pcm(sine_stretched_path)
    from .phase_vocoder import estimate_f0

    sine_freq = float(cfg["sine_check"]["frequency_hz"])
    f0_out = estimate_f0(sine_y, sr, f_guess=sine_freq)
    sine_dev = abs(f0_out - sine_freq) / sine_freq
    sine_ok = sine_dev <= float(tol["sine_pitch_rel"])
    check(
        "纯正弦段伸缩后基频偏移在容差内",
        sine_ok,
        f"真值 {sine_freq:.2f} Hz，实测 {f0_out:.4f} Hz，相对偏差 {sine_dev:.3e}（容差 {tol['sine_pitch_rel']}）",
        {"f0_true_hz": sine_freq, "f0_measured_hz": f0_out, "rel_deviation": sine_dev},
    )

    # ---- A3. 接合相位差修正与修正后分拍偏差 ----
    phase_results = []
    phase_ok = True
    loop_drums = read_f32_raw(out_dir / "loops" / "loop_drums.f32.pcm")
    loop_bass = read_f32_raw(out_dir / "loops" / "loop_bass.f32.pcm")
    for row in phase_tbl["joints"]:
        jid = row["id"]
        to_sid = row["to_section"]
        alpha = float(remap_by_id[to_sid]["stretch_alpha"])
        expected_delta = float(inj_by_id[to_sid]["injected_bass_offset_samples"]) * alpha
        measured_delta = float(row["phase"]["phase_diff_samples"])
        gt_err = abs(measured_delta - expected_delta)
        post_res = float(row["phase"]["post_correction_residual_samples"])
        # 独立复核：从落盘的伸缩段 PCM 施加记录表中的起始偏移，重测修正后分拍偏差。
        d_stretched = read_int16_pcm(out_dir / "stretched" / f"{to_sid}_drums.pcm")[: 3 * beat_samples]
        b_stretched = read_int16_pcm(out_dir / "stretched" / f"{to_sid}_bass.pcm")[: 3 * beat_samples]
        d_aligned = shift_fragment(d_stretched, int(row["phase"]["common_fragment_offset_samples"]))
        b_aligned = shift_fragment(b_stretched, int(row["phase"]["applied_bass_offset_samples"]))
        recheck_res = abs(
            float(detect_joint_phase(d_aligned, b_aligned, beat_samples, sample_rate=sr)["phase_diff_samples"])
        )
        ok = (
            gt_err <= float(tol["phase_groundtruth_samples"])
            and post_res <= float(tol["phase_align_samples"])
            and recheck_res <= float(tol["phase_align_samples"])
        )
        phase_ok = phase_ok and ok
        phase_results.append(
            {
                "joint": jid,
                "incoming_section": to_sid,
                "expected_scaled_diff_samples": round(expected_delta, 2),
                "measured_phase_diff_samples": round(measured_delta, 3),
                "groundtruth_error_samples": round(gt_err, 3),
                "table_post_residual_samples": round(post_res, 3),
                "loop_recheck_residual_samples": round(recheck_res, 3),
                "applied_common_offset": row["phase"]["common_fragment_offset_samples"],
                "applied_bass_offset": row["phase"]["applied_bass_offset_samples"],
                "passed": ok,
            }
        )
    check(
        "接合相位差修正量与注入真值一致且修正后分拍偏差达标",
        phase_ok,
        f"真值误差容差 {tol['phase_groundtruth_samples']} 采样，修正后容差 {tol['phase_align_samples']} 采样",
        phase_results,
    )

    # ---- A4. 互补淡化权重 ----
    fade_results = []
    fade_ok = True
    for row in phase_tbl["joints"]:
        jid = row["id"]
        f_data = np.load(out_dir / "fades" / f"{jid}_weights.npz")
        w_out, w_in = f_data["w_out"], f_data["w_in"]
        f_len = int(row["fade_length_samples"])
        sum_err = float(np.max(np.abs(w_out + w_in - 1.0)))
        formula_out, formula_in = raised_cosine_crossfade(f_len)
        formula_err = max(float(np.max(np.abs(w_out - formula_out))), float(np.max(np.abs(w_in - formula_in))))
        pos_ok = int(row["fade_end_sample"]) - int(row["fade_start_sample"]) == f_len
        ok = (
            len(w_out) == f_len
            and len(w_in) == f_len
            and sum_err <= float(tol["fade_weight_sum"])
            and formula_err < 1e-12
            and pos_ok
        )
        fade_ok = fade_ok and ok
        fade_results.append(
            {
                "joint": jid,
                "fade_ratio": row["fade_ratio"],
                "fade_length": f_len,
                "fade_start": row["fade_start_sample"],
                "fade_end": row["fade_end_sample"],
                "weight_sum_max_error": sum_err,
                "formula_max_error": formula_err,
                "passed": ok,
            }
        )
    check("升余弦互补淡化窗权重和恒为常数且区间正确", fade_ok, f"权重和容差 {tol['fade_weight_sum']}", fade_results)

    # ---- A5. 增益、响度偏差与无削波 ----
    gain_results = []
    gain_ok = True
    for g in gains_tbl["sections"]:
        dev = abs(float(g["loudness_deviation_db"]))
        peak = float(g["peak_final"])
        ok = dev <= float(tol["loudness_db"]) and peak <= float(g["peak_ceiling"]) + 1e-9
        gain_ok = gain_ok and ok
        gain_results.append(
            {
                "section": g["section_id"],
                "gain": round(float(g["gain"]), 6),
                "loudness_deviation_db": round(float(g["loudness_deviation_db"]), 3),
                "peak_final": round(peak, 5),
                "limiter_engaged": g["limiter_engaged"],
                "limiter_activation_count": g["limiter_activation_count"],
                "passed": ok,
            }
        )
    mix_f32 = read_f32_raw(out_dir / "loops" / "loop_mix.f32.pcm")
    mix_peak = float(np.max(np.abs(mix_f32)))
    _, mix_wav = read_wav(out_dir / "loops" / "loop_mix.wav")
    wav_peak = float(np.max(np.abs(mix_wav))) if len(mix_wav) else 0.0
    no_clip = mix_peak <= float(tol["loop_peak"]) and wav_peak <= 0.9999
    check(
        "逐段增益满足响度目标且峰值限制后无削波越界",
        gain_ok and no_clip,
        f"响度容差 ±{tol['loudness_db']} dB；循环混合峰值 {mix_peak:.4f}，WAV 峰值 {wav_peak:.4f}",
        {"gains": gain_results, "mix_peak": mix_peak, "wav_peak": wav_peak, "master_safety_gain": gains_tbl.get("master_safety_gain")},
    )

    # ---- A6. 残差清单结构与三类归因自检 ----
    list_ok = all(
        r.get("cause") in (CAUSE_PHASE, CAUSE_FADE, CAUSE_CLIP)
        and r.get("segment_ids")
        and isinstance(r.get("seam_sample"), int)
        for r in residual_tbl["residuals"]
    )
    check("残差清单条目含接合位置/片段号/合法归因", list_ok, f"当前清单 {residual_tbl.get('count', 0)} 条")
    selftest = attribution_selftest(cfg, out_dir, phase_tbl, gains_tbl)
    selftest_ok = all(case["passed"] for case in selftest["cases"])
    check("残差检测器三类归因降级自检通过", selftest_ok, json.dumps(selftest["cases"], ensure_ascii=False), selftest)
    (out_dir / "attribution_selftest.json").write_text(
        json.dumps(selftest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # ---- A7. 增量局部重算 vs 全量重算逐采样一致 ----
    incremental = incremental_equivalence(cfg)
    inc_ok = all(scenario["equal"] for scenario in incremental["scenarios"])
    check("修改拍速标记/淡化比例后局部与全量逐采样一致", inc_ok, incremental["summary"], incremental)
    (root_path / "records").mkdir(exist_ok=True)
    (root_path / "records" / "incremental_check.json").write_text(
        json.dumps(incremental, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    report["summary"] = {
        "total_checks": len(report["checks"]),
        "passed_checks": sum(1 for c in report["checks"] if c["passed"]),
        "all_passed": report["passed"],
        "residual_count": residual_tbl.get("count", 0),
        "limiter_sections": [g["section_id"] for g in gains_tbl["sections"] if g["limiter_engaged"]],
        "incremental": incremental["summary"],
    }
    report_path = out_dir / "acceptance_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _print_report(report)
    return report


def _print_report(report: dict) -> None:
    print("=" * 72)
    print("验收报告")
    print("=" * 72)
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        if check["detail"]:
            print(f"       {check['detail']}")
    print("-" * 72)
    s = report["summary"]
    print(f"合计 {s.get('passed_checks', 0)}/{s.get('total_checks', 0)} 项通过；总体: {'PASS' if report['passed'] else 'FAIL'}")
    print(f"残差清单 {s.get('residual_count')} 条；峰值限制生效段落: {s.get('limiter_sections')}")
    print("=" * 72)


def attribution_selftest(cfg: dict, out_dir: Path, phase_tbl: dict, gains_tbl: dict) -> dict:
    """用真实伸缩产物构造三种降级情形，验证检测器归因到正确原因。"""
    sr = int(cfg["sample_rate"])
    beat_samples = target_beat_samples(cfg)
    sec_ids = [s["id"] for s in cfg["sections"]]
    gain_by_sid = {g["section_id"]: float(g["gain"]) for g in gains_tbl["sections"]}

    def load_frags() -> dict[str, list[np.ndarray]]:
        frags: dict[str, list[np.ndarray]] = {}
        for tid in TRACK_IDS:
            frags[tid] = []
            for sid in sec_ids:
                arr = read_int16_pcm(out_dir / "stretched" / f"{sid}_{tid}.pcm")
                frags[tid].append(arr * gain_by_sid[sid])
        return frags

    joint_by_pair = {(j["from_section"], j["to_section"]): j for j in cfg["joints"]}
    linear_ids = [joint_by_pair[(sec_ids[k], sec_ids[k + 1])]["id"] for k in range(len(sec_ids) - 1)]
    wrap_id = next(j["id"] for j in cfg["joints"] if j.get("wrap"))

    def tables_with_ratio(ratio: float) -> dict[str, dict]:
        tables = {}
        for j in cfg["joints"]:
            f_len = fade_length_samples(ratio, beat_samples)
            w_out, w_in = raised_cosine_crossfade(f_len)
            tables[j["id"]] = {"F": f_len, "w_out": w_out, "w_in": w_in, "ratio": ratio}
        return tables

    meta = {j["id"]: {"fade_ratio": float(j["fade_ratio"]), "from_section": j["from_section"], "to_section": j["to_section"]} for j in cfg["joints"]}
    cases = []

    # 情形 1：关闭相位修正（shift 全 0），应归因 phase_misalignment。
    frags = load_frags()
    loops_bad_phase, layout = build_ring(frags, sec_ids, linear_ids, wrap_id, tables_with_ratio(0.5), shifts={})
    residual_list, _ = scan_residuals({**loops_bad_phase, "mix": sum(loops_bad_phase[t] for t in TRACK_IDS)}, layout, meta, cfg, beat_samples)
    causes = [r["cause"] for r in residual_list]
    cases.append(
        {
            "case": "phase_misalignment",
            "setup": "禁用全部相位对齐偏移，保留标准淡化",
            "expected_cause": CAUSE_PHASE,
            "observed_causes": causes,
            "passed": CAUSE_PHASE in causes,
        }
    )

    # 情形 2：淡化比例极小（窗长不足），保留相位修正，应归因 fade_window_insufficient。
    shifts: dict[str, dict[str, int]] = {tid: {} for tid in TRACK_IDS}
    for row in phase_tbl["joints"]:
        to_sid = row["to_section"]
        shifts["drums"][to_sid] = int(row["phase"]["common_fragment_offset_samples"])
        shifts["keys"][to_sid] = int(row["phase"]["common_fragment_offset_samples"])
        shifts["bass"][to_sid] = int(row["phase"]["applied_bass_offset_samples"])
    frags = load_frags()
    loops_bad_fade, layout = build_ring(frags, sec_ids, linear_ids, wrap_id, tables_with_ratio(0.02), shifts=shifts)
    residual_list, metrics = scan_residuals(
        {**loops_bad_fade, "mix": sum(loops_bad_fade[t] for t in TRACK_IDS)}, layout, meta, cfg, beat_samples
    )
    causes = [r["cause"] for r in residual_list]
    worst = max(metrics, key=lambda m: m["level_jump_db"]) if metrics else {}
    cases.append(
        {
            "case": "fade_window_insufficient",
            "setup": "全部接合淡化比例降为 0.02 拍，相位修正保留",
            "expected_cause": CAUSE_FADE,
            "observed_causes": causes,
            "max_level_jump_db": worst.get("level_jump_db"),
            "max_adj_diff_rms": worst.get("adj_diff_rms"),
            "passed": CAUSE_FADE in causes,
        }
    )

    # 情形 3：对最终混合信号硬削波到 0.99，应归因 peak_limiter_truncation。
    mix_path = out_dir / "loops" / "loop_mix.f32.pcm"
    mix = read_f32_raw(mix_path)
    clipped = np.clip(mix * 2.5, -0.99, 0.99)
    canonical_layout = _load_json(out_dir / "tables" / "joint_metrics.json")  # noqa: F841 (确保表存在)
    # 用标准淡化布局重新装配一次取得 layout（与正式产物同参数同偏移）。
    frags = load_frags()
    _, layout_ok = build_ring(frags, sec_ids, linear_ids, wrap_id, tables_with_ratio(0.5), shifts=shifts)
    residual_list, metrics = scan_residuals({"mix": clipped}, layout_ok, meta, cfg, beat_samples)
    causes = [r["cause"] for r in residual_list]
    clip_counts = [m["clip_count"] for m in metrics]
    cases.append(
        {
            "case": "peak_limiter_truncation",
            "setup": "混合信号增益 2.5 倍后硬削波到 ±0.99",
            "expected_cause": CAUSE_CLIP,
            "observed_causes": causes,
            "max_clip_count": max(clip_counts) if clip_counts else 0,
            "passed": CAUSE_CLIP in causes,
        }
    )
    return {"cases": cases}


def _apply_edit(cfg: dict, scenario: str) -> dict:
    edited = copy.deepcopy(cfg)
    if scenario == "fade":
        for joint in edited["joints"]:
            if joint["id"] == "J1":
                joint["fade_ratio"] = 0.25
        edited["_scenario_edit"] = "joints.J1.fade_ratio=0.50->0.25"
    elif scenario == "marker":
        for sec in edited["sections"]:
            if sec["id"] == "S2":
                sec["marked_beat_seconds"] = 0.52
        edited["_scenario_edit"] = "sections.S2.marked_beat_seconds=0.50->0.52"
    else:
        raise ValueError(scenario)
    return edited


def incremental_equivalence(cfg: dict) -> dict:
    root_path = Path(cfg["_root"])
    work_root = root_path / "work" / "verify"
    if work_root.exists():
        shutil.rmtree(work_root)
    work_root.mkdir(parents=True, exist_ok=True)

    scenarios = []
    for scenario in ("fade", "marker"):
        edited = _apply_edit(cfg, scenario)
        base_dir = Path(tempfile.mkdtemp(prefix=f"{scenario}_base_", dir=work_root))
        inc_dir = Path(tempfile.mkdtemp(prefix=f"{scenario}_inc_", dir=work_root))
        full_dir = Path(tempfile.mkdtemp(prefix=f"{scenario}_full_", dir=work_root))
        base_cache = base_dir / "cache"
        inc_cache = base_cache  # 增量轮复用上一轮缓存
        full_cache = full_dir / "cache"

        # 上一轮：原始配置全量处理，建立缓存与“上一轮结果”。
        run_pipeline(cfg, output_dir=base_dir / "out", cache_dir=base_cache, use_cache=True, write_record=False)
        # 局部重算：修改后的配置 + 同一缓存。
        inc_result = run_pipeline(
            edited, output_dir=inc_dir / "out", cache_dir=inc_cache, use_cache=True, write_record=False
        )
        # 全量重算：修改后的配置 + 全新空缓存。
        full_result = run_pipeline(
            edited, output_dir=full_dir / "out", cache_dir=full_cache, use_cache=True, write_record=False
        )

        array_compare = {}
        equal = True
        first_divergence = None
        for key in TRACK_IDS + ["mix"]:
            a = inc_result["loops"][key]
            b = full_result["loops"][key]
            same_shape = a.shape == b.shape
            exact = same_shape and bool(np.array_equal(a, b))
            compared = int(min(a.size, b.size))
            first_idx = None
            if not exact:
                equal = False
                if same_shape:
                    diffs = np.flatnonzero(a != b)
                    if len(diffs):
                        first_idx = int(diffs[0])
                else:
                    first_idx = 0
                if first_divergence is None:
                    first_divergence = {"array": f"loop_{key}", "index": first_idx, "shape_a": list(a.shape), "shape_b": list(b.shape)}
            array_compare[key] = {"equal": exact, "samples_compared": compared, "first_divergence": first_idx}

        scenarios.append(
            {
                "scenario": scenario,
                "edit": edited.get("_scenario_edit"),
                "equal": equal,
                "first_divergence": first_divergence,
                "arrays": array_compare,
                "incremental_cache_stats": inc_result["cache_stats"],
                "full_cache_stats": full_result["cache_stats"],
            }
        )
        shutil.rmtree(base_dir, ignore_errors=True)
        shutil.rmtree(inc_dir, ignore_errors=True)
        shutil.rmtree(full_dir, ignore_errors=True)

    summary = "；".join(
        f"{s['scenario']}: {'逐采样一致' if s['equal'] else '存在分歧' + str(s['first_divergence'])}" for s in scenarios
    )
    return {"scenarios": scenarios, "summary": summary}


def compare_output_dirs(dir_a: str | Path, dir_b: str | Path) -> dict:
    """对比两个输出目录中的逐轨循环 f32 采样（CLI compare 用）。"""
    dir_a = Path(dir_a)
    dir_b = Path(dir_b)
    result = {"dir_a": str(dir_a), "dir_b": str(dir_b), "arrays": {}, "equal": True, "first_divergence": None}
    for key in TRACK_IDS + ["mix"]:
        name = f"loop_{key}.f32.pcm"
        a = read_f32_raw(dir_a / "loops" / name)
        b = read_f32_raw(dir_b / "loops" / name)
        if a.shape != b.shape:
            result["equal"] = False
            result["arrays"][key] = {"equal": False, "shape_a": list(a.shape), "shape_b": list(b.shape)}
            if result["first_divergence"] is None:
                result["first_divergence"] = {"array": key, "index": 0}
            continue
        same = bool(np.array_equal(a, b))
        first = None
        if not same:
            diffs = np.flatnonzero(a != b)
            first = int(diffs[0]) if len(diffs) else None
            result["equal"] = False
            if result["first_divergence"] is None:
                result["first_divergence"] = {"array": key, "index": first}
        result["arrays"][key] = {"equal": same, "samples": int(a.size), "first_divergence": first}
    return result
