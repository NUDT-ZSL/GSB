#!/usr/bin/env python3
import argparse
import csv
import json
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ANALYZE = os.path.join(ROOT, "scripts", "analyze_results.py")


def read_cpu_totals():
    with open("/proc/stat", "r", encoding="utf-8") as handle:
        fields = handle.readline().split()[1:]
    values = [int(value) for value in fields]
    total = sum(values)
    idle = values[3] + values[4]
    return time.monotonic_ns(), total, total - idle


def read_process_cpu(pid, clock_tick):
    if pid is None or not os.path.exists(f"/proc/{pid}/stat"):
        return time.monotonic_ns(), 0, 0
    with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as handle:
        raw = handle.read()
    right = raw.rfind(")")
    rest = raw[right + 2:].split()
    utime = int(rest[11])
    stime = int(rest[12])
    return time.monotonic_ns(), utime / clock_tick, stime / clock_tick


class CpuSampler(threading.Thread):
    def __init__(self, output_path, server_pid=None, client_pid_holder=None, interval=1.0):
        super().__init__(daemon=True)
        self.output_path = output_path
        self.server_pid = server_pid
        self.client_pid_holder = client_pid_holder or {}
        self.interval = interval
        self.stop_event = threading.Event()
        self.clock_tick = os.sysconf("SC_CLK_TCK")
        self.rows = 0

    def run(self):
        previous_mono, previous_total, previous_busy = read_cpu_totals()
        _, previous_server_user, previous_server_system = read_process_cpu(
            self.server_pid, self.clock_tick)
        previous_client_user = previous_client_system = 0.0
        with open(self.output_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow([
                "sample_mono_ns", "machine_total_jiffies", "machine_busy_jiffies",
                "machine_busy_pct", "server_cpu_pct_cores",
                "client_cpu_pct_cores", "sampler_interval_seconds",
            ])
            handle.flush()
            while not self.stop_event.wait(self.interval):
                current_mono, current_total, current_busy = read_cpu_totals()
                _, server_user, server_system = read_process_cpu(
                    self.server_pid, self.clock_tick)
                client_pid = self.client_pid_holder.get("pid")
                _, client_user, client_system = read_process_cpu(
                    client_pid, self.clock_tick)

                elapsed_seconds = max((current_mono - previous_mono) / 1_000_000_000.0, 1e-9)
                total_delta = current_total - previous_total
                busy_delta = current_busy - previous_busy
                machine_pct = 100.0 * busy_delta / total_delta if total_delta > 0 else 0.0
                server_cores = ((server_user + server_system) -
                                (previous_server_user + previous_server_system)) / elapsed_seconds
                client_cores = ((client_user + client_system) -
                                (previous_client_user + previous_client_system)) / elapsed_seconds
                writer.writerow([
                    current_mono, current_total, current_busy,
                    round(max(0.0, min(100.0, machine_pct)), 4),
                    round(max(0.0, server_cores), 4),
                    round(max(0.0, client_cores), 4),
                    round(elapsed_seconds, 6),
                ])
                handle.flush()
                self.rows += 1
                previous_mono = current_mono
                previous_total = current_total
                previous_busy = current_busy
                previous_server_user = server_user
                previous_server_system = server_system
                previous_client_user = client_user
                previous_client_system = client_system

    def stop(self):
        self.stop_event.set()
        self.join(timeout=3.0)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--connections", type=int, default=32)
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--ratio-bp", type=int, default=500)
    parser.add_argument("--server-pid", type=int)
    parser.add_argument("--client-bin", default=os.path.join(ROOT, "bin", "gate-client"))
    parser.add_argument("--analyzer", default=ANALYZE)
    parser.add_argument("--window-last-seconds", type=float, default=100.0)
    parser.add_argument("--cpu-interval", type=float, default=1.0)
    args = parser.parse_args()

    args.out_dir = os.path.abspath(args.out_dir)
    os.makedirs(args.out_dir, exist_ok=True)
    csv_path = os.path.join(args.out_dir, "client-requests.csv")
    summary_path = os.path.join(args.out_dir, "client-summary.json")
    cpu_path = os.path.join(args.out_dir, "cpu.csv")
    metrics_path = os.path.join(args.out_dir, "metrics.json")
    client_log = os.path.join(args.out_dir, "client-stdout.log")
    meta_path = os.path.join(args.out_dir, "run-meta.json")

    command = [
        args.client_bin, "--host", args.host, "--port", str(args.port),
        "--connections", str(args.connections), "--duration", str(args.duration),
        "--seed", str(args.seed), "--long-ratio-bp", str(args.ratio_bp),
        "--csv", csv_path, "--summary", summary_path, "--label", args.name,
    ]
    started_mono = time.monotonic_ns()
    sampler = CpuSampler(cpu_path, server_pid=args.server_pid,
                         interval=args.cpu_interval)
    sampler.start()
    with open(client_log, "w", encoding="utf-8") as stdout_handle:
        client = subprocess.Popen(command, stdout=stdout_handle,
                                  stderr=subprocess.STDOUT, cwd=ROOT)
        sampler.client_pid_holder["pid"] = client.pid
        client_return = client.wait()
    ended_mono = time.monotonic_ns()
    sampler.stop()

    meta = {
        "name": args.name,
        "command": command,
        "started_mono_ns": started_mono,
        "ended_mono_ns": ended_mono,
        "client_pid": client.pid,
        "server_pid": args.server_pid,
        "client_return_code": client_return,
        "cpu_samples": sampler.rows,
    }
    with open(meta_path, "w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)

    analyzer_command = [
        sys.executable, args.analyzer, "--csv", csv_path,
        "--summary", summary_path, "--cpu-csv", cpu_path,
        "--output", metrics_path, "--label", args.name,
        "--window-last-seconds", str(args.window_last_seconds),
    ]
    analyzer_result = subprocess.run(analyzer_command, text=True,
                                     capture_output=True, check=False)
    if analyzer_result.returncode != 0:
        print(analyzer_result.stdout)
        print(analyzer_result.stderr, file=sys.stderr)
        return analyzer_result.returncode
    metrics = json.loads(open(metrics_path, encoding="utf-8").read())
    print(json.dumps({
        "name": args.name,
        "client_return_code": client_return,
        "query_n": metrics["query_records_window"],
        "qps": metrics["query_qps"],
        "p99_ms": metrics["query_latency_ms"]["p99"],
        "max_ms": metrics["query_latency_ms"]["max"],
        "machine_cpu_pct_avg": (metrics.get("cpu") or {}).get("machine_cpu_pct_avg"),
        "reset": metrics["client_counters"]["reset_count"],
        "interrupt": metrics["client_counters"]["interrupt_count"],
        "mismatch": metrics["client_counters"]["mismatch_count"],
        "metrics": metrics_path,
    }, ensure_ascii=False, indent=2))
    return client_return


if __name__ == "__main__":
    sys.exit(main())
