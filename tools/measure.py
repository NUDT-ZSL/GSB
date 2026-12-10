#!/usr/bin/env python3
"""Measure wall time and child peak RSS for a kernel command via fork/wait4.

Uses os.wait4 so the rusage.ru_maxrss value is the real peak resident set size
of the measured process (KiB on Linux), independent of the kernel's
self-reported /proc VmHWM.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--out", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="command to measure, prefix with --")
    args = parser.parse_args()

    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("missing command to measure")

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    log_dir = out_path.parent / (out_path.stem + ".logs")
    log_dir.mkdir(parents=True, exist_ok=True)

    reps = []
    for index in range(args.reps):
        log_handle = (log_dir / f"rep_{index}.log").open("wb")
        pid = os.fork()
        if pid == 0:
            try:
                os.dup2(log_handle.fileno(), 1)
                os.dup2(log_handle.fileno(), 2)
                log_handle.close()
                os.execv(command[0], command)
            except BaseException as exc:  # pragma: no cover
                os._exit(127)
        log_handle.close()
        started = time.monotonic()
        _pid, status, usage = os.wait4(pid, 0)
        elapsed = time.monotonic() - started
        if os.WIFEXITED(status) and os.WEXITSTATUS(status) != 0:
            print(f"measured command failed with exit {os.WEXITSTATUS(status)}; "
                  f"see {log_dir / f'rep_{index}.log'}", file=sys.stderr)
            return 1
        if os.WIFSIGNALED(status):
            print(f"measured command killed by signal {os.WTERMSIG(status)}", file=sys.stderr)
            return 1
        reps.append({"rep": index, "elapsed_s": elapsed,
                     "max_rss_kib": int(usage.ru_maxrss)})

    elapsed_values = [item["elapsed_s"] for item in reps]
    report = {
        "schema": "msmatch/measure/v1",
        "command": command,
        "reps": reps,
        "median_s": statistics.median(elapsed_values),
        "min_s": min(elapsed_values),
        "max_s": max(elapsed_values),
        "max_rss_kib": max(item["max_rss_kib"] for item in reps),
        "median_rss_kib": int(statistics.median(item["max_rss_kib"] for item in reps)),
    }
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(json.dumps({"median_s": round(report["median_s"], 6),
                      "min_s": round(report["min_s"], 6),
                      "max_rss_kib": report["max_rss_kib"],
                      "out": str(out_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
