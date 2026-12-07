"""验收核对：解析 DFT 对照、偏差账目、退化样本分支、重复性与回读一致性。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import resolve_path
from .dft import direct_dft, radix2_fft
from .match import load_templates
from .pipeline import analyze_waveforms, persist_run, readback_run, to_jsonable
from .spectrum import analyze_frame, hann_window


def _check(checks: list[dict[str, Any]], check_id: str, name: str, passed: bool,
           expected: Any = None, actual: Any = None, tolerance: Any = None,
           detail: str = "", case_id: str | None = None) -> dict[str, Any]:
    record = {
        "check_id": check_id,
        "case_id": case_id,
        "name": name,
        "passed": bool(passed),
        "expected": expected,
        "actual": actual,
        "tolerance": tolerance,
        "detail": detail,
    }
    checks.append(record)
    return record


def dft_reference_account(cfg: dict[str, Any], manifest: dict[str, Any],
                          checks: list[dict[str, Any]]) -> dict[str, Any]:
    """用已知多音探针信号对照基2 FFT 与朴素解析 DFT 的幅值谱误差。"""
    tolerances = cfg["verify_tolerances"]
    probe_info = manifest["dft_probe"]
    probe_path = resolve_path(cfg, "dft_probe")
    with np.load(probe_path) as archive:
        signal = np.asarray(archive["signal"], dtype=np.float64)
        fs_hz = float(np.asarray(archive["fs"]).item())
    n = int(probe_info["n"])
    signal = signal[:n]
    window = hann_window(n)
    windowed = signal * window
    window_sum = float(window.sum())

    our_spectrum = radix2_fft(windowed)
    ref_spectrum = direct_dft(windowed)
    complex_rel = float(np.max(np.abs(our_spectrum - ref_spectrum)) /
                        (float(np.max(np.abs(ref_spectrum))) + 1e-300))

    frame_spec = analyze_frame(signal, fs_hz, pad_to_pow2=True)
    half = n // 2
    ref_amp = np.zeros(half + 1, dtype=np.float64)
    ref_positive = ref_spectrum[: half + 1]
    ref_amp[0] = np.abs(ref_positive[0]) / window_sum
    ref_amp[half] = np.abs(ref_positive[half]) / window_sum
    ref_amp[1:half] = 2.0 * np.abs(ref_positive[1:half]) / window_sum
    amp_rel = float(np.max(np.abs(frame_spec.amplitude - ref_amp)) /
                    (float(np.max(ref_amp)) + 1e-300))

    npfft_rel = None
    try:
        numpy_fft = np.fft.fft(windowed)
        npfft_rel = float(np.max(np.abs(our_spectrum - numpy_fft)) /
                          (float(np.max(np.abs(numpy_fft))) + 1e-300))
    except Exception:
        pass

    _check(checks, "DFT_COMPLEX", "基2 FFT 与解析 DFT 复谱最大相对误差",
           complex_rel <= tolerances["dft_complex_rel_tol"],
           expected=f"<= {tolerances['dft_complex_rel_tol']:.0e}",
           actual=f"{complex_rel:.3e}", tolerance=tolerances["dft_complex_rel_tol"],
           detail="对比汉宁窗后 N=512 探针信号的完整复数谱")
    _check(checks, "DFT_AMPLITUDE", "幅值谱（单边窗修正）与解析 DFT 最大相对误差",
           amp_rel <= tolerances["dft_amp_rel_tol"],
           expected=f"<= {tolerances['dft_amp_rel_tol']:.0e}",
           actual=f"{amp_rel:.3e}", tolerance=tolerances["dft_amp_rel_tol"],
           detail="幅值修正系数 L/W 与管线一致")

    component_account = []
    for component in probe_info["components"]:
        freq = float(component["freq_hz"])
        bin_index = int(round(freq * n / fs_hz))
        measured_amp = float(frame_spec.amplitude[min(bin_index, half)])
        component_account.append({
            "freq_hz": freq,
            "nominal_amplitude": float(component["amplitude"]),
            "nearest_bin": bin_index,
            "spectrum_amplitude_at_bin": measured_amp,
        })
    return {
        "n": n, "fs_hz": fs_hz,
        "dft_complex_max_rel_err": complex_rel,
        "dft_amplitude_max_rel_err": amp_rel,
        "numpy_fft_max_rel_err": npfft_rel,
        "component_amplitude_account": component_account,
    }


def run_acceptance(cfg: dict[str, Any]) -> dict[str, Any]:
    from .generate import generate_all

    results_root = resolve_path(cfg, "results")
    manifest_path = resolve_path(cfg, "verify_manifest")
    if not manifest_path.exists() or not resolve_path(cfg, "verify_waveforms").exists():
        generate_all(cfg)

    templates = load_templates(resolve_path(cfg, "templates"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tolerances = cfg["verify_tolerances"]
    checks: list[dict[str, Any]] = []
    case_accounts: dict[str, Any] = {}

    dft_account = dft_reference_account(cfg, manifest, checks)

    verify_dir = resolve_path(cfg, "verify_waveforms")
    analysis = analyze_waveforms(verify_dir, cfg, templates)
    loading = analysis["loading"]
    _check(checks, "VERIFY_LOADING", "验收样本全部通过装载校验",
           loading["rejected_files"] == 0 and loading["total_files"] >= len(manifest["cases"]),
           expected="0 异常", actual=f"{loading['rejected_files']} 异常 / {loading['total_files']} 文件",
           detail="; ".join(f"{row['file']}:{','.join(row['reason_codes'])}"
                            for row in loading["anomalies"]) or "全部 OK")

    # 重复性：同配置同数据两次分析，序列化字段必须逐字段一致
    analysis_again = analyze_waveforms(verify_dir, cfg, templates)
    canonical_first = json.dumps(to_jsonable(analysis), sort_keys=True, ensure_ascii=False)
    canonical_second = json.dumps(to_jsonable(analysis_again), sort_keys=True, ensure_ascii=False)
    repeatable = canonical_first == canonical_second
    _check(checks, "REPEATABILITY", "同一波形重复计算结果逐字段一致",
           repeatable, expected="两次规范 JSON 完全相同",
           actual="相同" if repeatable else "存在差异")

    key_by_id = {key["key_id"]: key for key in analysis["keys"]}
    segment_by_index = {index: segment for index, segment in enumerate(analysis["segments"])}

    for case in manifest["cases"]:
        case_id = case["case_id"]
        kind = case["kind"]
        key_id = f"{case['point_id']}__{case['condition_code']}"
        key = key_by_id.get(key_id)
        case_checks: list[dict[str, Any]] = []
        account: dict[str, Any] = {"case_id": case_id, "kind": kind, "key_id": key_id}
        if key is None:
            _check(case_checks, f"{case_id}_KEY", "找到对应测点工况结果", False,
                   actual=key_id, case_id=case_id)
            case_accounts[case_id] = {"checks": case_checks}
            checks.extend(case_checks)
            continue
        segment_index = key["segment_indexes"][0]
        segment = segment_by_index[segment_index]
        refine = segment["refine"]
        truth = case["truth"]
        account["refine"] = {
            "coarse_freq_hz": refine["coarse_freq_hz"],
            "f_zero_pad_hz": refine["f_zero_pad_hz"],
            "f_refined_hz": refine["f_refined_hz"],
            "zero_pad_factor": refine["zero_pad_factor"],
            "window_correction_coef": refine["window_correction_coef"],
            "phase_diff_applied": refine["phase_diff_applied"],
        }
        account["match_decision"] = key["match"]["decision"]
        account["best_score"] = key["match"].get("best_score")

        true_main = float(truth["main_freq_hz"])
        coarse_err = abs(refine["coarse_freq_hz"] - true_main)
        refined_err = abs(refine["f_refined_hz"] - true_main)
        coarse_tol = tolerances["main_freq_coarse_tol_hz"]
        refined_tol = tolerances["main_freq_refined_tol_hz"]
        if kind == "rot_interference":
            refined_tol = tolerances["rot_main_tol_hz"]
        _check(case_checks, f"{case_id}_MAIN_COARSE", f"[{case_id}] 粗主频偏差",
               coarse_err <= coarse_tol, expected=f"|Δf| <= {coarse_tol} Hz",
               actual=f"{coarse_err:.4f} Hz (估计 {refine['coarse_freq_hz']:.3f} vs 真值 {true_main:.2f})",
               tolerance=coarse_tol, case_id=case_id)
        _check(case_checks, f"{case_id}_MAIN_REFINED", f"[{case_id}] 细化主频偏差",
               refined_err <= refined_tol, expected=f"|Δf| <= {refined_tol} Hz",
               actual=f"{refined_err:.5f} Hz (细化 {refine['f_refined_hz']:.4f} vs 真值 {true_main:.2f})",
               tolerance=refined_tol, case_id=case_id)

        if kind == "baseline":
            deviation_account = []
            all_ratio_ok = True
            for band_index, band_id in enumerate(key["band_ids"]):
                measured = float(key["ratios"][band_index])
                expected_ratio = float(truth["true_ratios"][band_index])
                diff = abs(measured - expected_ratio)
                passed = diff <= tolerances["band_ratio_abs_tol"]
                all_ratio_ok = all_ratio_ok and passed
                deviation_account.append({
                    "band_id": band_id,
                    "measured_ratio": measured,
                    "truth_ratio": expected_ratio,
                    "abs_diff": diff,
                    "tolerance": tolerances["band_ratio_abs_tol"],
                    "passed": passed,
                    "measured_energy": key["band_energies"][band_index],
                    "truth_energy": truth["true_band_energy"][band_index],
                })
            account["band_ratio_deviation"] = deviation_account
            _check(case_checks, f"{case_id}_BAND_RATIO",
                   f"[{case_id}] 各特征频带能量占比偏差均在容差内", all_ratio_ok,
                   expected=f"每带 |Δratio| <= {tolerances['band_ratio_abs_tol']}",
                   actual=f"最大偏差 {max(item['abs_diff'] for item in deviation_account):.5f}",
                   tolerance=tolerances["band_ratio_abs_tol"], case_id=case_id,
                   detail="真值由合成配方逐成分解析计算（含噪声带宽分摊）")
            _check(case_checks, f"{case_id}_MATCH", f"[{case_id}] 形态匹配指向 M1_INCIPIENT/G1",
                   key["match"]["selected_template_id"] == case["recipe"]["template_id"]
                   and key["match"]["decision"] == "G1_INCIPIENT",
                   expected="M1_INCIPIENT / G1_INCIPIENT",
                   actual=f"{key['match'].get('selected_template_id')} / {key['match']['decision']} "
                          f"(score={key['match'].get('best_score'):.4f})",
                   case_id=case_id)

        elif kind == "freq_shift":
            ratios = [float(value) for value in key["ratios"]]
            max_band_ratio = max(ratios)
            mass = float(sum(ratios))
            branch_ok = (max_band_ratio <= tolerances["shift_max_band_ratio"]
                         and mass <= tolerances["shift_max_band_mass"]
                         and key["match"]["decision"] == cfg["match"]["undetermined_label"])
            account["band_stats"] = {"max_band_ratio": max_band_ratio, "feature_mass": mass}
            _check(case_checks, f"{case_id}_SHIFT_BAND", f"[{case_id}] 主频移出特征频带后的频带统计",
                   max_band_ratio <= tolerances["shift_max_band_ratio"]
                   and mass <= tolerances["shift_max_band_mass"],
                   expected=f"各带占比<= {tolerances['shift_max_band_ratio']}，总质量<= {tolerances['shift_max_band_mass']}",
                   actual=f"最大带占比 {max_band_ratio:.2e}，特征带总质量 {mass:.2e}",
                   case_id=case_id)
            _check(case_checks, f"{case_id}_SHIFT_MATCH", f"[{case_id}] 匹配分支走向无法判定",
                   key["match"]["decision"] == cfg["match"]["undetermined_label"],
                   expected="UNDETERMINED", actual=key["match"]["decision"],
                   detail=f"最高模板得分 {key['match'].get('best_score')}，下限 {cfg['match']['lower_threshold']}",
                   case_id=case_id)

        elif kind == "silent":
            no_zero_ratios = all(value is None for value in key["ratios"])
            marker_ok = key["silent"] and key["marker"] == cfg["silence"]["marker"]
            branch_ok = (no_zero_ratios and marker_ok
                         and key["match"]["decision"] == cfg["match"]["undetermined_label"]
                         and key["match"].get("reason_code") == cfg["silence"]["reason_code"])
            account["energy"] = {"raw_energy": segment["raw_energy"],
                                 "gate": segment["silence_gate"],
                                 "ratios": key["ratios"]}
            _check(case_checks, f"{case_id}_SILENT_MARKER", f"[{case_id}] 极低能量以约定标记代替占比",
                   no_zero_ratios and marker_ok,
                   expected=f"全部占比为标记 {cfg['silence']['marker']}，不得出现零值占比",
                   actual=f"silent={key['silent']}, ratios={key['ratios']}, raw_energy={segment['raw_energy']:.2e}",
                   case_id=case_id)
            _check(case_checks, f"{case_id}_SILENT_MATCH", f"[{case_id}] 静默样本匹配走向无法判定(LOW_ENERGY)",
                   key["match"]["decision"] == cfg["match"]["undetermined_label"]
                   and key["match"].get("reason_code") == "LOW_ENERGY",
                   expected="UNDETERMINED / LOW_ENERGY",
                   actual=f"{key['match']['decision']} / {key['match'].get('reason_code')}",
                   case_id=case_id)

        elif kind == "rot_interference":
            ratios = [float(value) for value in key["ratios"]]
            low_mass = ratios[0] + ratios[1]
            argmax_band = key["band_ids"][int(np.argmax(ratios))]
            stats_ok = argmax_band in ("B01", "B02") and low_mass >= tolerances["rot_low_band_mass_min"]
            account["band_stats"] = {"ratios": ratios, "argmax_band": argmax_band,
                                     "B01_B02_mass": low_mass}
            _check(case_checks, f"{case_id}_ROT_BAND", f"[{case_id}] 强转频干扰频带统计走向",
                   stats_ok,
                   expected=f"主峰带在 B01/B02 且 B01+B02 占比>= {tolerances['rot_low_band_mass_min']}",
                   actual=f"最大带 {argmax_band}，B01+B02={low_mass:.4f}，ratios={[round(v, 4) for v in ratios]}",
                   case_id=case_id)
            _check(case_checks, f"{case_id}_ROT_MATCH", f"[{case_id}] 匹配走向正常旋转形态 M0",
                   key["match"]["selected_template_id"] == "M0_NORMAL_ROT"
                   and key["match"]["decision"] == "G0_NORMAL",
                   expected="M0_NORMAL_ROT / G0_NORMAL",
                   actual=f"{key['match'].get('selected_template_id')} / {key['match']['decision']} "
                          f"(score={key['match'].get('best_score'):.4f})",
                   detail="强转频样本不应被判为空蚀等级", case_id=case_id)

        elif kind == "boundary":
            crossing = refine.get("boundary_crossing") or {}
            ratios = [float(value) for value in key["ratios"]]
            boundary_ok = (bool(crossing.get("within_guard"))
                           and crossing.get("boundary_energy", 0.0) > 0.0
                           and crossing.get("energy_on_low_side", 0.0) > 0.0
                           and crossing.get("energy_on_high_side", 0.0) > 0.0
                           and ratios[3] + ratios[4] > 0.5
                           and refine["zero_pad_factor"] == cfg["refine"]["zero_pad_factor"]
                           and refine["window_correction_coef"] > 1.9)
            account["boundary"] = crossing
            _check(case_checks, f"{case_id}_BOUNDARY_ENERGY", f"[{case_id}] 跨频带边界能量拆分",
                   boundary_ok,
                   expected="最近边界 2400Hz 保护窗内两侧能量均为正，B04+B05 占比>0.5",
                   actual=f"edge={crossing.get('nearest_edge_id')}, dist={crossing.get('main_to_edge_distance_hz'):.3f}Hz, "
                          f"E={crossing.get('boundary_energy'):.3e}, low={crossing.get('energy_on_low_side'):.3e}, "
                          f"high={crossing.get('energy_on_high_side'):.3e}, B04+B05={ratios[3] + ratios[4]:.4f}",
                   case_id=case_id)

        elif kind == "pad_check":
            from .dft import next_pow2

            framing = segment["framing"]
            n_valid = int(case["n_samples"])
            expected_fft = next_pow2(n_valid)
            pad_ok = (
                framing["length_is_pow2"] is False
                and framing["actual_valid_samples"] == n_valid
                and framing["base_fft_length"] == expected_fft
                and framing["per_frame_zero_pad"] == [expected_fft - n_valid]
                and refine["zero_pad_factor"] == int(cfg["refine"]["zero_pad_factor"])
            )
            account["padding"] = {
                "actual_valid_samples": framing["actual_valid_samples"],
                "base_fft_length": framing["base_fft_length"],
                "per_frame_zero_pad": framing["per_frame_zero_pad"],
                "length_is_pow2": framing["length_is_pow2"],
            }
            _check(case_checks, f"{case_id}_PAD",
                   f"[{case_id}] 非2幂长度末尾补零与有效样点标注",
                   pad_ok,
                   expected=f"有效 {n_valid} 点 -> FFT {expected_fft}，补零 {expected_fft - n_valid} 并单独标注",
                   actual=f"valid={framing['actual_valid_samples']}, fft={framing['base_fft_length']}, "
                          f"pad={framing['per_frame_zero_pad']}, pow2={framing['length_is_pow2']}",
                   case_id=case_id)

        case_accounts[case_id] = account
        checks.extend(case_checks)

    # 持久化验收运行并执行回读一致性核对
    acceptance_runs = results_root / "acceptance" / "runs"
    acceptance_registry = results_root / "acceptance" / "registry.json"
    acceptance_pointer = results_root / "acceptance" / "latest_acceptance.json"
    run_id, run_dir = persist_run(analysis, cfg, acceptance_runs, acceptance_registry,
                                  acceptance_pointer, kind="acceptance")
    readback = readback_run(run_dir, cfg, templates)
    _check(checks, "READBACK", "验收运行回读后频带能量序列逐字段一致",
           readback["all_passed"],
           expected="所有段/键能量与占比重算偏差 <= 1e-10",
           actual=f"段最大能量差 {readback['max_energy_abs_diff']:.3e}，"
                  f"段最大占比差 {readback['max_ratio_abs_diff']:.3e}，"
                  f"键最大占比差 {readback['key_max_ratio_abs_diff']:.3e}",
           detail=f"run_dir={run_dir}")

    all_passed = all(check["passed"] for check in checks)
    report = {
        "schema": "cavlab.acceptance_report/v1",
        "generated_at_utc": __import__("cavlab.pipeline", fromlist=["utc_now_iso"]).utc_now_iso(),
        "seed": cfg["seed"],
        "all_passed": all_passed,
        "summary": {
            "total_checks": len(checks),
            "passed_checks": sum(1 for check in checks if check["passed"]),
            "failed_checks": sum(1 for check in checks if not check["passed"]),
        },
        "dft_account": dft_account,
        "case_accounts": case_accounts,
        "checks": checks,
        "acceptance_run": {"run_id": run_id, "run_dir": str(run_dir),
                           "readback": {key: readback[key] for key in
                                        ("all_passed", "max_energy_abs_diff", "max_ratio_abs_diff",
                                         "key_max_ratio_abs_diff", "segment_count", "key_count")}},
    }
    report_path = results_root / "acceptance" / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def print_acceptance_report(report: dict[str, Any]) -> None:
    from .render import format_table

    print("=" * 110)
    print("cavlab 验收核对账目（解析 DFT / 主频细化 / 频带占比 / 退化分支 / 回读）")
    print("=" * 110)
    rows = []
    for check in report["checks"]:
        rows.append([
            "PASS" if check["passed"] else "FAIL",
            check["case_id"] or "-",
            check["check_id"],
            check["name"],
            str(check["actual"])[:70],
        ])
    print(format_table(["结果", "样本", "检查项", "核对内容", "实际账目"], rows,
                       aligns=["center", "left", "left", "left", "left"]))
    print("-" * 110)
    summary = report["summary"]
    print(f"合计 {summary['total_checks']} 项：通过 {summary['passed_checks']}，失败 {summary['failed_checks']}")
    print(f"报告已写入: results/acceptance/acceptance_report.json")
    if report["all_passed"]:
        print("验收结论：全部核对项通过 ✔")
    else:
        print("验收结论：存在未通过项，请查看 acceptance_report.json 中 FAIL 条目 ✘")
