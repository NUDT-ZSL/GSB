#!/usr/bin/env python3
import argparse
import json
import os
import sys

P99_LIMIT_MS = 200.0
MAX_LIMIT_MS = 800.0
THROUGHPUT_RATIO_LIMIT = 0.90
CPU_RATIO_LIMIT = 1.30


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def cpu_value(metrics):
    cpu = metrics.get("cpu") or {}
    return cpu.get("machine_cpu_pct_avg")


def evaluate(baseline, fixed, continuity=None):
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    fixed_p99 = (fixed.get("query_latency_ms") or {}).get("p99")
    fixed_max = (fixed.get("query_latency_ms") or {}).get("max")
    base_qps = float(baseline.get("query_qps") or 0.0)
    fixed_qps = float(fixed.get("query_qps") or 0.0)
    base_cpu = cpu_value(baseline)
    fixed_cpu = cpu_value(fixed)

    add("fixed_p99_le_200ms", fixed_p99 is not None and fixed_p99 <= P99_LIMIT_MS,
        {"observed_ms": fixed_p99, "limit_ms": P99_LIMIT_MS})
    add("fixed_max_le_800ms", fixed_max is not None and fixed_max <= MAX_LIMIT_MS,
        {"observed_ms": fixed_max, "limit_ms": MAX_LIMIT_MS})

    qps_ratio = fixed_qps / base_qps if base_qps > 0 else None
    add("fixed_query_qps_ge_90pct_baseline",
        qps_ratio is not None and qps_ratio >= THROUGHPUT_RATIO_LIMIT,
        {"baseline_qps": base_qps, "fixed_qps": fixed_qps,
         "ratio": round(qps_ratio, 4) if qps_ratio is not None else None,
         "required_ratio": THROUGHPUT_RATIO_LIMIT})

    cpu_ratio = None
    if base_cpu is not None and fixed_cpu is not None and base_cpu > 0:
        cpu_ratio = fixed_cpu / base_cpu
    add("fixed_machine_cpu_le_130pct_baseline",
        cpu_ratio is not None and cpu_ratio <= CPU_RATIO_LIMIT,
        {"baseline_machine_cpu_pct": base_cpu, "fixed_machine_cpu_pct": fixed_cpu,
         "ratio": round(cpu_ratio, 4) if cpu_ratio is not None else None,
         "required_ratio": CPU_RATIO_LIMIT})

    counters = fixed.get("client_counters") or {}
    add("fixed_zero_resets", int(counters.get("reset_count") or 0) == 0,
        {"reset_count": counters.get("reset_count")})
    add("fixed_zero_interrupts", int(counters.get("interrupt_count") or 0) == 0,
        {"interrupt_count": counters.get("interrupt_count")})
    add("fixed_zero_mismatches", int(counters.get("mismatch_count") or 0) == 0,
        {"mismatch_count": counters.get("mismatch_count")})
    add("fixed_zero_window_query_failures", int(fixed.get("query_failed_window") or 0) == 0,
        {"query_failed_window": fixed.get("query_failed_window")})

    if continuity is not None:
        add("repair_inflight_responses_consistent",
            bool(continuity.get("all_verified")) and
            int(continuity.get("overlapping_requests") or 0) > 0,
            continuity)

    baseline_p99 = (baseline.get("query_latency_ms") or {}).get("p99")
    baseline_max = (baseline.get("query_latency_ms") or {}).get("max")
    add("baseline_reproduces_tail",
        baseline_p99 is not None and baseline_max is not None and
        (baseline_p99 >= 200.0 or baseline_max >= 800.0),
        {"baseline_p99_ms": baseline_p99, "baseline_max_ms": baseline_max})

    return {
        "pass": all(check["pass"] for check in checks),
        "thresholds": {
            "p99_ms": P99_LIMIT_MS,
            "max_ms": MAX_LIMIT_MS,
            "throughput_ratio": THROUGHPUT_RATIO_LIMIT,
            "cpu_ratio": CPU_RATIO_LIMIT,
        },
        "baseline": {
            "label": baseline.get("label"),
            "query_n": baseline.get("query_records_window"),
            "query_qps": baseline.get("query_qps"),
            "p99_ms": baseline_p99,
            "max_ms": baseline_max,
            "machine_cpu_pct_avg": base_cpu,
        },
        "fixed": {
            "label": fixed.get("label"),
            "query_n": fixed.get("query_records_window"),
            "query_qps": fixed_qps,
            "p99_ms": fixed_p99,
            "max_ms": fixed_max,
            "machine_cpu_pct_avg": fixed_cpu,
        },
        "ratios": {
            "query_qps_fixed_over_baseline": round(qps_ratio, 4) if qps_ratio is not None else None,
            "machine_cpu_fixed_over_baseline": round(cpu_ratio, 4) if cpu_ratio is not None else None,
            "p99_latency_fixed_over_baseline": round(fixed_p99 / baseline_p99, 6)
                if fixed_p99 is not None and baseline_p99 else None,
            "max_latency_fixed_over_baseline": round(fixed_max / baseline_max, 6)
                if fixed_max is not None and baseline_max else None,
        },
        "checks": checks,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--fixed", required=True)
    parser.add_argument("--continuity")
    parser.add_argument("--output")
    args = parser.parse_args()
    baseline = load(args.baseline)
    fixed = load(args.fixed)
    continuity = load(args.continuity) if args.continuity else None
    result = evaluate(baseline, fixed, continuity)
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
