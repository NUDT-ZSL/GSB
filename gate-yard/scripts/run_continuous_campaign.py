#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from run_load import CpuSampler
from run_repair_campaign import control_command, repair_overlap


def run_analyzer(analyzer, csv_path, summary_path, cpu_path, metrics_path, label,
                 start_ns, end_ns):
    command = [
        sys.executable, analyzer, "--csv", csv_path, "--summary", summary_path,
        "--cpu-csv", cpu_path, "--output", metrics_path, "--label", label,
        "--window-start-mono-ns", str(start_ns), "--window-end-mono-ns", str(end_ns),
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        print(result.stdout)
        print(result.stderr, file=sys.stderr)
        raise RuntimeError(f"analyzer failed for {label}")
    return json.loads(open(metrics_path, encoding="utf-8").read())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--control-socket", required=True)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--connections", type=int, default=32)
    parser.add_argument("--duration", type=int, default=240)
    parser.add_argument("--repair-at-seconds", type=float, default=120.0)
    parser.add_argument("--baseline-window-seconds", type=float, default=100.0)
    parser.add_argument("--fixed-window-offset-seconds", type=float, default=20.0)
    parser.add_argument("--fixed-window-seconds", type=float, default=100.0)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--ratio-bp", type=int, default=500)
    parser.add_argument("--cpu-interval", type=float, default=1.0)
    parser.add_argument("--evaluate", action="store_true", help="run four-limit comparison")
    args = parser.parse_args()

    args.out_dir = os.path.abspath(args.out_dir)
    os.makedirs(args.out_dir, exist_ok=True)
    csv_path = os.path.join(args.out_dir, "client-requests.csv")
    summary_path = os.path.join(args.out_dir, "client-summary.json")
    cpu_path = os.path.join(args.out_dir, "cpu.csv")
    baseline_metrics_path = os.path.join(args.out_dir, "baseline-metrics.json")
    fixed_metrics_path = os.path.join(args.out_dir, "fixed-metrics.json")
    event_path = os.path.join(args.out_dir, "repair-event.json")
    overlap_path = os.path.join(args.out_dir, "repair-continuity.json")
    comparison_path = os.path.join(args.out_dir, "comparison.json")
    result_path = os.path.join(args.out_dir, "campaign-result.json")
    client_log = os.path.join(args.out_dir, "client-stdout.log")
    analyzer = os.path.join(ROOT, "scripts", "analyze_results.py")
    evaluator = os.path.join(ROOT, "scripts", "evaluate_comparison.py")

    command = [
        os.path.join(ROOT, "bin", "gate-client"), "--host", args.host,
        "--port", str(args.port), "--connections", str(args.connections),
        "--duration", str(args.duration), "--seed", str(args.seed),
        "--long-ratio-bp", str(args.ratio_bp), "--csv", csv_path,
        "--summary", summary_path, "--label", f"{args.name}-continuous",
    ]
    sampler = CpuSampler(cpu_path, server_pid=args.server_pid,
                         interval=args.cpu_interval)
    sampler.start()
    client_started = time.monotonic_ns()
    with open(client_log, "w", encoding="utf-8") as stdout_handle:
        client = subprocess.Popen(command, stdout=stdout_handle,
                                  stderr=subprocess.STDOUT, cwd=ROOT)
        sampler.client_pid_holder["pid"] = client.pid
        target_repair_ns = client_started + int(args.repair_at_seconds * 1_000_000_000)
        sleep_seconds = max(0.0, (target_repair_ns - time.monotonic_ns()) / 1_000_000_000.0)
        time.sleep(sleep_seconds)
        repair_request_ns, repair_response_ns, reply = control_command(
            args.control_socket, "REPAIR")
        event = {
            "name": args.name,
            "client_start_mono_ns": client_started,
            "scheduled_repair_mono_ns": target_repair_ns,
            "repair_request_mono_ns": repair_request_ns,
            "repair_effective_mono_ns": repair_response_ns,
            "control_reply": reply,
            "control_socket": args.control_socket,
            "server_pid": args.server_pid,
            "repair_at_seconds_relative_to_client_start": round(
                (repair_response_ns - client_started) / 1_000_000_000.0, 6),
        }
        with open(event_path, "w", encoding="utf-8") as handle:
            json.dump(event, handle, ensure_ascii=False, indent=2)
        client_return = client.wait()
    sampler.stop()

    continuity = repair_overlap(csv_path, repair_response_ns)
    with open(overlap_path, "w", encoding="utf-8") as handle:
        json.dump(continuity, handle, ensure_ascii=False, indent=2)

    baseline_start = client_started + int(
        (args.repair_at_seconds - args.baseline_window_seconds) * 1_000_000_000)
    baseline_end = client_started + int(args.repair_at_seconds * 1_000_000_000)
    fixed_start = repair_response_ns + int(
        args.fixed_window_offset_seconds * 1_000_000_000)
    fixed_end = fixed_start + int(args.fixed_window_seconds * 1_000_000_000)

    baseline_metrics = run_analyzer(
        analyzer, csv_path, summary_path, cpu_path, baseline_metrics_path,
        f"{args.name}-baseline-window", baseline_start, baseline_end)
    fixed_metrics = run_analyzer(
        analyzer, csv_path, summary_path, cpu_path, fixed_metrics_path,
        f"{args.name}-fixed-window", fixed_start, fixed_end)

    comparison = None
    evaluate_return = 0
    if args.evaluate:
        evaluation = subprocess.run([
            sys.executable, evaluator, "--baseline", baseline_metrics_path,
            "--fixed", fixed_metrics_path, "--continuity", overlap_path,
            "--output", comparison_path,
        ], text=True, capture_output=True, check=False)
        evaluate_return = evaluation.returncode
        if evaluation.stdout:
            print(evaluation.stdout)
        if evaluation.returncode != 0 and evaluation.stderr:
            print(evaluation.stderr, file=sys.stderr)
        if os.path.exists(comparison_path):
            comparison = json.loads(open(comparison_path, encoding="utf-8").read())

    summary = json.loads(open(summary_path, encoding="utf-8").read())
    result = {
        "name": args.name,
        "client_return_code": client_return,
        "evaluator_return_code": evaluate_return,
        "repair_reply": reply,
        "repair_relative_seconds": event["repair_at_seconds_relative_to_client_start"],
        "continuity": continuity,
        "baseline": {
            "window": baseline_metrics["window"],
            "query_n": baseline_metrics["query_records_window"],
            "qps": baseline_metrics["query_qps"],
            "p99_ms": baseline_metrics["query_latency_ms"]["p99"],
            "max_ms": baseline_metrics["query_latency_ms"]["max"],
            "cpu": baseline_metrics.get("cpu"),
        },
        "fixed": {
            "window": fixed_metrics["window"],
            "query_n": fixed_metrics["query_records_window"],
            "qps": fixed_metrics["query_qps"],
            "p99_ms": fixed_metrics["query_latency_ms"]["p99"],
            "max_ms": fixed_metrics["query_latency_ms"]["max"],
            "cpu": fixed_metrics.get("cpu"),
        },
        "counters": {
            "reset_count": summary.get("reset_count"),
            "interrupt_count": summary.get("interrupt_count"),
            "mismatch_count": summary.get("mismatch_count"),
        },
        "comparison_pass": comparison.get("pass") if comparison else None,
        "comparison": comparison,
        "paths": {
            "csv": csv_path, "cpu": cpu_path, "repair_event": event_path,
            "continuity": overlap_path, "baseline_metrics": baseline_metrics_path,
            "fixed_metrics": fixed_metrics_path, "comparison": comparison_path,
        },
    }
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({
        "name": args.name,
        "client_rc": client_return,
        "eval_rc": evaluate_return,
        "comparison_pass": result["comparison_pass"],
        "baseline": result["baseline"],
        "fixed": result["fixed"],
        "continuity": {k: continuity[k] for k in (
            "overlapping_requests", "overlapping_query", "overlapping_schedule",
            "all_verified", "max_overlap_latency_ms")},
        "result": result_path,
    }, ensure_ascii=False, indent=2))
    if client_return != 0:
        return client_return
    return evaluate_return


if __name__ == "__main__":
    sys.exit(main())
