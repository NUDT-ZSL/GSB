#!/usr/bin/env python3
import argparse
import json
import os
import time


def read_resource(pid):
    threads = None
    status_path = f"/proc/{pid}/status"
    if os.path.exists(status_path):
        with open(status_path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("Threads:"):
                    threads = int(line.split()[1])
                    break
    fd_count = None
    fd_path = f"/proc/{pid}/fd"
    if os.path.isdir(fd_path):
        fd_count = len(os.listdir(fd_path))
    rss_kb = None
    if os.path.exists(status_path):
        with open(status_path, "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
                    break
    return {
        "sample_mono_ns": time.monotonic_ns(),
        "threads": threads,
        "fds": fd_count,
        "rss_kb": rss_kb,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    samples = []
    deadline = time.monotonic() + args.duration
    while time.monotonic() < deadline:
        samples.append(read_resource(args.pid))
        time.sleep(args.interval)
    samples.append(read_resource(args.pid))

    thread_values = [sample["threads"] for sample in samples if sample["threads"] is not None]
    fd_values = [sample["fds"] for sample in samples if sample["fds"] is not None]
    result = {
        "pid": args.pid,
        "output": args.output,
        "duration_seconds": args.duration,
        "interval_seconds": args.interval,
        "samples": samples,
        "threads_first": thread_values[0] if thread_values else None,
        "threads_last": thread_values[-1] if thread_values else None,
        "threads_max": max(thread_values) if thread_values else None,
        "threads_growth": (thread_values[-1] - thread_values[0]) if thread_values else None,
        "fds_first": fd_values[0] if fd_values else None,
        "fds_last": fd_values[-1] if fd_values else None,
        "fds_max": max(fd_values) if fd_values else None,
        "fds_growth": (fd_values[-1] - fd_values[0]) if fd_values else None,
        "no_unbounded_growth": (
            bool(thread_values) and bool(fd_values) and
            thread_values[-1] <= max(thread_values[:max(1, len(thread_values) // 2)]) + 2 and
            fd_values[-1] <= max(fd_values[:max(1, len(fd_values) // 2)]) + 4
        ),
    }
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    print(json.dumps({key: result[key] for key in (
        "threads_first", "threads_last", "threads_max", "threads_growth",
        "fds_first", "fds_last", "fds_max", "fds_growth", "no_unbounded_growth",
        "output")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
