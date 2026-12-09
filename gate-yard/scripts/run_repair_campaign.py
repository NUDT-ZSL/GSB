#!/usr/bin/env python3
import argparse
import csv
import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ANALYZE = os.path.join(ROOT, "scripts", "analyze_results.py")
sys.path.insert(0, os.path.dirname(__file__))
from run_load import CpuSampler


def control_command(socket_path, command, timeout=5.0):
    started = time.monotonic_ns()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(socket_path)
        client.sendall((command + "\n").encode("utf-8"))
        chunks = []
        while True:
            chunk = client.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
            if b"\n" in b"".join(chunks):
                break
    ended = time.monotonic_ns()
    return started, ended, b"".join(chunks).decode("utf-8", errors="replace").strip()


def repair_overlap(csv_path, repair_ns):
    overlaps = []
    with open(csv_path, "r", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            start = int(row["start_mono_ns"])
            end = int(row["end_mono_ns"])
            if start <= repair_ns <= end:
                overlaps.append(row)
    query = [row for row in overlaps if row["op"] == "1"]
    schedule = [row for row in overlaps if row["op"] == "2"]
    latencies = [int(row["latency_ns"]) / 1_000_000.0 for row in overlaps]
    return {
        "overlapping_requests": len(overlaps),
        "overlapping_query": len(query),
        "overlapping_schedule": len(schedule),
        "all_verified": all(row["verify_ok"] == "1" and row["error"] == "ok" for row in overlaps),
        "max_overlap_latency_ms": round(max(latencies), 6) if latencies else None,
        "request_ids": [int(row["seq"]) for row in overlaps[:64]],
        "query_request_ids": [int(row["seq"]) for row in query[:64]],
        "schedule_request_ids": [int(row["seq"]) for row in schedule[:64]],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", default="repair-campaign")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--control-socket", required=True)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--connections", type=int, default=32)
    parser.add_argument("--duration", type=int, default=140)
    parser.add_argument("--repair-at-seconds", type=float, default=20.0)
    parser.add_argument("--post-repair-warmup-seconds", type=float, default=20.0)
    parser.add_argument("--post-repair-window-seconds", type=float, default=100.0)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--ratio-bp", type=int, default=500)
    parser.add_argument("--cpu-interval", type=float, default=1.0)
    args = parser.parse_args()

    args.out_dir = os.path.abspath(args.out_dir)
    os.makedirs(args.out_dir, exist_ok=True)
    csv_path = os.path.join(args.out_dir, "client-requests.csv")
    summary_path = os.path.join(args.out_dir, "client-summary.json")
    cpu_path = os.path.join(args.out_dir, "cpu.csv")
    metrics_path = os.path.join(args.out_dir, "metrics.json")
    event_path = os.path.join(args.out_dir, "repair-event.json")
    overlap_path = os.path.join(args.out_dir, "repair-continuity.json")
    client_log = os.path.join(args.out_dir, "client-stdout.log")

    command = [
        os.path.join(ROOT, "bin", "gate-client"), "--host", args.host,
        "--port", str(args.port), "--connections", str(args.connections),
        "--duration", str(args.duration), "--seed", str(args.seed),
        "--long-ratio-bp", str(args.ratio_bp), "--csv", csv_path,
        "--summary", summary_path, "--label", args.name,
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
        wait_seconds = max(0.0, (target_repair_ns - time.monotonic_ns()) / 1_000_000_000.0)
        time.sleep(wait_seconds)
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

    analyzer_command = [
        sys.executable, ANALYZE, "--csv", csv_path, "--summary", summary_path,
        "--cpu-csv", cpu_path, "--output", metrics_path, "--label", args.name,
        "--repair-event", event_path,
        "--post-repair-warmup-seconds", str(args.post_repair_warmup_seconds),
        "--post-repair-window-seconds", str(args.post_repair_window_seconds),
    ]
    analyzed = subprocess.run(analyzer_command, text=True, capture_output=True, check=False)
    if analyzed.returncode != 0:
        print(analyzed.stdout)
        print(analyzed.stderr, file=sys.stderr)
        return analyzed.returncode
    metrics = json.loads(open(metrics_path, encoding="utf-8").read())
    summary = json.loads(open(summary_path, encoding="utf-8").read())
    result = {
        "name": args.name,
        "client_return_code": client_return,
        "repair_reply": reply,
        "repair_relative_seconds": event["repair_at_seconds_relative_to_client_start"],
        "continuity": continuity,
        "window": metrics["window"],
        "query_n": metrics["query_records_window"],
        "qps": metrics["query_qps"],
        "p99_ms": metrics["query_latency_ms"]["p99"],
        "max_ms": metrics["query_latency_ms"]["max"],
        "machine_cpu_pct_avg": (metrics.get("cpu") or {}).get("machine_cpu_pct_avg"),
        "reset": summary.get("reset_count"),
        "interrupt": summary.get("interrupt_count"),
        "mismatch": summary.get("mismatch_count"),
        "metrics": metrics_path,
        "continuity_file": overlap_path,
        "repair_event": event_path,
    }
    result_path = os.path.join(args.out_dir, "campaign-result.json")
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return client_return


if __name__ == "__main__":
    sys.exit(main())
