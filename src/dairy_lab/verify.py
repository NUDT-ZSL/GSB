"""验收自检：合成真值核对、三类边界样本、输入错误码、固定种子字节一致性、
流水线可复现性、SQLite 回看与诊断视图 JS 语法。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .errors import InputAlignmentError
from .io_batch import load_batch
from .pipeline import run_batch
from .synthetic import generate_batch, hash_tree, read_wav, write_wav
from .storage import list_batches, query_batch
from .truth import match_detected_to_truth

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_CONFIGS = sorted((REPO_ROOT / "configs" / "samples").glob("*.json"))

POS_TOL_S = 0.25
HEIGHT_TOL_RATIO = 0.12
RESOLUTION_TOL_RATIO = 0.25
EVENT_OVERLAP_MIN = 0.5


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


def _check(checks: list[Check], name: str, ok: bool, detail: str = "") -> bool:
    checks.append(Check(name, bool(ok), detail))
    return bool(ok)


def _run_pipeline_on(batch_dir: Path, workdir: Path, tag: str,
                     db_path: Path | None = None, persist_db: bool = True) -> dict[str, Any]:
    output_root = workdir / f"out_{tag}"
    return run_batch(
        batch_dir,
        pipeline_config_path=REPO_ROOT / "configs" / "pipeline.json",
        output_root=output_root,
        db_path=db_path or (workdir / "verify.db"),
        persist_db=persist_db,
        render_report=True,
        verbose=False,
    )


def _check_byte_identity(checks: list[Check], workdir: Path) -> dict[str, Path]:
    idem_a = workdir / "idem_a"
    idem_b = workdir / "idem_b"
    first_dirs: dict[str, Path] = {}
    for config_path in SAMPLE_CONFIGS:
        batch_id = json.loads(config_path.read_text(encoding="utf-8"))["batch_id"]
        dir_a = generate_batch(config_path, idem_a)
        dir_b = generate_batch(config_path, idem_b)
        hash_a = hash_tree(dir_a)
        hash_b = hash_tree(dir_b)
        same = hash_a == hash_b
        _check(checks, f"字节一致性 {batch_id}", same,
               f"{len(hash_a)} 个文件哈希完全一致" if same
               else f"差异: {sorted(set(hash_a) ^ set(hash_b))[:5]}")
        first_dirs[batch_id] = dir_a
    return first_dirs


def _check_input_errors(checks: list[Check], workdir: Path,
                        sample_dirs: dict[str, Path]) -> None:
    # 1) 采样率与配置声明不一致
    bad_rate_dir = workdir / "bad_rate" / "SINGLE-PEAK-01"
    if bad_rate_dir.exists():
        shutil.rmtree(bad_rate_dir)
    shutil.copytree(sample_dirs["SINGLE-PEAK-01"], bad_rate_dir)
    batch_json = bad_rate_dir / "batch.json"
    cfg = json.loads(batch_json.read_text(encoding="utf-8"))
    cfg["audio_fs"] = 16000
    batch_json.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        load_batch(bad_rate_dir)
        _check(checks, "输入错误码 SAMPLE_RATE_MISMATCH", False, "未抛出异常")
    except InputAlignmentError as exc:
        _check(checks, "输入错误码 SAMPLE_RATE_MISMATCH",
               exc.code == "SAMPLE_RATE_MISMATCH", f"code={exc.code} :: {exc.message}")

    # 2) 跨通道录音帧长不一致（截短 CH2 120 样本，时长差仍在容差内）
    bad_frame_dir = workdir / "bad_frame" / "DEMO-BATCH-01"
    if bad_frame_dir.exists():
        shutil.rmtree(bad_frame_dir)
    shutil.copytree(sample_dirs["DEMO-BATCH-01"], bad_frame_dir)
    ch2_wav = bad_frame_dir / "audio" / "CH2.wav"
    audio, fs = read_wav(ch2_wav)
    write_wav(ch2_wav, audio[:-120], fs)
    try:
        load_batch(bad_frame_dir)
        _check(checks, "输入错误码 FRAME_LENGTH_MISMATCH", False, "未抛出异常")
    except InputAlignmentError as exc:
        _check(checks, "输入错误码 FRAME_LENGTH_MISMATCH",
               exc.code == "FRAME_LENGTH_MISMATCH", f"code={exc.code} :: {exc.message}")

    # 3) 批次目录缺失
    try:
        load_batch(workdir / "no_such_batch")
        _check(checks, "输入错误码 MISSING_INPUT", False, "未抛出异常")
    except InputAlignmentError as exc:
        _check(checks, "输入错误码 MISSING_INPUT", exc.code == "MISSING_INPUT",
               f"code={exc.code}")

    # 4) CLI 对输入错误返回可区分退出码 2
    from .cli import main as cli_main
    exit_code = cli_main(["run", "-d", str(bad_rate_dir), "--no-db", "--no-report"])
    _check(checks, "CLI 输入错误退出码=2", exit_code == 2, f"exit={exit_code}")


def _peak_metric_checks(checks: list[Check], result: dict[str, Any],
                        batch_id: str, expected_count: int | None = None) -> dict[str, Any]:
    channels = result["channels"]
    detected: list[dict[str, Any]] = []
    for ch, data in channels.items():
        for peak in data["peaks_post"]:
            detected.append({"channel": ch, "time_s": peak["time_s"],
                             "amplitude_above_baseline": peak["amplitude_above_baseline"],
                             "height": peak["height"],
                             "resolution_prev": peak.get("resolution_prev")})
    truth = [p for p in result["truth_peaks"] if p["batch_id"] == batch_id]
    matches = match_detected_to_truth(detected, truth, tolerance_s=POS_TOL_S + 0.4)
    detail_lines: list[str] = []
    all_good = True
    for match in matches:
        true_peak = match["truth"]
        det = match.get("detected")
        tid = true_peak["peak_id"]
        if det is None:
            all_good = False
            detail_lines.append(f"{tid}: 未检出")
            continue
        pos_err = abs(det["time_s"] - true_peak["true_t_s"])
        height_ref = true_peak["true_amplitude"]
        height_err = abs(det["amplitude_above_baseline"] - height_ref) / max(height_ref, 1e-9)
        pos_ok = pos_err <= POS_TOL_S
        h_ok = height_err <= HEIGHT_TOL_RATIO
        all_good &= pos_ok and h_ok
        detail_lines.append(
            f"{tid}: Δt={pos_err:.3f}s(限{POS_TOL_S}) "
            f"Δh={height_err:.1%}(限{HEIGHT_TOL_RATIO:.0%})")
        # 相邻峰分离度核对（以理想曲线几何真值为准，回退解析值）
        if true_peak.get("true_resolution_prev") not in (None, ""):
            ref_rs = true_peak.get("ideal_resolution_prev") or true_peak["true_resolution_prev"]
            det_rs = det.get("resolution_prev")
            if det_rs is not None and ref_rs:
                rs_err = abs(det_rs - ref_rs) / max(abs(ref_rs), 1e-9)
                rs_ok = rs_err <= RESOLUTION_TOL_RATIO
                all_good &= rs_ok
                detail_lines.append(
                    f"{tid}: Rs 检出 {det_rs:.3f} vs 真值 {float(ref_rs):.3f} "
                    f"偏差 {rs_err:.1%}(限{RESOLUTION_TOL_RATIO:.0%})")
    if expected_count is not None:
        post_total = sum(len(c["peaks_post"]) for c in channels.values())
        count_ok = post_total == expected_count
        all_good &= count_ok
        detail_lines.append(f"分离后峰总数={post_total}（期望 {expected_count}）")
    _check(checks, f"真值核对 {batch_id}", all_good, "；".join(detail_lines))
    return {"matches": matches, "detected": detected}


def _check_acceptance_scenarios(checks: list[Check], results: dict[str, dict[str, Any]]) -> None:
    single = results["SINGLE-PEAK-01"]
    single_q = single["channels"]["CH1"]["quality"]
    _peak_metric_checks(checks, single, "SINGLE-PEAK-01", expected_count=1)
    _check(checks, "单峰样本判定为通过（无需重测）",
           single_q["needs_retest"] is False,
           f"needs_retest={single_q['needs_retest']} reasons={single_q['reason_codes']} "
           f"SNR gain={single_q['snr_gain_db']:.2f}dB")
    _check(checks, "单峰样本分离收益达标", single_q["snr_gain_db"] >= 2.0,
           f"SNR {single_q['snr_pre_db']:.1f}→{single_q['snr_post_db']:.1f} "
           f"Δ={single_q['snr_gain_db']:.2f}dB")

    double = results["CLOSE-DOUBLE-01"]
    double_q = double["channels"]["CH1"]["quality"]
    _peak_metric_checks(checks, double, "CLOSE-DOUBLE-01", expected_count=2)
    _check(checks, "双峰紧邻样本判定为通过",
           double_q["needs_retest"] is False,
           f"needs_retest={double_q['needs_retest']} reasons={double_q['reason_codes']}")
    rs_values = [p["resolution_prev"] for p in double["channels"]["CH1"]["peaks_post"]
                 if p["resolution_prev"] is not None]
    _check(checks, "紧邻双峰分离度可计算且处于部分重叠区间",
           bool(rs_values) and 0.4 <= rs_values[-1] <= 1.3,
           f"Rs={rs_values}")

    noise = results["NOISE-ONLY-01"]
    noise_q = noise["channels"]["CH1"]["quality"]
    noise_post = len(noise["channels"]["CH1"]["peaks_post"])
    _check(checks, "纯本底噪声样本检出 0 个可信峰", noise_post == 0,
           f"post_peaks={noise_post}")
    _check(checks, "纯本底噪声样本标记需重测",
           noise_q["needs_retest"] is True and "NO_READABLE_PEAK" in noise_q["reason_codes"],
           f"needs_retest={noise_q['needs_retest']} reasons={noise_q['reason_codes']} "
           f"SNR {noise_q['snr_pre_db']:.1f}→{noise_q['snr_post_db']:.1f}")


def _check_demo_and_events(checks: list[Check], demo: dict[str, Any]) -> None:
    _check(checks, "综合批次 3 通道均完成", set(demo["channels"].keys()) == {"CH1", "CH2", "CH3"},
           f"channels={list(demo['channels'])}")
    truth_events = demo["truth_events"]
    matched_events = 0
    event_details: list[str] = []
    for true_event in truth_events:
        ch = true_event["channel"]
        detected_events = demo["channels"][ch]["events"]
        best_overlap = 0.0
        best_start_err = None
        for ev in detected_events:
            overlap = max(0.0, min(true_event["end_s"], ev["end_s"])
                          - max(true_event["start_s"], ev["start_s"]))
            if overlap > best_overlap:
                best_overlap = overlap
                best_start_err = abs(ev["start_s"] - true_event["start_s"])
        ratio = best_overlap / max(true_event["duration_s"], 1e-9)
        ok = ratio >= EVENT_OVERLAP_MIN
        matched_events += int(ok)
        event_details.append(
            f"{true_event['event_id']}({ch}): 覆盖 {ratio:.0%} 起点偏差 "
            f"{best_start_err if best_start_err is None else round(best_start_err, 2)}s")
    _check(checks, "气泡事件区间全部被检出且重叠≥50%",
           matched_events == len(truth_events) and len(truth_events) == 3,
           "；".join(event_details))
    for ch, data in demo["channels"].items():
        ratios = [p["resolution_prev"] for p in data["peaks_post"]
                  if p["resolution_prev"] is not None]
        _check(checks, f"综合批次 {ch} 掩码占比在 [0,1]",
               0.0 <= data["separation"]["interference_ratio"] <= 1.0,
               f"rho={data['separation']['interference_ratio']:.3f}, Rs={ratios}")
    html_path = Path(demo["artifact_paths"]["diagnostic_html"])
    html_ok = html_path.exists() and "tf-canvas" in html_path.read_text(encoding="utf-8") \
        and demo["batch_id"] in html_path.read_text(encoding="utf-8")
    _check(checks, "诊断 HTML 生成且包含时频画布", html_ok, str(html_path))
    for key in ("features_csv", "separation_mask_npz", "events_csv", "peaks_csv",
                "retest_suggestions_csv", "results_json"):
        path = Path(demo["artifact_paths"][key])
        _check(checks, f"产物存在 {key}", path.exists() and path.stat().st_size > 0,
               f"{path.name} {path.stat().st_size if path.exists() else 0} bytes")


def _check_determinism_and_db(checks: list[Check], workdir: Path,
                              first_dirs: dict[str, Path],
                              results: dict[str, dict[str, Any]]) -> None:
    # 分析重跑逐项一致（CSV 产物字节一致）
    det_result = _run_pipeline_on(first_dirs["SINGLE-PEAK-01"], workdir, "det",
                                  db_path=workdir / "det.db", persist_db=False)
    out1 = Path(results["SINGLE-PEAK-01"]["output_dir"])
    out2 = Path(det_result["output_dir"])
    compare_files = ["peaks.csv", "peaks_pre.csv", "events.csv", "interference_ratio.csv",
                     "retest_suggestions.csv", "features.csv", "separation_mask.csv"]
    all_same = True
    details = []
    for name in compare_files:
        h1 = hash_tree(out1) if False else None
        p1, p2 = out1 / name, out2 / name
        same = p1.exists() and p2.exists() and p1.read_bytes() == p2.read_bytes()
        all_same &= same
        details.append(f"{name}:{'同' if same else '异'}")
    _check(checks, "固定输入重跑分析产物逐项一致", all_same, " ".join(details))

    # SQLite 回看
    db_path = workdir / "verify.db"
    data = query_batch(db_path, "SINGLE-PEAK-01")
    runs = data["runs"]
    expected_post = len(results["SINGLE-PEAK-01"]["channels"]["CH1"]["peaks_post"])
    db_ok = bool(runs) and len(runs[0]["peaks_post"]) == expected_post \
        and len(runs[0]["retest"]) == 1 and runs[0]["config_version"]
    _check(checks, "SQLite 按批次回看读数与配置版本", db_ok,
           f"runs={len(runs)} post_rows={len(runs[0]['peaks_post']) if runs else 0} "
           f"config={runs[0]['config_version'] if runs else None}")
    batches = list_batches(db_path)
    _check(checks, "SQLite 批次列表包含全部样本",
           {b["batch_id"] for b in batches} >= set(results.keys()),
           f"batches={[b['batch_id'] for b in batches]}")

    # 诊断页内联 JS 语法检查（有 node 时）
    node = shutil.which("node")
    html_text = Path(results["DEMO-BATCH-01"]["artifact_paths"]["diagnostic_html"]).read_text(
        encoding="utf-8")
    scripts = re.findall(r"<script>(.*?)</script>", html_text, flags=re.S)
    logic_js = next((s for s in scripts if '"use strict"' in s),
                    max(scripts, key=len) if scripts else "")
    js_path = workdir / "diagnostic_logic.js"
    js_path.write_text(logic_js, encoding="utf-8")
    if node:
        proc = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True)
        _check(checks, "诊断视图 JavaScript 语法 (node --check)", proc.returncode == 0,
               proc.stderr.strip()[:300] or "syntax OK")
    else:
        _check(checks, "诊断视图 JavaScript 语法 (node 可用时检查)", True, "未安装 node，跳过")


def run_acceptance(workdir: str | Path = REPO_ROOT / "verify_work") -> int:
    workdir = Path(workdir)
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    checks: list[Check] = []
    print(f"=== dairy-lab 验收自检（Python {sys.version.split()[0]}, 工具 {__version__}）===")
    print(f"工作目录: {workdir}")

    import sqlite3
    _check(checks, "依赖 numpy/scipy/sqlite3 可用", True,
           f"numpy={np.__version__}, sqlite3={sqlite3.sqlite_version}")
    try:
        import scipy
        _check(checks, "scipy 版本", True, scipy.__version__)
    except ImportError:
        _check(checks, "scipy 可用", False, "import scipy 失败")

    sample_dirs = _check_byte_identity(checks, workdir)
    _check_input_errors(checks, workdir, sample_dirs)

    results: dict[str, dict[str, Any]] = {}
    for batch_id, batch_dir in sample_dirs.items():
        print(f"-- 运行流水线: {batch_id}")
        results[batch_id] = _run_pipeline_on(batch_dir, workdir, batch_id)

    _check_acceptance_scenarios(checks, results)
    _check_demo_and_events(checks, results["DEMO-BATCH-01"])
    _check_determinism_and_db(checks, workdir, sample_dirs, results)

    print("\n=== 检查结果 ===")
    passed = 0
    for check in checks:
        mark = "PASS" if check.ok else "FAIL"
        if check.ok:
            passed += 1
        print(f"[{mark}] {check.name}" + (f" — {check.detail}" if check.detail else ""))
    print(f"\n合计 {passed}/{len(checks)} 项通过")
    failures = [c for c in checks if not c.ok]
    if failures:
        print("验收未通过，请根据 FAIL 项调整。", file=sys.stderr)
        return 1
    print("验收全部通过：峰位/峰高/分离度核对、三类样本判定、错误码、字节一致性与复现均满足。")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_acceptance())
