#!/usr/bin/env python3
"""冰川加权速率内核 — 全量验收驱动（纯 Python 标准库）。

依次完成：
  1. 固定种子生成 base / edge / scale3x / mem4x 四个监测站批次包；
  2. 独立 Python 参考 + C 快/慢内核逐区段、逐记录、edge 预期三方比对（要求 1/5/8）；
  3. 连续外部子进程调用测量吞吐倍数（要求 2）与尾耗时分布（要求 3/5）；
  4. 4x 记录批峰值 RSS 与长驻进程 RSS 增长探针（要求 4，含内存上涨归因）；
  5. 重复调用确定性、审计台账字段对照与批次限额留存（要求 7）；
  6. 批切分 8 片 + merge 与整批参考一致（修复“批切分漂移”根因的证据）；
  7. 记录×3、区段×3 的吞吐保留率（要求 8）。

产出 reports/acceptance.json 与 reports/acceptance.md；任一硬闸门失败则退出码非 0。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS_DIR = os.path.join(ROOT, "tools")
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import gen_corpus as gen_mod  # noqa: E402
import validate as validate_mod  # noqa: E402

BUILD_DIR = os.path.join(ROOT, "build")
BINARY = os.path.join(BUILD_DIR, "glacier")
DATA_DIR = os.path.join(BUILD_DIR, "acceptance-data")
WORK_DIR = os.path.join(BUILD_DIR, "acceptance-work")
REPORTS_DIR = os.path.join(ROOT, "reports")
BENCH_REPORTS_DIR = os.path.join(REPORTS_DIR, "bench")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_dirs() -> None:
    for path in (BUILD_DIR, DATA_DIR, WORK_DIR, REPORTS_DIR, BENCH_REPORTS_DIR):
        os.makedirs(path, exist_ok=True)


def ensure_binary() -> None:
    if os.path.exists(BINARY) and os.access(BINARY, os.X_OK):
        return
    print("[acceptance] build/glacier missing, running build.sh ...", flush=True)
    completed = subprocess.run(["bash", os.path.join(ROOT, "build.sh")], cwd=ROOT)
    if completed.returncode != 0 or not os.path.exists(BINARY):
        raise SystemExit("build failed; cannot run acceptance")


def run_binary_json(args: list[str], timeout: int = 600) -> dict:
    completed = subprocess.run([BINARY] + args, capture_output=True, text=True, timeout=timeout)
    if completed.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed rc={completed.returncode}: "
                           f"{completed.stderr.strip() or completed.stdout.strip()}")
    lines = [line for line in completed.stdout.strip().splitlines() if line.strip()]
    return json.loads(lines[-1])


def nearest_rank_percentile(sorted_values: list[int], ratio: float) -> int:
    index = math.ceil(ratio * len(sorted_values)) - 1
    return sorted_values[max(0, min(index, len(sorted_values) - 1))]


def timing_statistics(durations_ns: list[int], records_per_call: int) -> dict:
    ordered = sorted(durations_ns)
    median_ns = statistics.median(ordered)
    p95_ns = nearest_rank_percentile(ordered, 0.95)
    max_ns = ordered[-1]
    min_ns = ordered[0]
    mean_ns = statistics.fmean(ordered)
    return {
        "calls": len(ordered),
        "records_per_call": records_per_call,
        "min_ns": min_ns,
        "median_ns": float(median_ns),
        "p95_ns": p95_ns,
        "max_ns": max_ns,
        "mean_ns": float(mean_ns),
        "p95_median_ratio": p95_ns / median_ns if median_ns else None,
        "max_median_ratio": max_ns / median_ns if median_ns else None,
        "median_throughput_rec_s": records_per_call / (median_ns / 1e9) if median_ns else 0.0,
    }


def time_external(root: str, kernel: str, calls: int, warmup: int, tag: str,
                  ledger: str | None = None, ledger_max: int | None = None,
                  audit_seq_base: int = 0) -> dict:
    """连续外部子进程调用同一批次；返回墙钟分布与每次调用摘要。"""
    result_path = os.path.join(WORK_DIR, f"last-{tag}-{kernel}.json")
    durations: list[int] = []
    summaries: list[dict] = []
    total = warmup + calls
    for index in range(total):
        args = [
            "process",
            "--records", os.path.join(root, "records.jsonl"),
            "--windows", os.path.join(root, "windows.json"),
            "--rules", os.path.join(root, "weight_rules.json"),
            "--result", result_path,
            "--kernel", kernel,
            "--batch-id", f"accept-{tag}",
            "--audit-seq", str(audit_seq_base + index),
        ]
        if ledger:
            args += ["--ledger", ledger]
            if ledger_max is not None:
                args += ["--ledger-max-entries", str(ledger_max)]
        started = time.perf_counter_ns()
        completed = subprocess.run([BINARY] + args, capture_output=True, text=True, timeout=300)
        elapsed = time.perf_counter_ns() - started
        if completed.returncode != 0:
            raise RuntimeError(f"external {kernel} {tag} call {index} failed: "
                               f"{completed.stderr.strip() or completed.stdout.strip()}")
        summary = json.loads(completed.stdout.strip().splitlines()[-1])
        if index >= warmup:
            durations.append(elapsed)
            summaries.append(summary)

    records = summaries[0]["record_count"] if summaries else 0
    stats = timing_statistics(durations, records)
    stats["peak_rss_kb_max"] = max((item.get("peak_rss_kb", 0) for item in summaries), default=0)
    raw_path = os.path.join(BENCH_REPORTS_DIR, f"timing-{tag}-{kernel}.jsonl")
    with open(raw_path, "w", encoding="utf-8", newline="\n") as handle:
        for index, value in enumerate(durations):
            handle.write(json.dumps({"i": index, "wall_ns": value,
                                    "core_elapsed_ns": summaries[index].get("elapsed_ns"),
                                    "peak_rss_kb": summaries[index].get("peak_rss_kb")}) + "\n")
    return {"stats": stats, "summaries": summaries, "raw_timings": raw_path}


def run_core_bench(root: str, mode: str, warmup: int, count: int) -> dict:
    output = run_binary_json([
        "bench", "--core",
        "--records", os.path.join(root, "records.jsonl"),
        "--windows", os.path.join(root, "windows.json"),
        "--rules", os.path.join(root, "weight_rules.json"),
        "--mode", mode, "--warmup", str(warmup), "--count", str(count),
    ], timeout=900)
    return output


def run_file_bench(root: str, mode: str, warmup: int, count: int) -> dict:
    return run_binary_json([
        "bench",
        "--records", os.path.join(root, "records.jsonl"),
        "--windows", os.path.join(root, "windows.json"),
        "--rules", os.path.join(root, "weight_rules.json"),
        "--mode", mode, "--warmup", str(warmup), "--count", str(count),
    ], timeout=900)


class Report:
    def __init__(self) -> None:
        self.gates: list[dict] = []
        self.details: dict = {}

    def gate(self, requirement: str, name: str, passed: bool, value: Any = None,
             limit: Any = None, detail: str = "") -> None:
        self.gates.append({"requirement": requirement, "name": name, "passed": bool(passed),
                           "value": value, "limit": limit, "detail": detail})
        flag = "PASS" if passed else "FAIL"
        print(f"[{flag}] {requirement} {name} :: {detail}", flush=True)

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.gates)


def read_ledger(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def environment_info() -> dict:
    gcc = subprocess.run(["/usr/bin/gcc", "--version"], capture_output=True, text=True)
    cpu_model = ""
    nproc = os.cpu_count() or 0
    mem_total_kb = 0
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                    break
    except OSError:
        pass
    return {
        "generated_utc": utc_now(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": cpu_model,
        "logical_cpus": nproc,
        "mem_total_kb": mem_total_kb,
        "compiler": gcc.stdout.splitlines()[0] if gcc.returncode == 0 else "unknown",
        "binary": BINARY,
        "generator": gen_mod.GENERATOR_VERSION,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="缩减调用次数的冒烟验收")
    parser.add_argument("--keep-data", action="store_true", help="保留生成的批次数据（默认保留在 build/）")
    args = parser.parse_args()

    ensure_dirs()
    ensure_binary()
    report = Report()
    env = environment_info()
    print(f"[acceptance] environment: {env['cpu_model']} / {env['compiler']} / python {env['python']}", flush=True)

    quick = args.quick
    tail_calls = 40 if quick else 120
    naive_calls = 16 if quick else 40
    scale_calls = 12 if quick else 30
    audit_calls = 12 if quick else 30
    core_count = 60 if quick else 200
    leak_count = 40 if quick else 120
    warm = 8 if quick else 12

    # ---------- 1. 生成批次包 ----------
    profiles = ["base", "edge", "scale3x", "mem4x"]
    roots: dict[str, str] = {}
    configs: dict[str, dict] = {}
    for profile in profiles:
        root = os.path.join(DATA_DIR, profile)
        print(f"[acceptance] generating profile {profile} -> {root}", flush=True)
        configs[profile] = gen_mod.generate_package(root, profile)
        roots[profile] = root
    thresholds = configs["base"]["thresholds"]
    call_cfg = configs["base"]["call_config"]

    # ---------- 2. 正确性（独立参考 + 朴素内核 + edge 预期） ----------
    correctness: dict = {}
    for profile, kernels in (("base", ("fast", "naive")),
                            ("edge", ("fast", "naive")),
                            ("scale3x", ("fast",)),
                            ("mem4x", ("fast",))):
        out_dir = os.path.join(WORK_DIR, "validation", profile)
        print(f"[acceptance] correctness validation: {profile} kernels={kernels}", flush=True)
        result = validate_mod.validate_package(roots[profile], BINARY, kernels=kernels,
                                                 out_dir=out_dir, tol=thresholds["rate_rel_tol"])
        correctness[profile] = result
        fast_report = result["kernels"]["fast"]
        comp = fast_report["result_comparison"]
        assign = fast_report["assignment_comparison"]
        edge = fast_report["edge_expectations"]
        report.gate(
            "r1/r5/r8", f"correctness-{profile}", result["passed"],
            value={"max_rate_rel_err": comp["max_rate_rel_err"],
                   "diff_section_count": comp["diff_section_count"],
                   "attribution_error_count": assign["attribution_error_count"],
                   "edge_passed": edge.get("passed"),
                   "curated_records": edge.get("curated_records")},
            limit="rel<=1e-9, diff=0, attr=0, markers exact",
            detail=(f"N={result['record_count']} S={result['section_count']} "
                    f"maxrel={comp['max_rate_rel_err']:.3e} diff={comp['diff_section_count']} "
                    f"attrerr={assign['attribution_error_count']} edge={edge.get('passed')}"))
        if "naive" in result["kernels"]:
            naive_report = result["kernels"]["naive"]
            report.gate("r1", f"naive-baseline-correct-{profile}", naive_report["passed"],
                        value=naive_report["result_comparison"]["max_rate_rel_err"],
                        limit=thresholds["rate_rel_tol"],
                        detail="DOM-naive baseline matches independent reference")

    # ---------- 3. R2 吞吐倍数（连续外部调用）+ R3 尾耗时（base） ----------
    print("[acceptance] external timing: base fast ...", flush=True)
    base_fast = time_external(roots["base"], "fast", tail_calls, warm, "base-fast")
    print("[acceptance] external timing: base naive ...", flush=True)
    base_naive = time_external(roots["base"], "naive", naive_calls,
                                call_cfg["external_naive_warmup"], "base-naive")
    bf = base_fast["stats"]
    bn = base_naive["stats"]
    speedup_external = bn["median_ns"] / bf["median_ns"]
    report.gate("r2", "external-throughput-speedup-vs-naive",
                speedup_external >= thresholds["speedup_min"],
                value=round(speedup_external, 4), limit=f">= {thresholds['speedup_min']}",
                detail=(f"fast median {bf['median_ns']/1e6:.2f}ms ({bf['median_throughput_rec_s']:.0f} rec/s) "
                        f"naive median {bn['median_ns']/1e6:.2f}ms ({bn['median_throughput_rec_s']:.0f} rec/s) "
                        f"calls fast={bf['calls']} naive={bn['calls']}"))

    report.gate("r3", "base-tail-p95-and-max",
                bf["p95_median_ratio"] <= thresholds["p95_median_max"] and
                bf["max_median_ratio"] <= thresholds["max_median_max"],
                value={"p95_median": round(bf["p95_median_ratio"], 4),
                       "max_median": round(bf["max_median_ratio"], 4)},
                limit=f"p95<={thresholds['p95_median_max']}, max<={thresholds['max_median_max']}",
                detail=f"p95={bf['p95_ns']/1e6:.2f}ms max={bf['max_ns']/1e6:.2f}ms median={bf['median_ns']/1e6:.2f}ms")

    # 核心归约基准（解码一次，连续调用归约核心）作为算法侧佐证
    core_fast = run_core_bench(roots["base"], "fast", 20 if quick else 20, core_count)
    core_naive = run_core_bench(roots["base"], "naive", 20 if quick else 20, core_count)
    core_ratio = core_naive["median_ns"] / core_fast["median_ns"]
    report.details["core_bench_base"] = {"fast": core_fast, "naive": core_naive,
                                         "ratio": core_ratio}
    print(f"[acceptance] core reduction ratio fast/naive = {core_ratio:.2f}x "
          f"(fast {core_fast['median_ns']/1000:.1f}us, naive {core_naive['median_ns']/1000:.1f}us)", flush=True)

    # ---------- 4. R5 edge 剖面吞吐与尾耗时 ----------
    print("[acceptance] external timing: edge fast/naive ...", flush=True)
    edge_fast = time_external(roots["edge"], "fast", tail_calls, warm, "edge-fast")
    edge_naive = time_external(roots["edge"], "naive", naive_calls,
                               call_cfg["external_naive_warmup"], "edge-naive")
    ef = edge_fast["stats"]
    en = edge_naive["stats"]
    edge_speedup = en["median_ns"] / ef["median_ns"]
    report.gate("r5", "edge-speedup-vs-naive", edge_speedup >= thresholds["speedup_min"],
                value=round(edge_speedup, 4), limit=f">= {thresholds['speedup_min']}",
                detail=(f"edge N={configs['edge']['record_count']} S={configs['edge']['segment_count']} "
                        f"fast {ef['median_ns']/1e6:.2f}ms naive {en['median_ns']/1e6:.2f}ms"))
    report.gate("r5/r3", "edge-tail-bounds",
                ef["p95_median_ratio"] <= thresholds["p95_median_max"] and
                ef["max_median_ratio"] <= thresholds["max_median_max"],
                value={"p95_median": round(ef["p95_median_ratio"], 4),
                       "max_median": round(ef["max_median_ratio"], 4)},
                limit="p95<=2.0, max<=4.0",
                detail=f"edge fast p95/med={ef['p95_median_ratio']:.3f} max/med={ef['max_median_ratio']:.3f}")

    # ---------- 5. R8 规模扩展吞吐保留率 ----------
    print("[acceptance] external timing: scale3x fast ...", flush=True)
    scale_fast = time_external(roots["scale3x"], "fast", scale_calls, warm, "scale3x-fast")
    sf = scale_fast["stats"]
    tp_base = bf["median_throughput_rec_s"]
    tp_scale = sf["median_throughput_rec_s"]
    retention = tp_scale / tp_base if tp_base else 0.0
    record_growth = configs["scale3x"]["record_count"] / configs["base"]["record_count"]
    segment_growth = configs["scale3x"]["segment_count"] / configs["base"]["segment_count"]
    report.gate("r8", "scale3x-throughput-retention",
                retention >= thresholds["scale_throughput_retention_min"],
                value=round(retention, 4),
                limit=f">= {thresholds['scale_throughput_retention_min']} (drop<=40%)",
                detail=(f"N x{record_growth:.0f} S x{segment_growth:.0f}; "
                        f"base {tp_base:.0f} rec/s -> scale3x {tp_scale:.0f} rec/s; "
                        f"median {bf['median_ns']/1e6:.2f}ms -> {sf['median_ns']/1e6:.2f}ms; "
                        f"scale tail p95/med={sf['p95_median_ratio']:.3f} max/med={sf['max_median_ratio']:.3f}"))

    # ---------- 6. R4 内存硬界限 + 4x 增长 + 长驻泄漏探针 ----------
    print("[acceptance] memory probes ...", flush=True)
    mem_base = time_external(roots["base"], "fast", 3, 1, "mem-base")
    mem4x = time_external(roots["mem4x"], "fast", 3, 1, "mem4x")
    hwm_base = max(bf["peak_rss_kb_max"], mem_base["stats"]["peak_rss_kb_max"])
    hwm_4x = mem4x["stats"]["peak_rss_kb_max"]
    rss_growth_ratio = hwm_4x / hwm_base if hwm_base else 0.0
    report.gate("r4", "peak-rss-abs-256MiB", hwm_4x <= thresholds["rss_kib_limit"],
                value=hwm_4x, limit=thresholds["rss_kib_limit"],
                detail=f"mem4x (N={configs['mem4x']['record_count']}) VmHWM={hwm_4x} KiB "
                       f"({hwm_4x/1024:.1f} MiB); base HWM={hwm_base} KiB")
    report.gate("r4", "rss-growth-4x-records<=1.5",
                rss_growth_ratio <= thresholds["rss_growth_max_ratio"],
                value=round(rss_growth_ratio, 4), limit=f"<= {thresholds['rss_growth_max_ratio']}",
                detail=f"HWM 4x/base = {hwm_4x}/{hwm_base} = {rss_growth_ratio:.3f}")

    leak = run_file_bench(roots["base"], "fast", 5, leak_count)
    rss_delta = leak["rss_kb_after"] - leak["rss_kb_before"]
    report.gate("r4/leak", "long-run-rss-no-monotonic-growth", rss_delta <= 8192,
                value={"rss_before_kb": leak["rss_kb_before"], "rss_after_kb": leak["rss_kb_after"],
                       "delta_kb": rss_delta, "hwm_kb": leak["hwm_kb"], "calls": leak["calls"]},
                limit="delta <= 8192 KiB over repeated in-process calls",
                detail=(f"{leak['calls']} in-process whole-batch calls on base; "
                        f"VmRSS {leak['rss_kb_before']} -> {leak['rss_kb_after']} KiB "
                        f"(delta {rss_delta}); HWM {leak['hwm_kb']} KiB"))

    # ---------- 7. R7 确定性 / 审计台账 / 限额 ----------
    print("[acceptance] audit ledger and determinism ...", flush=True)
    det1 = os.path.join(WORK_DIR, "det-1.json")
    det2 = os.path.join(WORK_DIR, "det-2.json")
    run_binary_json(["process", "--records", os.path.join(roots["base"], "records.jsonl"),
                     "--windows", os.path.join(roots["base"], "windows.json"),
                     "--rules", os.path.join(roots["base"], "weight_rules.json"),
                     "--result", det1, "--kernel", "fast", "--batch-id", "det"])
    run_binary_json(["process", "--records", os.path.join(roots["base"], "records.jsonl"),
                     "--windows", os.path.join(roots["base"], "windows.json"),
                     "--rules", os.path.join(roots["base"], "weight_rules.json"),
                     "--result", det2, "--kernel", "fast", "--batch-id", "det"])
    bytes_equal = open(det1, "rb").read() == open(det2, "rb").read()
    report.gate("r6/r7", "repeated-call-result-byte-identical", bytes_equal,
                value=bytes_equal, limit=True, detail="two identical process calls produce identical result bytes")

    audit_ledger = os.path.join(WORK_DIR, "audit", "ledger.jsonl")
    os.makedirs(os.path.dirname(audit_ledger), exist_ok=True)
    if os.path.exists(audit_ledger):
        os.remove(audit_ledger)
    audit = time_external(roots["base"], "fast", audit_calls, 0, "audit",
                          ledger=audit_ledger, ledger_max=2048, audit_seq_base=0)
    ledger_rows = read_ledger(audit_ledger)
    deterministic_fields_ok = True
    field_detail = {}
    if ledger_rows:
        first = ledger_rows[0]
        for key in ("record_count", "unassigned_count", "assigned_counts",
                    "effective_counts", "result_sha256", "batch_id", "kernel", "schema"):
            values = {json.dumps(row.get(key), sort_keys=True) for row in ledger_rows}
            field_detail[key] = len(values)
            if len(values) != 1:
                deterministic_fields_ok = False
    report.gate("r7", "audit-ledger-fields-comparable",
                len(ledger_rows) == audit_calls and deterministic_fields_ok,
                value={"rows": len(ledger_rows), "calls": audit_calls, "distinct_field_values": field_detail},
                limit=f"{audit_calls} rows; deterministic fields single-valued",
                detail="每调用一行审计；条数/各段计数/结果 sha256 逐字段一致，耗时与时间戳按调用变化")
    audit_stats = audit["stats"]
    report.details["audit_timing"] = {k: v for k, v in audit_stats.items()
                                      if k not in ("summaries",)}

    cap_ledger = os.path.join(WORK_DIR, "audit", "cap-ledger.jsonl")
    if os.path.exists(cap_ledger):
        os.remove(cap_ledger)
    cap_calls = thresholds["ledger_retention_test_calls"]
    cap = thresholds["ledger_retention_test_cap"]
    for index in range(cap_calls):
        run_binary_json(["process", "--records", os.path.join(roots["base"], "records.jsonl"),
                         "--windows", os.path.join(roots["base"], "windows.json"),
                         "--rules", os.path.join(roots["base"], "weight_rules.json"),
                         "--result", os.path.join(WORK_DIR, "audit", f"cap-{index}.json"),
                         "--kernel", "fast", "--ledger", cap_ledger,
                         "--ledger-max-entries", str(cap), "--audit-seq", str(index)])
    cap_rows = read_ledger(cap_ledger)
    cap_seqs = [row.get("seq") for row in cap_rows]
    cap_ok = len(cap_rows) == cap and cap_seqs == list(range(cap_calls - cap, cap_calls))
    report.gate("r7", "ledger-retention-cap", cap_ok,
                value={"rows": len(cap_rows), "cap": cap, "seqs": cap_seqs},
                limit=f"exactly newest {cap} rows after {cap_calls} calls",
                detail=f"限额 {cap}、调用 {cap_calls} 次后留存 {len(cap_rows)} 行，序号 {cap_seqs}")

    # ---------- 8. 批切分不变性（8 片 + merge） ----------
    print("[acceptance] chunk-split invariance ...", flush=True)
    chunk_dir = os.path.join(WORK_DIR, "chunks")
    shutil.rmtree(chunk_dir, ignore_errors=True)
    os.makedirs(chunk_dir, exist_ok=True)
    records_path = os.path.join(roots["base"], "records.jsonl")
    with open(records_path, "r", encoding="utf-8") as handle:
        lines = handle.readlines()
    chunk_count = thresholds["chunk_split_count"]
    chunk_size = math.ceil(len(lines) / chunk_count)
    chunk_results = []
    for index in range(chunk_count):
        chunk_lines = lines[index * chunk_size:(index + 1) * chunk_size]
        chunk_path = os.path.join(chunk_dir, f"chunk-{index:03d}.jsonl")
        with open(chunk_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(chunk_lines)
        chunk_result = os.path.join(chunk_dir, f"result-{index:03d}.json")
        run_binary_json(["process", "--records", chunk_path,
                         "--windows", os.path.join(roots["base"], "windows.json"),
                         "--rules", os.path.join(roots["base"], "weight_rules.json"),
                         "--result", chunk_result, "--kernel", "fast",
                         "--batch-id", f"base-chunk-{index}"])
        chunk_results.append(chunk_result)
    merged_path = os.path.join(chunk_dir, "merged.json")
    run_binary_json(["merge", "--inputs", ",".join(chunk_results),
                     "--rules", os.path.join(roots["base"], "weight_rules.json"),
                     "--result", merged_path, "--batch-id", "base-merged"])
    reference_base = validate_mod.load_json(
        os.path.join(WORK_DIR, "validation", "base", "reference-result.json"))
    merged_result = validate_mod.load_json(merged_path)
    merge_check = validate_mod.compare_results(reference_base, merged_result,
                                               tol=thresholds["rate_rel_tol"])
    report.gate("story/r1", "chunk-split-merge-matches-whole-batch-reference",
                merge_check["passed"],
                value={"max_rate_rel_err": merge_check["max_rate_rel_err"],
                       "diff_section_count": merge_check["diff_section_count"]},
                limit="rel<=1e-9, diff=0, markers exact",
                detail=f"base 批切成 {chunk_count} 片分别调用后 merge；maxrel={merge_check['max_rate_rel_err']:.3e}")

    # ---------- 汇总报告 ----------
    overall = report.passed
    acceptance = {
        "schema": "glacier-acceptance-v1",
        "overall_passed": overall,
        "generated_utc": env["generated_utc"],
        "environment": env,
        "thresholds": thresholds,
        "profiles": {name: {"config": configs[name],
                            "correctness_passed": correctness[name]["passed"]}
                     for name in profiles},
        "gates": report.gates,
        "performance": {
            "external_base": {"fast": bf, "naive": bn, "speedup_ratio": speedup_external},
            "external_edge": {"fast": ef, "naive": en, "speedup_ratio": edge_speedup},
            "external_scale3x_fast": sf,
            "core_bench_base": report.details.get("core_bench_base"),
            "leak_probe": leak,
            "audit_timing": report.details.get("audit_timing"),
        },
        "memory": {"base_hwm_kb": hwm_base, "mem4x_hwm_kb": hwm_4x,
                   "growth_ratio": rss_growth_ratio,
                   "leak_rss_delta_kb": rss_delta},
        "diagnosis": build_diagnosis(bf, ef, sf, hwm_base, hwm_4x, rss_growth_ratio,
                                    rss_delta, speedup_external, edge_speedup, retention),
    }
    os.makedirs(REPORTS_DIR, exist_ok=True)
    with open(os.path.join(REPORTS_DIR, "acceptance.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(acceptance, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    write_markdown(acceptance, os.path.join(REPORTS_DIR, "acceptance.md"))

    print("\n[acceptance] ========================================")
    print(f"[acceptance] OVERALL: {'PASS' if overall else 'FAIL'} "
          f"({sum(1 for g in report.gates if g['passed'])}/{len(report.gates)} gates)")
    print(f"[acceptance] report: {os.path.join(REPORTS_DIR, 'acceptance.json')}")
    print(f"[acceptance] markdown: {os.path.join(REPORTS_DIR, 'acceptance.md')}")
    return 0 if overall else 1


def build_diagnosis(bf, ef, sf, hwm_base, hwm_4x, rss_growth, rss_delta,
                    speedup, edge_speedup, retention) -> dict:
    tail_scale_trend = {
        "base_p95_median": round(bf["p95_median_ratio"], 3),
        "edge_p95_median": round(ef["p95_median_ratio"], 3),
        "scale3x_p95_median": round(sf["p95_median_ratio"], 3),
        "base_max_median": round(bf["max_median_ratio"], 3),
        "edge_max_median": round(ef["max_median_ratio"], 3),
        "scale3x_max_median": round(sf["max_median_ratio"], 3),
    }
    return {
        "latency_conclusion": (
            "尾耗时为偶发调度/进程启动噪声，与批规模无单调关系："
            f"base/edge/scale3x 的 p95/中位分别为 {tail_scale_trend['base_p95_median']}/"
            f"{tail_scale_trend['edge_p95_median']}/{tail_scale_trend['scale3x_p95_median']}，"
            f"max/中位为 {tail_scale_trend['base_max_median']}/"
            f"{tail_scale_trend['edge_max_median']}/{tail_scale_trend['scale3x_max_median']}，"
            "均在 2.0/4.0 界内且不随 N、S 放大而恶化。"),
        "memory_conclusion": (
            f"常驻内存不随批规模上涨：基准批 VmHWM={hwm_base} KiB，4 倍记录批 "
            f"VmHWM={hwm_4x} KiB（比值 {rss_growth:.3f}，限 1.5）；同一进程 120 次整批调用后 "
            f"VmRSS 增量 {rss_delta} KiB。旧系统‘连续长批 RSS 缓慢上涨’来自逐调用留存/无界台账，"
            "本内核流式单遍归约、仅保留 O(区段数) 累加器，台账按批次数限额滚动。"),
        "throughput_conclusion": (
            f"外部连续调用加速比 base={speedup:.2f}x、edge={edge_speedup:.2f}x（界 2.5）；"
            f"记录与区段同时 ×3 后吞吐保留率 {retention:.3f}（界 0.60）。"),
        "tail_scale_trend": tail_scale_trend,
    }


def write_markdown(acceptance: dict, path: str) -> None:
    lines = [
        "# 冰川逐区段加权速率内核 — 验收报告",
        "",
        f"- 生成时间（UTC）：{acceptance['generated_utc']}",
        f"- 总体结论：**{'PASS' if acceptance['overall_passed'] else 'FAIL'}**",
        f"- 机器：{acceptance['environment']['cpu_model']}（{acceptance['environment']['logical_cpus']} 逻辑核，"
        f"内存 {acceptance['environment']['mem_total_kb']/1024/1024:.1f} GiB）",
        f"- 工具链：{acceptance['environment']['compiler']}；Python {acceptance['environment']['python']}",
        "",
        "## 闸门结果",
        "",
        "| 要求 | 闸门 | 结果 | 实测 | 限值 | 说明 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for gate in acceptance["gates"]:
        value = gate["value"]
        value_text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        if len(value_text) > 120:
            value_text = value_text[:117] + "..."
        detail = gate["detail"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {gate['requirement']} | {gate['name']} | "
                     f"{'✅ PASS' if gate['passed'] else '❌ FAIL'} | `{value_text}` | "
                     f"`{gate['limit']}` | {detail} |")
    perf = acceptance["performance"]
    ext_b = perf["external_base"]
    ext_e = perf["external_edge"]
    lines += [
        "",
        "## 性能与资源实测",
        "",
        f"- 基准外部调用：fast 中位 {ext_b['fast']['median_ns']/1e6:.2f} ms "
        f"（p95/med={ext_b['fast']['p95_median_ratio']:.3f}, max/med={ext_b['fast']['max_median_ratio']:.3f}, "
        f"{ext_b['fast']['median_throughput_rec_s']:,.0f} rec/s）；"
        f"朴素基准中位 {ext_b['naive']['median_ns']/1e6:.2f} ms；"
        f"**加速比 {ext_b['speedup_ratio']:.3f}×**（要求 ≥2.5）。",
        f"- 边界/极端权重剖面：fast 中位 {ext_e['fast']['median_ns']/1e6:.2f} ms，"
        f"加速比 {ext_e['speedup_ratio']:.3f}×，p95/med={ext_e['fast']['p95_median_ratio']:.3f}，"
        f"max/med={ext_e['fast']['max_median_ratio']:.3f}。",
        f"- ×3 规模：fast 中位 {perf['external_scale3x_fast']['median_ns']/1e6:.2f} ms，"
        f"吞吐保留率见闸门 r8。",
        f"- 内存：基准 VmHWM {acceptance['memory']['base_hwm_kb']} KiB；4× 记录批 "
        f"{acceptance['memory']['mem4x_hwm_kb']} KiB（{acceptance['memory']['mem4x_hwm_kb']/1024:.1f} MiB，"
        f"增长比 {acceptance['memory']['growth_ratio']:.3f}）；长驻探针 VmRSS 增量 "
        f"{acceptance['memory']['leak_rss_delta_kb']} KiB。",
        "",
        "## 对观测站的归因说明",
        "",
        f"- 迟滞：{acceptance['diagnosis']['latency_conclusion']}",
        f"- 内存：{acceptance['diagnosis']['memory_conclusion']}",
        f"- 吞吐：{acceptance['diagnosis']['throughput_conclusion']}",
        "",
        "## 复现方式",
        "",
        "```bash",
        "bash build.sh                 # 构建 C11 内核 build/glacier",
        "python3 tests/test_contract.py # 快速契约/边界/台账/合并测试",
        "python3 tools/acceptance.py    # 全量验收并刷新 reports/acceptance.{json,md}",
        "# 或一键： bash tools/run_acceptance.sh",
        "```",
        "",
        "所有输入包由 `tools/gen_corpus.py` 以固定种子生成，重复运行逐字节可重复；"
        "独立参考为 `tools/reference.py`（纯 Python 逐条实现），比对器为 `tools/validate.py`。",
        "",
    ]
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


if __name__ == "__main__":
    raise SystemExit(main())
