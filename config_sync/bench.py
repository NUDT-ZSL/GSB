"""性能与规模基准：端到端耗时、峰值常驻内存、规模增幅与保留结果上限。"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from .engine import Engine
from .model import load_inputs

MIB = 1024 * 1024

SMALL = dict(num_events=20_000, num_keys=500, num_subs=100, num_versions=1000)
LARGE = dict(num_events=300_000, num_keys=5000, num_subs=800, num_versions=5000)

# 验收界限
COMBO_A_MAX_TIME_SEC = 70.0    # 耗时 <=70s 时
COMBO_A_MAX_RSS_MIB = 480.0    # 峰值常驻内存 <=480MiB
COMBO_B_MAX_TIME_SEC = 120.0   # 耗时 70~120s 时
COMBO_B_MAX_RSS_MIB = 384.0    # 峰值常驻内存 <=384MiB
MAX_RETAINED_MIB = 256.0       # 中间结果与最终保留结果合计上限
MAX_DIFF_TIME_RATIO = 60.0     # 单轮差异计算耗时增幅上限
MAX_RSS_RATIO = 8.0            # 峰值常驻内存增幅上限


def _run_scale(main_py, work_dir, name, params, seed):
    input_dir = work_dir / name / "input"
    output_dir = work_dir / name / "output"
    t0 = time.perf_counter()
    subprocess.run(
        [sys.executable, str(main_py), "generate", "--out", str(input_dir),
         "--events", str(params["num_events"]), "--keys", str(params["num_keys"]),
         "--subs", str(params["num_subs"]), "--versions",
         str(params["num_versions"]), "--seed", str(seed)],
        check=True, capture_output=True, text=True)
    gen_sec = time.perf_counter() - t0

    t0 = time.perf_counter()
    subprocess.run(
        [sys.executable, str(main_py), "run", "--input", str(input_dir),
         "--out", str(output_dir)],
        check=True, capture_output=True, text=True)
    run_wall_sec = time.perf_counter() - t0

    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(main_py), "verify", "--input", str(input_dir),
         "--results", str(output_dir)],
        check=True, capture_output=True, text=True)
    verify_wall_sec = time.perf_counter() - t0

    summary = json.loads((output_dir / "summary.json").read_text(encoding="utf-8"))
    verify_report = json.loads(proc.stdout.strip().splitlines()[-1])
    retained_bytes = sum(f.stat().st_size for f in output_dir.rglob("*")
                         if f.is_file())
    return {
        "params": params,
        "generate_wall_sec": round(gen_sec, 3),
        "run_wall_sec": round(run_wall_sec, 3),
        "verify_wall_sec": round(verify_wall_sec, 3),
        "engine_total_sec": summary["timings"]["total_sec"],
        "diff_phase_sec": summary["timings"]["diff_phase_sec"],
        "diff_round_sec": _time_diff_round(input_dir),
        "peak_rss_mib": summary["peak_rss_mib"],
        "retained_mib": round(retained_bytes / MIB, 3),
        "diff_entries": summary["diff_entries"],
        "verify_total_mismatch": verify_report["total_mismatch"],
        "verify_report": verify_report,
    }


def _time_diff_round(input_dir, repeats=3):
    """单轮拉取差异计算耗时：处理完回执后逐订阅者拉取一轮，取多次最小值。"""
    inputs = load_inputs(input_dir)
    best = None
    for _ in range(repeats):
        engine = Engine(inputs)
        for ltime, sid, version in inputs.acks:
            engine.apply_ack(sid, ltime, version)
        t0 = time.perf_counter()
        for sid in inputs.subscribers:
            engine.diff_for(sid, mutate=True)
        elapsed = time.perf_counter() - t0
        best = elapsed if best is None else min(best, elapsed)
    return round(best, 6)


def run_bench(main_py, work_dir, seed=7):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    small = _run_scale(main_py, work_dir, "small", SMALL, seed)
    large = _run_scale(main_py, work_dir, "large", LARGE, seed)

    diff_ratio = large["diff_round_sec"] / max(small["diff_round_sec"], 1e-9)
    rss_ratio = large["peak_rss_mib"] / max(small["peak_rss_mib"], 1e-9)

    checks = {
        "large_zero_mismatch": large["verify_total_mismatch"] == 0,
        "small_zero_mismatch": small["verify_total_mismatch"] == 0,
        "resource_combo": (
            (large["engine_total_sec"] <= COMBO_A_MAX_TIME_SEC
             and large["peak_rss_mib"] <= COMBO_A_MAX_RSS_MIB)
            or (COMBO_A_MAX_TIME_SEC < large["engine_total_sec"]
                <= COMBO_B_MAX_TIME_SEC
                and large["peak_rss_mib"] <= COMBO_B_MAX_RSS_MIB)
        ),
        "retained_within_limit": large["retained_mib"] <= MAX_RETAINED_MIB,
        "diff_time_ratio_within_limit": diff_ratio <= MAX_DIFF_TIME_RATIO,
        "rss_ratio_within_limit": rss_ratio <= MAX_RSS_RATIO,
    }
    report = {
        "small": small,
        "large": large,
        "diff_time_ratio": round(diff_ratio, 3),
        "rss_ratio": round(rss_ratio, 3),
        "limits": {
            "combo_a": f"<= {COMBO_A_MAX_TIME_SEC}s 且 <= {COMBO_A_MAX_RSS_MIB} MiB",
            "combo_b": f"<= {COMBO_B_MAX_TIME_SEC}s 且 <= {COMBO_B_MAX_RSS_MIB} MiB",
            "retained_mib": MAX_RETAINED_MIB,
            "diff_time_ratio": MAX_DIFF_TIME_RATIO,
            "rss_ratio": MAX_RSS_RATIO,
        },
        "checks": checks,
        "all_passed": all(checks.values()),
    }
    (work_dir / "bench_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
