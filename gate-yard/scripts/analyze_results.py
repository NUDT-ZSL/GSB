#!/usr/bin/env python3
import argparse
import csv
import json
import math
import os
import sys


def percentile(values, percent):
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percent
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def load_rows(csv_path):
    with open(csv_path, "r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def determine_window(args, summary, rows):
    if args.repair_event:
        event = load_json(args.repair_event)
        if not event or "repair_effective_mono_ns" not in event:
            raise SystemExit(f"Invalid repair event: {args.repair_event}")
        start = int(event["repair_effective_mono_ns"]) + int(args.post_repair_warmup_seconds * 1_000_000_000)
        end = start + int(args.post_repair_window_seconds * 1_000_000_000)
        return start, end, f"repair+{args.post_repair_warmup_seconds}s..+{args.post_repair_warmup_seconds + args.post_repair_window_seconds}s"

    if args.window_start_mono_ns is not None and args.window_end_mono_ns is not None:
        return int(args.window_start_mono_ns), int(args.window_end_mono_ns), "explicit"

    run_start = None
    duration = args.duration_seconds
    if summary:
        run_start = summary.get("run_start_mono_ns")
        duration = summary.get("duration_seconds", duration)
    if run_start is None and rows:
        run_start = min(parse_int(row.get("start_mono_ns")) for row in rows)
    if run_start is None:
        raise SystemExit("Cannot determine analysis window")
    run_start = int(run_start)
    duration_ns = int(duration) * 1_000_000_000
    if args.window_last_seconds is not None:
        window_ns = int(args.window_last_seconds * 1_000_000_000)
        end = run_start + duration_ns
        start = end - window_ns
        return start, end, f"last_{args.window_last_seconds:g}s"

    warmup_ns = int(args.warmup_seconds * 1_000_000_000)
    window_ns = int(args.window_seconds * 1_000_000_000)
    start = run_start + warmup_ns
    end = start + window_ns
    return start, end, f"warmup_{args.warmup_seconds:g}s+{args.window_seconds:g}s"


def analyze_cpu(cpu_csv, window_start, window_end):
    if not cpu_csv or not os.path.exists(cpu_csv):
        return None
    samples = []
    with open(cpu_csv, "r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            mono = parse_int(row.get("sample_mono_ns"))
            if mono < window_start or mono > window_end:
                continue
            samples.append({
                "machine_busy_pct": float(row.get("machine_busy_pct", "") or 0.0),
                "server_cpu_pct_cores": float(row.get("server_cpu_pct_cores", "") or 0.0),
                "client_cpu_pct_cores": float(row.get("client_cpu_pct_cores", "") or 0.0),
                "sample_mono_ns": mono,
            })
    if not samples:
        return None
    machine = [sample["machine_busy_pct"] for sample in samples]
    server = [sample["server_cpu_pct_cores"] for sample in samples if sample["server_cpu_pct_cores"] > 0]
    client = [sample["client_cpu_pct_cores"] for sample in samples if sample["client_cpu_pct_cores"] > 0]
    return {
        "samples": len(samples),
        "machine_cpu_pct_avg": round(sum(machine) / len(machine), 3),
        "machine_cpu_pct_max": round(max(machine), 3),
        "server_cpu_cores_avg": round(sum(server) / len(server), 4) if server else 0.0,
        "server_cpu_cores_max": round(max(server), 4) if server else 0.0,
        "client_cpu_cores_avg": round(sum(client) / len(client), 4) if client else 0.0,
    }


def analyze(args):
    rows = load_rows(args.csv)
    summary = load_json(args.summary)
    window_start, window_end, window_name = determine_window(args, summary, rows)
    window_seconds = (window_end - window_start) / 1_000_000_000.0

    window_rows = [
        row for row in rows
        if window_start <= parse_int(row.get("start_mono_ns")) < window_end
    ]
    query_rows = [row for row in window_rows if parse_int(row.get("op")) == 1]
    schedule_rows = [row for row in window_rows if parse_int(row.get("op")) == 2]

    query_latency_ms = [parse_int(row.get("latency_ns")) / 1_000_000.0 for row in query_rows]
    all_latency_ms = [parse_int(row.get("latency_ns")) / 1_000_000.0 for row in window_rows]
    query_ok = [row for row in query_rows if row.get("error") == "ok" and row.get("verify_ok") == "1"]
    query_failed = [row for row in query_rows if row.get("error") != "ok" or row.get("verify_ok") != "1"]

    query_wait_us = [parse_int(row.get("server_lock_wait_us")) for row in query_rows]
    schedule_latency_ms = [parse_int(row.get("latency_ns")) / 1_000_000.0 for row in schedule_rows]

    whole_errors = [row for row in rows if row.get("error") != "ok" or row.get("verify_ok") != "1"]
    error_counts = {}
    for row in whole_errors:
        key = row.get("error", "unknown")
        error_counts[key] = error_counts.get(key, 0) + 1

    cpu = analyze_cpu(args.cpu_csv, window_start, window_end)
    result = {
        "label": args.label or (summary or {}).get("label", os.path.basename(args.csv)),
        "csv": os.path.abspath(args.csv),
        "summary": os.path.abspath(args.summary) if args.summary else None,
        "window": {
            "name": window_name,
            "start_mono_ns": window_start,
            "end_mono_ns": window_end,
            "duration_seconds": window_seconds,
        },
        "records_total_window": len(window_rows),
        "query_records_window": len(query_rows),
        "schedule_records_window": len(schedule_rows),
        "query_qps": round(len(query_rows) / window_seconds, 3) if window_seconds > 0 else 0.0,
        "query_latency_ms": {
            "min": round(min(query_latency_ms), 6) if query_latency_ms else None,
            "p50": round(percentile(query_latency_ms, 0.50), 6) if query_latency_ms else None,
            "p95": round(percentile(query_latency_ms, 0.95), 6) if query_latency_ms else None,
            "p99": round(percentile(query_latency_ms, 0.99), 6) if query_latency_ms else None,
            "p999": round(percentile(query_latency_ms, 0.999), 6) if query_latency_ms else None,
            "max": round(max(query_latency_ms), 6) if query_latency_ms else None,
        },
        "all_request_latency_ms": {
            "p99": round(percentile(all_latency_ms, 0.99), 6) if all_latency_ms else None,
            "max": round(max(all_latency_ms), 6) if all_latency_ms else None,
        },
        "query_server_lock_wait_us": {
            "p99": round(percentile(query_wait_us, 0.99), 3) if query_wait_us else None,
            "max": max(query_wait_us) if query_wait_us else None,
        },
        "schedule_latency_ms": {
            "count": len(schedule_latency_ms),
            "p99": round(percentile(schedule_latency_ms, 0.99), 3) if schedule_latency_ms else None,
            "max": round(max(schedule_latency_ms), 3) if schedule_latency_ms else None,
        },
        "query_verified_window": len(query_ok),
        "query_failed_window": len(query_failed),
        "whole_csv_records": len(rows),
        "whole_failed_records": len(whole_errors),
        "error_counts": error_counts,
        "client_counters": {
            "reset_count": (summary or {}).get("reset_count"),
            "interrupt_count": (summary or {}).get("interrupt_count"),
            "mismatch_count": (summary or {}).get("mismatch_count"),
        },
        "cpu": cpu,
    }
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2, sort_keys=True)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return result


def main():
    parser = argparse.ArgumentParser(description="Analyze gate client per-request CSV")
    parser.add_argument("--csv", required=True)
    parser.add_argument("--summary")
    parser.add_argument("--output")
    parser.add_argument("--label")
    parser.add_argument("--duration-seconds", type=float, default=120.0)
    parser.add_argument("--warmup-seconds", type=float, default=20.0)
    parser.add_argument("--window-seconds", type=float, default=100.0)
    parser.add_argument("--window-last-seconds", type=float)
    parser.add_argument("--window-start-mono-ns", type=int)
    parser.add_argument("--window-end-mono-ns", type=int)
    parser.add_argument("--repair-event")
    parser.add_argument("--post-repair-warmup-seconds", type=float, default=20.0)
    parser.add_argument("--post-repair-window-seconds", type=float, default=100.0)
    parser.add_argument("--cpu-csv")
    args = parser.parse_args()
    analyze(args)


if __name__ == "__main__":
    main()
