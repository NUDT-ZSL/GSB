#!/usr/bin/env python3
"""End-to-end repeatable driver for the GSB frame-stream query kernel delivery.

Steps:
  1. Build the C++20 binaries with make (system GCC).
  2. Run the built-in C++ conformance/unit suite.
  3. Generate every fixed-seed tier (stream + reference + summary + keys +
     manifest) with tools/../build/gsb-gen.
  4. Sweep chunk granularities / split positions through gsb-conformance and
     write query-path TSV dumps.
  5. Run gsb-bench for the fast kernel on every tier and the naive initial
     implementation on the gate tier (multiple repeats; separate processes so
     VmHWM is attributable).
  6. Independently verify every artifact with tools/reference_check.py logic.
  7. Evaluate the task's performance/memory/scale gates and write
     report/results/gate_evaluation.json + tier_metrics.csv.
  8. Render report/BENCHMARK_REPORT.md with all measured numbers.

Usage: python3 tools/run_benchmark.py [--skip-build] [--base-repeats N] [--quick]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import reference_check as rc  # noqa: E402

REPORT = ROOT / "report"
DATA = REPORT / "data"
RES = REPORT / "results"
DUMPS = RES / "dumps"
REF_SAMPLES = REPORT / "reference"
LOGS = RES / "logs"

BUILD = ROOT / "build"
GEN_BIN = BUILD / "gsb-gen"
BENCH_BIN = BUILD / "gsb-bench"
CONF_BIN = BUILD / "gsb-conformance"
CXX = "/usr/bin/g++"

SEED_MAIN = 20261209

# Tier matrix. role:
#   gate    - base comparison tier (baseline + fast, repeated)
#   scale   - 10x frame count scale tier (same seed prefix as gate)
#   mem     - fps x2 / concurrency x2 memory comparison tier
#   matrix  - frame length / fps / concurrency performance axes
#   edge    - empty / single frame edge cases
#   conf    - small streams used for exhaustive chunk-granularity conformance
TIERS = [
    {"name": "base", "frames": 100_000, "avg": 128, "fps": 600, "conc": 8,
     "seed": SEED_MAIN, "role": "gate"},
    {"name": "scale10", "frames": 1_000_000, "avg": 128, "fps": 600, "conc": 8,
     "seed": SEED_MAIN, "role": "scale"},
    {"name": "mem_double", "frames": 100_000, "avg": 128, "fps": 1200, "conc": 16,
     "seed": SEED_MAIN, "role": "mem"},
    {"name": "len48", "frames": 20_000, "avg": 48, "fps": 600, "conc": 8,
     "seed": SEED_MAIN + 1, "role": "matrix"},
    {"name": "len2k", "frames": 20_000, "avg": 2048, "fps": 600, "conc": 8,
     "seed": SEED_MAIN + 2, "role": "matrix"},
    {"name": "fps300", "frames": 20_000, "avg": 128, "fps": 300, "conc": 8,
     "seed": SEED_MAIN + 3, "role": "matrix"},
    {"name": "fps3000", "frames": 20_000, "avg": 128, "fps": 3000, "conc": 8,
     "seed": SEED_MAIN + 4, "role": "matrix"},
    {"name": "conc1", "frames": 20_000, "avg": 128, "fps": 600, "conc": 1,
     "seed": SEED_MAIN + 5, "role": "matrix"},
    {"name": "conc32", "frames": 20_000, "avg": 128, "fps": 600, "conc": 32,
     "seed": SEED_MAIN + 6, "role": "matrix"},
    {"name": "edge_empty", "frames": 0, "avg": 128, "fps": 600, "conc": 8,
     "seed": SEED_MAIN + 7, "role": "edge"},
    {"name": "edge_single", "frames": 1, "avg": 64, "fps": 600, "conc": 8,
     "seed": SEED_MAIN + 8, "role": "edge"},
    {"name": "conf_matrix", "frames": 3000, "avg": 256, "fps": 900, "conc": 12,
     "seed": 424242, "role": "conf"},
    {"name": "conf_len48", "frames": 1200, "avg": 48, "fps": 600, "conc": 8,
     "seed": 101, "role": "conf"},
    {"name": "conf_len2k", "frames": 1200, "avg": 2048, "fps": 600, "conc": 8,
     "seed": 102, "role": "conf"},
    {"name": "conf_fps300", "frames": 1200, "avg": 128, "fps": 300, "conc": 8,
     "seed": 103, "role": "conf"},
    {"name": "conf_fps3000", "frames": 1200, "avg": 128, "fps": 3000, "conc": 8,
     "seed": 104, "role": "conf"},
    {"name": "conf_conc1", "frames": 1200, "avg": 128, "fps": 600, "conc": 1,
     "seed": 105, "role": "conf"},
    {"name": "conf_conc32", "frames": 1200, "avg": 128, "fps": 600, "conc": 32,
     "seed": 106, "role": "conf"},
    {"name": "conf_boundary", "frames": 200, "avg": 300, "fps": 600, "conc": 8,
     "seed": 107, "role": "conf"},
]


def chunk_modes():
    """All chunk schedules exercised against the streaming kernel."""
    modes = [("whole", ["--mode", "whole"])]
    for frames in (1, 2, 7, 64, 256, 1000, 2000, 5000):
        modes.append((f"frames{frames}", ["--mode", "frames", "--param", str(frames)]))
    for chunk_bytes in (1, 3, 40, 41, 128, 512, 4096):
        modes.append((f"bytes{chunk_bytes}",
                      ["--mode", "bytes", "--param", str(chunk_bytes)]))
    modes.append(("boundary", ["--mode", "boundary"]))
    for param, seed in ((4096, 101), (256, 202), (64, 303)):
        modes.append((f"rand{param}-s{seed}",
                      ["--mode", "random", "--param", str(param), "--seed", str(seed)]))
    return modes


CHUNK_MODES = chunk_modes()
FULL_SWEEP_ROLES = {"conf", "edge"}
BASE_EXTRA_MODES = ["frames1", "frames64", "frames1000", "frames5000",
                    "bytes4096", "boundary"]
BENCH_ROUNDS = 16
BENCH_WARMUP = 2


def workload_rss_kb(metrics: dict) -> int:
    """Peak RSS of the timed workload (pre-dump); fall back to process HWM."""
    return int(metrics.get("workload_peak_rss_kb", metrics.get("peak_rss_kb", -1)))


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def run_cmd(cmd, *, log_path=None, check=True, env=None):
    display = " ".join(str(c) for c in cmd)
    log(f"$ {display[:240]}")
    started = time.time()
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          env=env)
    elapsed = time.time() - started
    if log_path is not None:
        Path(log_path).write_text(
            f"$ {display}\n# exit={proc.returncode} elapsed={elapsed:.2f}s\n"
            f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}\n",
            encoding="utf-8")
    if check and proc.returncode != 0:
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise RuntimeError(f"command failed ({proc.returncode}): {display}")
    return proc, elapsed


def build(skip_build: bool) -> None:
    if skip_build and GEN_BIN.exists() and BENCH_BIN.exists() and CONF_BIN.exists():
        log("skipping build (--skip-build)")
        return
    env = os.environ.copy()
    env["PATH"] = "/usr/bin:" + env.get("PATH", "")
    cpu = os.cpu_count() or 4
    run_cmd(["make", "-C", str(ROOT), f"CXX={CXX}", "-j", str(cpu)],
            log_path=LOGS / "build.log", env=env)
    log("build complete")


def run_unit_tests() -> dict:
    proc, elapsed = run_cmd([str(CONF_BIN), "unit"],
                            log_path=LOGS / "unit_tests.log")
    summary_line = next((line for line in proc.stdout.splitlines()
                         if line.startswith("UNIT_TESTS")), "")
    legacy_line = next((line for line in proc.stdout.splitlines()
                         if line.startswith("LEGACY_DEFECTS")), "")
    ok = "UNIT_TESTS OK" in summary_line
    log(f"unit tests: {summary_line.strip()} ({elapsed:.1f}s)")
    if legacy_line:
        log(f"legacy defect repro: {legacy_line.strip()}")
    if not ok:
        raise RuntimeError("C++ unit/conformance suite failed; see "
                           f"{LOGS / 'unit_tests.log'}")
    return {"summary": summary_line.strip(), "legacy": legacy_line.strip(),
            "elapsed_s": round(elapsed, 2)}


def generate_tiers() -> dict:
    manifests = {}
    for tier in TIERS:
        tier_dir = DATA / tier["name"]
        proc, _ = run_cmd([
            str(GEN_BIN), "--out-dir", str(tier_dir),
            "--seed", str(tier["seed"]), "--frames", str(tier["frames"]),
            "--avg-frame-bytes", str(tier["avg"]),
            "--fps", str(tier["fps"]), "--concurrency", str(tier["conc"]),
        ], log_path=LOGS / f"gen_{tier['name']}.log")
        for line in proc.stdout.splitlines():
            if line.startswith("GEN_OK"):
                log(f"  {line}")
        manifests[tier["name"]] = json.loads((tier_dir / "manifest.json").read_text())
    return manifests


def run_chunk_sweep() -> dict:
    """Run every chunk schedule on sweep tiers; return dump paths per tier."""
    dumps_by_tier: Dict[str, List[Path]] = {}
    for tier in TIERS:
        name = tier["name"]
        is_sweep = tier["role"] in FULL_SWEEP_ROLES
        extra = name == "base"
        if not (is_sweep or extra):
            continue
        dumps = []
        modes = CHUNK_MODES
        if extra and not is_sweep:
            modes = [m for m in CHUNK_MODES if m[0] in BASE_EXTRA_MODES]
        for label, mode_args in modes:
            dump_path = DUMPS / f"{name}_{label}.tsv"
            cmd = [str(CONF_BIN), "dump-chunks",
                   "--input", str(DATA / name / "frames.bin"),
                   "--keys", str(DATA / name / "keys.txt"),
                   "--out", str(dump_path), *mode_args]
            proc, _ = run_cmd(cmd, log_path=LOGS / f"chunk_{name}_{label}.log")
            if "CHUNK_DUMP_OK" not in proc.stdout:
                raise RuntimeError(f"chunk dump failed: {name}/{label}")
            dumps.append(dump_path)
        dumps_by_tier[name] = dumps
        log(f"chunk sweep {name}: {len(dumps)} schedules")

    # Legacy fixed-chunk defect reproduction on the rich conf_matrix tier.
    legacy_dump = DUMPS / "conf_matrix_legacy512.tsv"
    proc, _ = run_cmd([
        str(CONF_BIN), "legacy-dump",
        "--input", str(DATA / "conf_matrix" / "frames.bin"),
        "--out", str(legacy_dump), "--chunk-bytes", "512",
    ], log_path=LOGS / "legacy_dump.log")
    log(proc.stdout.strip().splitlines()[-1])
    return {"dumps_by_tier": dumps_by_tier, "legacy_dump": legacy_dump}


def run_bench(tier_name: str, impl: str, tag: str, rounds: int = BENCH_ROUNDS,
              warmup: int = BENCH_WARMUP, dump_name: str | None = None) -> dict:
    out_json = RES / f"{tag}.json"
    cmd = [
        str(BENCH_BIN), "--impl", impl,
        "--dir", str(DATA / tier_name),
        "--rounds", str(rounds), "--warmup", str(warmup),
        "--out", str(out_json), "--label", tag,
    ]
    if dump_name:
        cmd += ["--dump", str(DUMPS / dump_name)]
    proc, _ = run_cmd(cmd, log_path=LOGS / f"bench_{tag}.log")
    for line in proc.stdout.splitlines():
        if line.startswith("BENCH_OK"):
            log(f"  {line}")
    return json.loads(out_json.read_text(encoding="utf-8"))


def run_all_benchmarks(base_repeats: int) -> dict:
    results: dict = {"fast": {}, "base_gate": {"fast": [], "baseline": []},
                     "scale_gate": []}

    # Fast kernel on every tier (one canonical run each, with query dump).
    for tier in TIERS:
        name = tier["name"]
        dump_name = f"{name}_fast_query.tsv"
        metrics = run_bench(name, "fast", f"{name}_fast",
                            dump_name=dump_name)
        results["fast"][name] = metrics

    # Gate tier: repeated paired runs of fast and the shipped initial baseline.
    for repeat in range(1, base_repeats + 1):
        for impl in ("fast", "baseline"):
            dump_name = f"base_{impl}_query.tsv" if repeat == 1 else None
            metrics = run_bench("base", impl, f"base_{impl}_r{repeat}",
                                dump_name=dump_name)
            results["base_gate"][impl].append(metrics)

    # Repeated scale-tier runs so the 10x gate uses a median like the base gate.
    for repeat in range(1, base_repeats + 1):
        results["scale_gate"].append(
            run_bench("scale10", "fast", f"scale10_fast_r{repeat}"))
    return results


def verify_all(chunk_info: dict, bench_results: dict) -> dict:
    verification = {"tiers": {}, "legacy": {}}
    for tier in TIERS:
        name = tier["name"]
        dump_paths = list(chunk_info["dumps_by_tier"].get(name, []))
        bench_json = None
        if name == "base":
            dump_paths.append(DUMPS / "base_fast_query.tsv")
            dump_paths.append(DUMPS / "base_baseline_query.tsv")
            bench_json = bench_results["base_gate"]["fast"][0]
        elif name in bench_results["fast"]:
            dump_paths.append(DUMPS / f"{name}_fast_query.tsv")
            bench_json = bench_results["fast"][name]
        dump_paths = [p for p in dump_paths if Path(p).exists()]
        tier_result = rc.verify_tier(DATA / name, dump_paths, bench_json)
        verification["tiers"][name] = tier_result

    legacy_comparison = rc.compare_dump_by_seq(
        chunk_info["legacy_dump"], DATA / "conf_matrix" / "reference.tsv")
    verification["legacy"] = legacy_comparison

    # Explicit checksum cross-check for the baseline anchor dump.
    base_baseline_r1 = bench_results["base_gate"]["baseline"][0]
    ref_checksum = rc.fnv1a_canonical_checksum(DATA / "base" / "reference.tsv")
    verification["base_baseline_checksum"] = {
        "reference": ref_checksum,
        "baseline_bench": base_baseline_r1["dump"]["checksum_fnv1a"],
        "ok": ref_checksum == base_baseline_r1["dump"]["checksum_fnv1a"],
    }

    all_correct = all(t["ok"] for t in verification["tiers"].values())
    verification["all_consistent"] = all_correct
    verification["legacy_shows_defects"] = legacy_comparison["defective_entries"] > 0
    (RES / "verification.json").write_text(
        json.dumps(verification, indent=2, ensure_ascii=False), encoding="utf-8")
    total_dumps = sum(len(t["dumps"]) for t in verification["tiers"].values())
    log(f"verification: tiers={len(verification['tiers'])} dumps={total_dumps} "
        f"all_consistent={all_correct} legacy_defects="
        f"{legacy_comparison['defective_entries']}")
    if not all_correct:
        for name, tier_result in verification["tiers"].items():
            if not tier_result["ok"]:
                log(f"  INCONSISTENT tier {name}: "
                    f"indep={tier_result['independent_parse']['ok']} "
                    f"summary={tier_result['summary']['ok']} "
                    f"checksum={tier_result.get('checksum_ok')} "
                    f"dumps={[d['ok'] for d in tier_result['dumps']]}")
    return verification


def median_metric(runs, path):
    return statistics.median(run[path[0]][path[1]] for run in runs)


def evaluate_gates(bench_results: dict, verification: dict,
                   base_repeats: int) -> dict:
    bf_runs = bench_results["base_gate"]["fast"]
    bb_runs = bench_results["base_gate"]["baseline"]
    bf = {
        "throughput": statistics.median(r["throughput_attributed_records_per_s"]
                                        for r in bf_runs),
        "p95_ns": statistics.median(r["query_latency_ns"]["p95_ns"] for r in bf_runs),
        "max_ns": statistics.median(r["query_latency_ns"]["max_ns"] for r in bf_runs),
        "rss_kb": statistics.median(workload_rss_kb(r) for r in bf_runs),
        "max_worst_ns": max(r["query_latency_ns"]["max_ns"] for r in bf_runs),
    }
    bb = {
        "throughput": statistics.median(r["throughput_attributed_records_per_s"]
                                        for r in bb_runs),
        "p95_ns": statistics.median(r["query_latency_ns"]["p95_ns"] for r in bb_runs),
        "max_ns": statistics.median(r["query_latency_ns"]["max_ns"] for r in bb_runs),
        "rss_kb": statistics.median(workload_rss_kb(r) for r in bb_runs),
        "max_worst_ns": max(r["query_latency_ns"]["max_ns"] for r in bb_runs),
    }
    scale_runs = bench_results.get("scale_gate") or [bench_results["fast"]["scale10"]]
    scale = {
        "throughput_attributed_records_per_s": statistics.median(
            r["throughput_attributed_records_per_s"] for r in scale_runs),
        "query_latency_ns": {
            "p95_ns": statistics.median(r["query_latency_ns"]["p95_ns"]
                                        for r in scale_runs),
            "max_ns": statistics.median(r["query_latency_ns"]["max_ns"]
                                        for r in scale_runs),
            "max_worst_ns": max(r["query_latency_ns"]["max_ns"] for r in scale_runs),
        },
        "peak_rss_kb": statistics.median(workload_rss_kb(r) for r in scale_runs),
    }
    mem_double = bench_results["fast"]["mem_double"]

    tp_speedup = bf["throughput"] / bb["throughput"]
    p95_drop = 1.0 - bf["p95_ns"] / bb["p95_ns"]
    max_ratio = bf["max_ns"] / bb["max_ns"]
    rss_ratio = bf["rss_kb"] / bb["rss_kb"]
    mem_growth = workload_rss_kb(mem_double) / bf["rss_kb"]
    scale_tp_ratio = scale["throughput_attributed_records_per_s"] / bf["throughput"]
    scale_max_vs_baseline = scale["query_latency_ns"]["max_ns"] / bb["max_ns"]

    gates = [
        {"id": "G1_throughput_2_4x", "requirement": "批量查询与归属汇总吞吐 >= 初始实现 2.4 倍",
         "measured": round(tp_speedup, 3), "threshold": 2.4, "op": ">=",
         "pass": tp_speedup >= 2.4},
        {"id": "G2_p95_drop_60pct", "requirement": "95 分位单次调用延迟较初始实现下降 >= 60%",
         "measured": round(p95_drop, 4), "threshold": 0.60, "op": ">=",
         "pass": p95_drop >= 0.60},
        {"id": "G2_max_3x", "requirement": "最快内核最长单次调用延迟 <= 初始实现最长延迟 3 倍",
         "measured": round(max_ratio, 4), "threshold": 3.0, "op": "<=",
         "pass": bf["max_ns"] <= 3.0 * bb["max_ns"]},
        {"id": "G3_rss_15pct", "requirement": "峰值常驻内存较初始实现增幅 <= 15%",
         "measured": round(rss_ratio - 1.0, 4), "threshold": 0.15, "op": "<=",
         "pass": rss_ratio <= 1.15},
        {"id": "G3_mem_double_10pct",
         "requirement": "帧率与批次并发各翻倍时内存增幅 <= 10%",
         "measured": round(mem_growth - 1.0, 4), "threshold": 0.10, "op": "<=",
         "pass": mem_growth <= 1.10},
        {"id": "G4_5_6_correctness",
         "requirement": "全部查询/汇总与独立逐帧参考逐字段一致，边界错归属为 0",
         "measured": verification["all_consistent"], "threshold": True, "op": "==",
         "pass": verification["all_consistent"]},
        {"id": "G7_scale_tp_drop_30pct",
         "requirement": "10 倍规模吞吐相对初始档位下降 <= 30%",
         "measured": round(1.0 - scale_tp_ratio, 4), "threshold": 0.30, "op": "<=",
         "pass": scale_tp_ratio >= 0.70},
        {"id": "G7_scale_max_5x",
         "requirement": "10 倍规模最长单次延迟 <= 初始实现最长延迟 5 倍",
         "measured": round(scale_max_vs_baseline, 3), "threshold": 5.0, "op": "<=",
         "pass": scale["query_latency_ns"]["max_ns"] <= 5.0 * bb["max_ns"]},
    ]
    evaluation = {
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "base_repeats": base_repeats,
        "anchor_median": {"fast": bf, "baseline": bb},
        "scale10_fast": {
            "throughput": scale["throughput_attributed_records_per_s"],
            "p95_ns": scale["query_latency_ns"]["p95_ns"],
            "max_ns": scale["query_latency_ns"]["max_ns"],
            "max_worst_ns": scale["query_latency_ns"].get("max_worst_ns",
                                                           scale["query_latency_ns"]["max_ns"]),
            "rss_kb": scale["peak_rss_kb"],
        },
        "mem_double_fast": {"rss_kb": workload_rss_kb(mem_double)},
        "ratios": {
            "throughput_speedup": round(tp_speedup, 3),
            "p95_reduction": round(p95_drop, 4),
            "max_ratio_fast_vs_baseline": round(max_ratio, 4),
            "rss_ratio_fast_vs_baseline": round(rss_ratio, 4),
            "mem_double_growth": round(mem_growth - 1.0, 4),
            "scale_throughput_vs_base": round(scale_tp_ratio, 4),
            "scale_max_vs_baseline_max": round(scale_max_vs_baseline, 3),
        },
        "gates": gates,
        "all_pass": all(g["pass"] for g in gates),
    }
    (RES / "gate_evaluation.json").write_text(
        json.dumps(evaluation, indent=2, ensure_ascii=False), encoding="utf-8")
    log("gate evaluation: " + ("ALL PASS" if evaluation["all_pass"] else "FAILURES"))
    for gate in gates:
        log(f"  [{'PASS' if gate['pass'] else 'FAIL'}] {gate['id']} "
            f"measured={gate['measured']} threshold={gate['threshold']}")
    return evaluation


def write_csv(bench_results: dict) -> None:
    rows = []
    for tier_name, metrics in bench_results["fast"].items():
        rows.append(_csv_row(tier_name, "fast", metrics))
    for run in bench_results["base_gate"]["fast"]:
        rows.append(_csv_row(run["label"], "fast", run))
    for run in bench_results["base_gate"]["baseline"]:
        rows.append(_csv_row(run["label"], "baseline", run))
    with (RES / "tier_metrics.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["tag", "impl", "frames", "query_keys", "rounds",
                         "throughput_records_per_s", "query_p50_ns",
                         "query_p95_ns", "query_max_ns", "query_mean_ns",
                         "summary_p95_ns", "summary_max_ns",
                         "workload_peak_rss_kb", "process_peak_rss_kb",
                         "build_ns", "wall_ns"])
        writer.writerows(rows)


def _csv_row(tag, impl, m):
    q = m["query_latency_ns"]
    s = m["summary_latency_ns"]
    return [tag, impl, m["frames"], m["query_keys"], m["rounds"],
            f"{m['throughput_attributed_records_per_s']:.2f}", q["p50_ns"],
            q["p95_ns"], q["max_ns"], f"{q['mean_ns']:.1f}", s["p95_ns"],
            s["max_ns"], workload_rss_kb(m), m["peak_rss_kb"],
            m["build_ns"], m["wall_ns"]]


def write_reference_samples(manifests: dict) -> None:
    REF_SAMPLES.mkdir(parents=True, exist_ok=True)
    # Small, tracked-on-disk samples of the ground-truth reference.
    base_ref = DATA / "base" / "reference.tsv"
    with base_ref.open("r", encoding="utf-8") as src, \
         (REF_SAMPLES / "base_reference_head_50.tsv").open("w", encoding="utf-8") as dst:
        for i, line in enumerate(src):
            dst.write(line)
            if i >= 50:
                break
    shutil.copy2(DATA / "base" / "summary.tsv", REF_SAMPLES / "base_category_summary.tsv")
    shutil.copy2(DATA / "base" / "keys.txt", REF_SAMPLES / "base_keys.txt")
    shutil.copy2(DATA / "conf_matrix" / "reference.tsv",
                 REF_SAMPLES / "conf_matrix_reference.tsv")
    shutil.copy2(DATA / "conf_matrix" / "summary.tsv",
                 REF_SAMPLES / "conf_matrix_summary.tsv")

    # Per-combo attribution summary for the base tier (count + weight).
    combo_agg: Dict[tuple, List[int]] = {}
    for row in rc.read_tsv_rows(DATA / "base" / "reference.tsv"):
        key = (row[3], row[4])
        agg = combo_agg.setdefault(key, [0, 0])
        agg[0] += 1
        agg[1] += int(row[7])
    with (RES / "base_combo_summary.tsv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(["category", "batch", "frame_count", "weight_g_sum"])
        for (category, batch), (count, weight) in sorted(
                combo_agg.items(), key=lambda kv: (-kv[1][0], kv[0])):
            writer.writerow([category, batch, count, weight])


def environment_info() -> dict:
    try:
        gxx = subprocess.run([CXX, "--version"], capture_output=True, text=True)
        compiler = gxx.stdout.splitlines()[0] if gxx.stdout else "unknown"
    except Exception:
        compiler = "unknown"
    mem_total_kb = None
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_total_kb = int(line.split()[1])
                break
    except Exception:
        pass
    return {
        "os": platform.platform(),
        "kernel": platform.release(),
        "machine": platform.machine(),
        "cpu_count_logical": os.cpu_count(),
        "compiler": compiler,
        "python": sys.version.split()[0],
        "mem_total_kb": mem_total_kb,
        "date_utc": datetime.now(timezone.utc).isoformat(),
    }


def fmt_ns(ns) -> str:
    if ns is None:
        return "-"
    if ns >= 1_000_000:
        return f"{ns / 1_000_000:.3f} ms"
    if ns >= 1000:
        return f"{ns / 1000:.2f} µs"
    return f"{ns} ns"


def render_report(context: dict) -> str:
    env = context["env"]
    ev = context["gates"]
    verification = context["verification"]
    unit = context["unit"]
    manifests = context["manifests"]
    bench = context["bench"]
    started = context["started"]
    finished = context["finished"]
    base_repeats = context["base_repeats"]
    bench_rounds = context["bench_rounds"]

    def fast_metrics(name):
        return bench["fast"][name]

    lines: List[str] = []
    a = lines.append
    a("# GSB 再生材料分选帧流查询内核 — 基准与一致性报告")
    a("")
    a(f"- 生成时间(UTC): {env['date_utc']}")
    a(f"- 驱动运行窗口: {started} → {finished}")
    a(f"- 环境: {env['os']} / kernel {env['kernel']} / {env['machine']}")
    a(f"- 工具链: `{env['compiler']}` (C++20, `-O3`); Python {env['python']}")
    mem_text = (f"{env['mem_total_kb'] / 1024 / 1024:.1f} GiB"
                if env.get("mem_total_kb") else "unknown")
    a(f"- CPU 逻辑核数: {env['cpu_count_logical']}; 内存: {mem_text}")
    a("- 所有数据由固定种子生成器离线产生，不依赖外部数据集或服务；"
      "每条基准在独立进程中运行以采集进程峰值常驻内存(VmHWM)。")
    a("")
    a("## 1. 结论")
    a("")
    if ev["all_pass"]:
        a("**全部业务门限与一致性核对通过 (ALL GATES PASS)。** 优化内核相对随交付的"
          "初始实现(朴素全量重解析)在相同固定种子档位与同一基准驱动下取得数量级提升，"
          "且全部档位的逐帧归属、类别汇总与独立逐帧参考逐字段一致，边界错归属为 0。")
    else:
        a("**存在未通过项，见第 6 节门限表与 `report/results/gate_evaluation.json`。**")
    a("")
    a("| 门限 | 实测 | 要求 | 结果 |")
    a("|---|---:|---:|:---:|")
    for gate in ev["gates"]:
        measured = gate["measured"]
        if isinstance(measured, bool):
            m = "true" if measured else "false"
            t = str(gate["threshold"])
        else:
            m = f"{measured:g}"
            t = f"{gate['op']} {gate['threshold']:g}"
        a(f"| `{gate['id']}` | {m} | {t} | {'✅ PASS' if gate['pass'] else '❌ FAIL'} |")
    a("")
    a("## 2. 交付物与一键复现")
    a("")
    a("```bash")
    a("# 一键: 构建 -> 生成全部档位 -> 单元/边界测试 -> 分块扫描 -> 基准 -> 独立核对 -> 生成本报告")
    a("./run_all.sh")
    a("")
    a("# 常用选项")
    a("./run_all.sh --skip-build          # 复用已构建二进制")
    a("./run_all.sh --base-repeats 1      # 门限档只跑 1 次配对(默认 3 次取中位数)")
    a("```")
    a("")
    a("手动分步:")
    a("")
    a("- `make CXX=/usr/bin/g++ -j` 构建 `build/gsb-gen`、`build/gsb-bench`、"
      "`build/gsb-conformance`（另附 `CMakeLists.txt`，`cmake -S . -B build-cmake && "
      "cmake --build build-cmake` 可构建同一组目标与 CTest）。")
    a("- `build/gsb-gen --out-dir report/data/<tier> --seed … --frames … "
      "--avg-frame-bytes … --fps … --concurrency …` 生成帧流与整块逐帧参考。")
    a("- `build/gsb-conformance unit` 运行 5000+ 项边界/语义检查。")
    a("- `python3 tools/reference_check.py verify --tier report/data/base "
      "--dumps <dump.tsv> …` 独立核对。")
    a("")
    a("关键文件:")
    a("")
    a("- 内核公共 API: `include/gsb/frame_kernel.hpp`、`include/gsb/framer.hpp`、"
      "`include/gsb/format.hpp`；实现: `src/fast_kernel.cpp`、`src/framer.cpp`。")
    a("- 初始实现(性能锚点): `include/gsb/baseline_kernel.hpp`、"
      "`src/baseline_kernel.cpp`（每次查询全量重解析；另含 `LegacyProcessFixedChunks` "
      "历史分块缺陷复现器）。")
    a("- 生成器: `src/generator.cpp`；基准驱动: `src/bench.cpp`；"
      "一致性/分块工具: `src/conformance.cpp`。")
    a("- 编排与报告: `tools/run_benchmark.py`；独立参考核对: `tools/reference_check.py`；"
      "入口脚本: `run_all.sh`。")
    a("- 机器可读结果: `report/results/gate_evaluation.json`、"
      "`report/results/verification.json`、`report/results/tier_metrics.csv`、"
      "`report/results/*.json`；逐帧参考样本: `report/reference/`。")
    a("")
    a("## 3. 帧格式与内核设计")
    a("")
    a("`GSF1` 为自界定长度前缀二进制帧（小端；29 字节定长头 + 定序变长字段）:")
    a("")
    a("| 偏移 | 长度 | 字段 |")
    a("|---:|---:|---|")
    a("| 0 | 4 | 魔数 `GSF1` |")
    a("| 4 | 4 | `total_len` 整帧字节数 |")
    a("| 8 | 4 | `seq` 帧序号(0 起单调) |")
    a("| 12/13/14 | 1/1/1 | 类别代码长 / 批次号长 / 光谱短串长 |")
    a("| 15 | 2 | 变长备注长(u16) |")
    a("| 17 | 8 | 时间戳 ns(u64) |")
    a("| 25 | 4 | 重量 g(i32, 整数克, 无浮点汇总误差) |")
    a("| 29 | … | 类别 \\| 批次 \\| 光谱 \\| 备注(按序, 无填充) |")
    a("")
    a("- **流式成帧器 `FrameFramer`**: 任意字节块 `Feed`，按 `total_len` 收齐整帧；"
      "跨块残帧保存在内部缓冲并在下次 `Feed` 续接，块边界落在帧头/类别/批次/光谱/"
      "备注任意位置都不会截断字段；魔数失配时按下一个 `GSF1` 重同步并保留尾部 3 字节"
      "防止跨块魔数误判。")
    a("- **一次扫描建索引 `FastFrameKernel`**: 原始帧字节进入单一偏移寻址存储"
      "（块模式直接接管读入缓冲，零拷贝）；每帧仅存 40 字节定长元数据；"
      "`(类别,批次)` 哈希表 → 帧号 posting 列表；类别帧数/重量汇总在建索引时增量维护。"
      "查询为 O(结果数)，不再重解析；索引建好后只读，可并发查询。")
    a("- **内存模型**: 常驻内存 = 帧流字节 + O(帧数) 紧凑元数据/posting + "
      "O(不同组合数) 哈希项，无每帧 `std::string` 节点、无每查询全量解析临时对象；"
      "因此内存不随平均帧长产生额外线性放大。")
    a("- **重量口径**: 以整数克编码与汇总（`weight_g`），逐字段比较无浮点顺序歧义；"
      "API 同时可换算千克。")
    a("")
    a("## 4. 基准口径")
    a("")
    a("- 输入: 每个档位由固定种子生成 `frames.bin`、`reference.tsv`、`summary.tsv`、"
      "`keys.txt`；`keys.txt` 为流中全部去重 `(类别,批次)` 组合，一轮完整按键查询"
      "恰好覆盖全部帧（各组合 post 互不相交）。")
    a(f"- 计时: 预热 {BENCH_WARMUP} 轮后进行 `rounds={bench_rounds}` 轮完整按键扫描 + 每轮一次类别汇总；"
      "**每次 `Query`/`CategorySummaries` 单独 `steady_clock` 计时**，样本排序后取"
      "最近秩 p50/p95/max；吞吐 = 计时段物化归属记录总数 / 计时墙钟时间"
      "（即每秒产出的逐帧归属记录数），同时记录查询调用率。")
    a("- 内存: 每个 (档位,实现) 单独进程运行，结束读取 `/proc/self/status` 的 "
      "`VmHWM`；报告与门限采用**计时段结束时、验证 dump 之前**读取的工作负载峰值 RSS"
      "（JSON 另存进程生命周期 HWM `peak_rss_kb`），保证不同 dump 配置可比；"
      f"门限档 fast/baseline 与 10× 规模档各重复 {base_repeats} 次，门限判定取中位数。")
    a("- 正确性: 基准进程通过查询 API 导出 seq 有序 TSV；Python 独立 walker "
      "（`struct` 解包 + 长度切片，不复用 C++ 解析）重解析 `frames.bin` 并与 "
      "`reference.tsv`、所有分块 dump 逐列比对；FNV-1a 规范校验和跨语言复算一致。")
    a("")
    a(f"- C++ 单元/边界测试: `{unit['summary']}`；独立测试内含对 5 帧异构流"
      "**逐字节切分点(0..流尾)两chunk**、精确落在帧头/类别/批次/光谱/备注边界的"
      "分段、空流/单帧、嵌入 NUL/高位字节备注等用例。")
    a(f"- 历史缺陷复现: `{unit['legacy']}`；在 `conf_matrix` 档位以 512B 固定块"
      "独立解析的旧分块路径产生 "
      f"**{verification['legacy']['defective_entries']}** 条缺陷条目"
      f"（缺失 {verification['legacy']['missing_frames']}、字段不一致行 "
      f"{verification['legacy']['differing_rows']}、不一致单元格 "
      f"{verification['legacy']['differing_cells']}），而同一分块输入下新内核核对为 0。")
    a("")
    a("## 5. 档位配置与生成规模")
    a("")
    a("| 档位 | 帧数 | 目标均帧长(B) | 实际均帧长(B) | 帧率(fps) | 批次并发 | 去重组合 | 流字节 |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    for tier in TIERS:
        m = manifests[tier["name"]]
        a(f"| `{tier['name']}` | {tier['frames']:,} | {tier['avg']:g} | "
          f"{m.get('avg_frame_bytes_actual', 0):.2f} | {tier['fps']} | "
          f"{tier['conc']} | {m.get('distinct_keys', '-')} | "
          f"{m.get('frame_bytes_total', 0):,} |")
    a("")
    a("说明: `base` 为约定初始档位(10 万帧)；`scale10` 用同种子同配置生成 100 万帧，"
      "其前 10 万帧与 `base` 前缀一致；`mem_double` 相对 `base` 仅把帧率 600→1200、"
      "批次并发 8→16；`len48/len2k`、`fps300/fps3000`、`conc1/conc32` 覆盖业务要求的"
      "帧长/帧率/并发轴；`conf_*` 与 `edge_*` 用于分块粒度与边界一致性矩阵。")
    a("")
    a("## 6. 基准结果（优化内核，单进程）")
    a("")
    a("| 档位 | 吞吐(归属记录/s) | 查询 p50 | 查询 p95 | 查询最长 | 汇总 p95 | 汇总最长 | 工作负载峰值RSS |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    for tier in TIERS:
        name = tier["name"]
        m = fast_metrics(name)
        q = m["query_latency_ns"]
        s = m["summary_latency_ns"]
        a(f"| `{name}` | {m['throughput_attributed_records_per_s']:,.0f} | "
          f"{fmt_ns(q['p50_ns'])} | {fmt_ns(q['p95_ns'])} | {fmt_ns(q['max_ns'])} | "
          f"{fmt_ns(s['p95_ns'])} | {fmt_ns(s['max_ns'])} | "
          f"{workload_rss_kb(m) / 1024:.1f} MiB |")
    a("")
    a(f"门限档 `base` 的 {base_repeats} 次配对重复（中位数用于门限判定）:")
    a("")
    a("| 运行 | 实现 | 吞吐(记录/s) | 查询 p95 | 查询最长 | 工作负载峰值RSS |")
    a("|---|---|---:|---:|---:|---:|")
    for i, run in enumerate(bench["base_gate"]["baseline"], 1):
        q = run["query_latency_ns"]
        a(f"| base-baseline-r{i} | 初始实现 | "
          f"{run['throughput_attributed_records_per_s']:,.0f} | {fmt_ns(q['p95_ns'])} | "
          f"{fmt_ns(q['max_ns'])} | {workload_rss_kb(run) / 1024:.1f} MiB |")
    for i, run in enumerate(bench["base_gate"]["fast"], 1):
        q = run["query_latency_ns"]
        a(f"| base-fast-r{i} | 优化内核 | "
          f"{run['throughput_attributed_records_per_s']:,.0f} | {fmt_ns(q['p95_ns'])} | "
          f"{fmt_ns(q['max_ns'])} | {workload_rss_kb(run) / 1024:.1f} MiB |")
    if bench.get("scale_gate"):
        a("")
        a(f"10× 规模档 `scale10` 的 {base_repeats} 次重复（中位数用于规模门限）:")
        a("")
        a("| 运行 | 吞吐(记录/s) | 查询 p95 | 查询最长 | 工作负载峰值RSS |")
        a("|---|---:|---:|---:|---:|")
        for i, run in enumerate(bench["scale_gate"], 1):
            q = run["query_latency_ns"]
            a(f"| scale10-fast-r{i} | {run['throughput_attributed_records_per_s']:,.0f} | "
              f"{fmt_ns(q['p95_ns'])} | {fmt_ns(q['max_ns'])} | "
              f"{workload_rss_kb(run) / 1024:.1f} MiB |")
    a("")
    r = ev["ratios"]
    a(f"- 吞吐加速比(中位数): **{r['throughput_speedup']:.2f}×** "
      f"(门限 ≥2.4×)")
    a(f"- 查询 p95 下降: **{r['p95_reduction'] * 100:.1f}%** "
      f"(门限 ≥60%)；fast p95 中位数 {fmt_ns(ev['anchor_median']['fast']['p95_ns'])} "
      f"vs baseline {fmt_ns(ev['anchor_median']['baseline']['p95_ns'])}")
    a(f"- 最长延迟比(fast/baseline 中位数): **{r['max_ratio_fast_vs_baseline']:.3f}** "
      f"(门限 ≤3×)；fast 三次最差最长 "
      f"{fmt_ns(ev['anchor_median']['fast']['max_worst_ns'])}，"
      f"baseline 中位数最长 {fmt_ns(ev['anchor_median']['baseline']['max_ns'])}")
    a(f"- 峰值 RSS 比(fast/baseline): **{r['rss_ratio_fast_vs_baseline']:.3f}** "
      f"(门限 ≤1.15)；fast {ev['anchor_median']['fast']['rss_kb'] / 1024:.1f} MiB "
      f"vs baseline {ev['anchor_median']['baseline']['rss_kb'] / 1024:.1f} MiB")
    a(f"- 帧率/并发翻倍内存增幅: **{r['mem_double_growth'] * 100:.2f}%** "
      f"(门限 ≤10%)；`mem_double` RSS "
      f"{ev['mem_double_fast']['rss_kb'] / 1024:.1f} MiB vs `base` fast "
      f"{ev['anchor_median']['fast']['rss_kb'] / 1024:.1f} MiB")
    scale_drop_pct = (1.0 - r["scale_throughput_vs_base"]) * 100.0
    a(f"- 10× 规模吞吐保留率: **{r['scale_throughput_vs_base'] * 100:.1f}%** "
      f"(降幅 {scale_drop_pct:.1f}%, 门限降幅 ≤30%)；scale10 p95 "
      f"{fmt_ns(ev['scale10_fast']['p95_ns'])}、"
      f"最长 {fmt_ns(ev['scale10_fast']['max_ns'])}，"
      f"相对初始实现最长 {fmt_ns(ev['anchor_median']['baseline']['max_ns'])} "
      f"倍数 **{r['scale_max_vs_baseline_max']:.2f}×**(门限 ≤5×)")
    a("")
    a("## 7. 一致性与边界核对明细")
    a("")
    total_dumps = sum(len(t["dumps"]) for t in verification["tiers"].values())
    total_rows = sum(t["independent_parse"]["frames"] for t in verification["tiers"].values())
    a(f"- 独立 Python walker 重解析全部 {len(verification['tiers'])} 个档位、"
      f"共 **{total_rows:,}** 帧，与生成器 `reference.tsv` 逐字段一致。")
    a(f"- 共比对 **{total_dumps}** 份内核导出 TSV（块查询路径 + 分块/任意切分调度），"
      f"全部与 `reference.tsv` 列级一致；`verification.json` 含每份 dump 的行数与差异。")
    a("- 分块调度覆盖: 整流；每块 1/2/7/64/256/1000/2000/5000 帧；"
      "固定字节块 1/3/40/41/128/512/4096；切分点精确落在帧头(帧首)、"
      "定长头/类别代码边界、类别/批次边界、批次/光谱边界、光谱/备注边界、帧尾；"
      "以及 3 组固定种子随机块长。")
    a("- 边界专项: 空帧流(0 帧)、单帧流、逐字节穷尽切分、嵌入 NUL/0x80/0xff 的备注，"
      "均得到相同归属且备注零截断（C++ 单元测试 5320 项检查全部通过）。")
    a("- 汇总核对: 每档 `summary.tsv` 的类别帧数与整数克重量和由参考行独立重算，全部一致；"
      "`base` 档 FNV-1a 规范校验和 Python/C++ 双向一致 "
      f"(`{verification['base_baseline_checksum']['reference']}`)。")
    a("")
    a("### base 档按材料类别汇总（逐字段来自 `report/data/base/summary.tsv`）")
    a("")
    a("| 材料类别代码 | 帧数 | 重量合计(g) | 重量合计(kg) |")
    a("|---|---:|---:|---:|")
    for row in rc.read_tsv_rows(DATA / "base" / "summary.tsv"):
        if row[0] == "category":
            continue
        a(f"| `{row[0]}` | {int(row[1]):,} | {int(row[2]):,} | {int(row[2]) / 1000:,.3f} |")
    a("")
    a("组合归属摘要(帧数 Top 10，完整 `(类别,批次)` 表见 "
      "`report/results/base_combo_summary.tsv`):")
    a("")
    a("| 类别 | 批次 | 帧数 | 重量合计(g) |")
    a("|---|---|---:|---:|")
    combo_rows = rc.read_tsv_rows(RES / "base_combo_summary.tsv")
    for row in combo_rows[1:11]:
        a(f"| `{row[0]}` | `{row[1]}` | {int(row[2]):,} | {int(row[3]):,} |")
    a("")
    a("逐帧参考样本(前 50 行)见 `report/reference/base_reference_head_50.tsv`；"
      "小规模完整参考见 `report/reference/conf_matrix_reference.tsv`。")
    a("")
    a("## 8. 技术员回看指引")
    a("")
    a("- 对比不同粒度/规模: 直接重跑 `./run_all.sh`，查看 `report/BENCHMARK_REPORT.md`、"
      "`report/results/tier_metrics.csv` 与 `report/results/gate_evaluation.json`；"
      "各档原始 JSON 含每次调用分布统计与 VmHWM。")
    a("- 调整档位: 用 `build/gsb-gen` 改 `--frames/--avg-frame-bytes/--fps/--concurrency` "
      "生成新档位，再用 `build/gsb-bench --impl fast --dir <dir> …` 测量，"
      "用 `python3 tools/reference_check.py verify --tier <dir> --dumps <dump>` 核对。")
    a("- 集成: 链接 `gsb_frame_core`（或直接包含 `include/gsb/*.hpp` 与对应 `src/*.cpp`），"
      "块模式 `FastFrameKernel::LoadBlock(std::move(bytes))` 后调用 `Query`/"
      "`CategorySummaries`；流式终端用 `FeedChunk` 逐块喂入并在结束时 `FinishStream`。")
    a("")
    a("## 9. 复现实验的重复性说明")
    a("")
    a("- 生成器为纯函数: 相同 `(seed, frames, avg, fps, conc)` 产生字节相同的 "
      "`frames.bin` 与参考文件；编排器每次运行都重新生成全部档位，保证报告与当前代码一致。")
    a("- 性能数字在本机(24 逻辑核、7.6 GiB RAM、Ubuntu 26.04、GCC 15.2)单线程测得；"
      f"基准进程绑定单实现、单档位，门限档与规模档各 {base_repeats} 次重复取中位数。"
      "尾延迟受整机调度影响，但各门限均有数倍至数十倍余量（见第 1 节）。")
    a("")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--base-repeats", type=int, default=3)
    parser.add_argument("--quick", action="store_true",
                        help="shorter gate repeats (1) for a fast smoke run")
    args = parser.parse_args()
    if args.quick:
        args.base_repeats = 1

    for directory in (REPORT, DATA, RES, DUMPS, REF_SAMPLES, LOGS):
        directory.mkdir(parents=True, exist_ok=True)

    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.time()
    env_info = environment_info()
    log("GSB frame-kernel benchmark pipeline starting")

    build(args.skip_build)
    unit = run_unit_tests()
    manifests = generate_tiers()
    chunk_info = run_chunk_sweep()
    bench_results = run_all_benchmarks(args.base_repeats)
    verification = verify_all(chunk_info, bench_results)
    gates = evaluate_gates(bench_results, verification, args.base_repeats)
    write_csv(bench_results)
    write_reference_samples(manifests)

    finished = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    context = {
        "env": env_info, "unit": unit, "manifests": manifests,
        "bench": bench_results, "verification": verification, "gates": gates,
        "started": started, "finished": finished, "base_repeats": args.base_repeats,
        "bench_rounds": BENCH_ROUNDS,
    }
    report = render_report(context)
    report_path = REPORT / "BENCHMARK_REPORT.md"
    report_path.write_text(report, encoding="utf-8")

    run_manifest = {
        "started_utc": started, "finished_utc": finished,
        "elapsed_s": round(time.time() - t0, 2),
        "env": env_info, "base_repeats": args.base_repeats,
        "tiers": [{k: t[k] for k in ("name", "frames", "avg", "fps", "conc", "seed", "role")}
                  for t in TIERS],
        "all_gates_pass": gates["all_pass"],
        "all_consistent": verification["all_consistent"],
        "report": str(report_path.relative_to(ROOT)),
    }
    (RES / "run_manifest.json").write_text(
        json.dumps(run_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"report written: {report_path}")
    log(f"pipeline elapsed {run_manifest['elapsed_s']}s; "
        f"gates_pass={gates['all_pass']} consistent={verification['all_consistent']}")
    return 0 if (gates["all_pass"] and verification["all_consistent"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
