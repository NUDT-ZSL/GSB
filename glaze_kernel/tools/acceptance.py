#!/usr/bin/env python3
"""Reproducible acceptance runner for the glaze prefix-family kernel."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".run" / "acceptance"
ARTIFACTS = ROOT / "artifacts" / "acceptance"
TOOLS = ROOT / "tools"
BIN = ROOT / "build"
PYTHON = sys.executable

THROUGHPUT_MIN = 2_000_000.0
P95_MAX_MS = 40.0
RSS_LIMIT_KIB = 262_144
RSS_GROWTH_MAX = 1.3


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_cmd(command: list[str | Path], *, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    rendered = " ".join(str(part) for part in command)
    print(f"+ {rendered}", flush=True)
    return subprocess.run(
        [str(part) for part in command],
        cwd=str(cwd),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )


def require_success(result: subprocess.CompletedProcess[str], label: str) -> str:
    if result.returncode != 0:
        print(result.stdout[-12000:], file=sys.stderr)
        raise RuntimeError(f"{label} failed with exit code {result.returncode}")
    return result.stdout


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compare_results(expected: Path, actual: Path, report_path: Path,
                    semantic_only: bool = False) -> dict[str, Any]:
    command = [
        PYTHON,
        TOOLS / "compare_results.py",
        expected,
        actual,
        "--report",
        report_path,
    ]
    if semantic_only:
        command.append("--semantic-only")
    result = run_cmd(command)
    if not report_path.exists():
        raise RuntimeError(f"comparison report missing: {report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if result.returncode != 0 and not report.get("differences"):
        print(result.stdout[-4000:], file=sys.stderr)
        raise RuntimeError("comparator failed without a structured report")
    return report


def run_kernel_simple(inputs: list[Path], out_dir: Path) -> subprocess.CompletedProcess[str]:
    command = [BIN / "glaze_group", "run", "--out-dir", out_dir]
    for input_path in inputs:
        command.extend(["--input", input_path])
    out_dir.mkdir(parents=True, exist_ok=True)
    return run_cmd(command)


def run_kernel_measured(inputs: list[Path], out_dir: Path, log_path: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    command = [str(BIN / "glaze_group"), "run", "--out-dir", str(out_dir)]
    for input_path in inputs:
        command.extend(["--input", str(input_path)])
    time_log_path = log_path.with_suffix(".time.log")
    if Path("/usr/bin/time").exists():
        command = ["/usr/bin/time", "-v", "-o", str(time_log_path)] + command
    with log_path.open("wb") as log_handle:
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        _pid, status, rusage = os.wait4(process.pid, 0)
    exit_code = os.waitstatus_to_exitcode(status)
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    if exit_code != 0:
        print(log_text[-12000:], file=sys.stderr)
        raise RuntimeError(f"kernel measurement run failed: {log_path}")
    summary_path = out_dir / "run-summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    external_rss_kib: int | None = None
    if time_log_path.exists():
        time_text = time_log_path.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", time_text)
        if match:
            external_rss_kib = int(match.group(1))
    return {
        "exit_code": exit_code,
        "rss_kib_wait4": int(rusage.ru_maxrss),
        "rss_kib_kernel_vm_hwm": int(summary.get("peak_rss_kib", 0)),
        "rss_kib_external_time": external_rss_kib,
        "external_time_log": str(time_log_path),
        "kernel_stdout": log_text.strip(),
        "summary": summary,
    }


def environment_info() -> dict[str, Any]:
    gxx = run_cmd(["/usr/bin/g++", "--version"])
    mem_total_kib = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_total_kib = int(line.split()[1])
                break
    except OSError:
        pass
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count(),
        "mem_total_kib": mem_total_kib,
        "gxx_version_first_line": gxx.stdout.splitlines()[0] if gxx.stdout else "",
        "root": str(ROOT),
        "started_at": now_iso(),
    }


def generate_profile(profile: str, directory: Path, seed: int,
                     extra: list[str] | None = None) -> None:
    command = [
        PYTHON,
        TOOLS / "generate_corpus.py",
        "--profile",
        profile,
        "--out-dir",
        directory,
        "--seed",
        str(seed),
    ]
    if extra:
        command.extend(extra)
    require_success(run_cmd(command), f"generate {profile}")


def write_markdown_report(report: dict[str, Any]) -> None:
    lines = [
        "# Glaze Kernel Acceptance Report",
        "",
        f"- Generated at: `{report['generated_at']}`",
        f"- Overall verdict: **{'PASS' if report['passed'] else 'FAIL'}**",
        f"- Machine: `{report['environment']['platform']}` / "
        f"`{report['environment']['machine']}` / {report['environment']['cpu_count']} CPUs",
        f"- Compiler: `{report['environment']['gxx_version_first_line']}`",
        "",
        "## Correctness",
        "",
        "| Corpus | Batches | Groups | Batch diffs | Group diffs | Conflict diffs | Pass |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for name, check in report["checks"]["correctness"].items():
        summary = check["reference_summary"]
        lines.append(
            f"| `{name}` | {summary['batch_count']} | {summary['group_count']} | "
            f"{check['report']['batch_difference_count']} | "
            f"{check['report']['group_difference_count']} | "
            f"{check['report']['conflict_difference_count']} | "
            f"{'yes' if check['passed'] else 'no'} |"
        )

    large_correctness = report["checks"].get("large_scale_correctness", {})
    if large_correctness:
        lines.extend(
            [
                "",
                "## Large-Scale Reference Checks",
                "",
                "| Corpus | Batches | Codes | Batch diffs | Group diffs | Conflict diffs | Pass |",
                "|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        for name, check in large_correctness.items():
            summary = check["reference_summary"]
            report_item = check["report"]
            lines.append(
                f"| `{name}` | {summary['batch_count']} | {summary['total_codes']} | "
                f"{report_item['batch_difference_count']} | "
                f"{report_item['group_difference_count']} | "
                f"{report_item['conflict_difference_count']} | "
                f"{'yes' if check['passed'] else 'no'} |"
            )

    order = report["checks"]["order_invariance"]
    lines.extend(
        [
            "",
            "## Split And Order Invariance",
            "",
            f"- Maximum batch field differences across order/split variants: "
            f"`{order['max_batch_difference_count']}`",
            f"- Repeated canonical JSON SHA-256 identical: `{order['repeat_byte_identical']}`",
            "",
            "| Variant | Batch diffs | Group diffs | Conflict diffs | Pass |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for name, check in order["variants"].items():
        lines.append(
            f"| `{name}` | {check['report']['batch_difference_count']} | "
            f"{check['report']['group_difference_count']} | "
            f"{check['report']['conflict_difference_count']} | "
            f"{'yes' if check['passed'] else 'no'} |"
        )

    perf = report["checks"]["performance"]
    lines.extend(
        [
            "",
            "## Performance (same benchmark run)",
            "",
            f"- Corpus codes per call: `{perf['codes_per_call']}`",
            f"- Measured calls: `{perf['measured_calls']}` (+ `{perf['warmup_calls']}` warmup)",
            f"- p50 / p95 / p99 / max ms: "
            f"`{perf['latency_ms']['p50']:.3f}` / `{perf['latency_ms']['p95']:.3f}` / "
            f"`{perf['latency_ms']['p99']:.3f}` / `{perf['latency_ms']['max']:.3f}`",
            f"- Aggregate throughput: `{perf['aggregate_throughput_codes_per_second']:,.1f}` "
            "codes/s (threshold 2,000,000)",
            f"- p95 threshold: 40 ms; verdict: **{'PASS' if perf['passed'] else 'FAIL'}**",
            "",
            "## Memory",
            "",
            "| Corpus | Peak RSS via wait4 (KiB) | Kernel VmHWM (KiB) | Limit |",
            "|---|---:|---:|---:|",
        ]
    )
    memory = report["checks"]["memory"]
    for name, check in memory["runs"].items():
        lines.append(
            f"| `{name}` | {check['rss_kib_wait4']:,} | "
            f"{check['rss_kib_kernel_vm_hwm']:,} | {RSS_LIMIT_KIB:,} KiB |"
        )
    lines.extend(
        [
            f"- RSS 4x/base ratio: `{memory['rss_growth_ratio']:.3f}` (limit 1.30)",
            f"- Memory verdict: **{'PASS' if memory['passed'] else 'FAIL'}**",
            "",
            "## Reproduction",
            "",
            "```bash",
            "cd glaze_kernel",
            "make acceptance",
            "```",
            "",
            "Detailed machine report: `artifacts/acceptance/acceptance-report.json`.",
        ]
    )
    (ARTIFACTS / "ACCEPTANCE_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    RUN.mkdir(parents=True, exist_ok=True)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    started = now_iso()
    environment = environment_info()

    build_result = run_cmd(["make", "-C", str(ROOT), "all"])
    build_ok = build_result.returncode == 0
    if not build_ok:
        print(build_result.stdout[-12000:], file=sys.stderr)
        report = {
            "schema": "glaze-acceptance-report/v1",
            "generated_at": now_iso(),
            "started_at": started,
            "environment": environment,
            "passed": False,
            "failure": "build failed",
        }
        write_json(ARTIFACTS / "acceptance-report.json", report)
        return 1

    unit_result = run_cmd([BIN / "glaze_tests"])
    unit_passed = unit_result.returncode == 0

    correctness: dict[str, Any] = {}
    profile_dirs: dict[str, Path] = {}
    functional_profiles = [
        ("smoke", "smoke", 12701, []),
        ("edge", "edge", 12702, []),
        ("correctness", "correctness", 12703, []),
        ("order", "order", 12704, []),
        ("perf", "perf", 12705, []),
    ]
    for name, profile, seed, extra in functional_profiles:
        directory = RUN / name
        profile_dirs[name] = directory
        generate_profile(profile, directory, seed, extra)
        reference_path = directory / "reference.json"
        require_success(
            run_cmd([PYTHON, TOOLS / "reference.py", "--input", directory / "corpus.glz",
                     "--output", reference_path]),
            f"reference {name}",
        )
        kernel_out = directory / "kernel"
        kernel_run = run_kernel_simple([directory / "corpus.glz"], kernel_out)
        if kernel_run.returncode != 0:
            print(kernel_run.stdout[-12000:], file=sys.stderr)
            raise RuntimeError(f"kernel {name} failed")
        comparison = compare_results(
            reference_path, kernel_out / "canonical.json", directory / "compare.json"
        )
        observation_path = kernel_out / "batch-observations.csv"
        if not observation_path.exists():
            raise RuntimeError(f"missing batch observations for {name}")
        with observation_path.open("r", encoding="utf-8") as observation_handle:
            observation_rows = sum(1 for _ in observation_handle) - 1
        if observation_rows != len(json.loads(reference_path.read_text(encoding="utf-8"))["batches"]):
            raise RuntimeError(f"observation row count mismatch for {name}")
        correctness[name] = {
            "passed": comparison["passed"],
            "report": comparison,
            "reference_summary": json.loads(reference_path.read_text())["summary"],
            "observation_rows": observation_rows,
        }

    order_dir = profile_dirs["order"]
    reference_order = order_dir / "reference.json"
    order_variants: dict[str, Any] = {}
    variant_inputs = {
        "shuffled": [order_dir / "shuffled.glz"],
        "reversed": [order_dir / "reversed.glz"],
        "round_robin_shards_in_file_order": sorted((order_dir / "shards").glob("round-robin-*.glz")),
        "round_robin_shards_reversed": list(
            reversed(sorted((order_dir / "shards").glob("round-robin-*.glz")))
        ),
        "range_shards_in_file_order": sorted((order_dir / "shards").glob("range-*.glz")),
    }
    for variant_name, inputs in variant_inputs.items():
        out_dir = order_dir / f"kernel-{variant_name}"
        kernel_run = run_kernel_simple(inputs, out_dir)
        if kernel_run.returncode != 0:
            print(kernel_run.stdout[-12000:], file=sys.stderr)
            raise RuntimeError(f"order variant {variant_name} failed")
        comparison = compare_results(
            reference_order,
            out_dir / "canonical.json",
            order_dir / f"compare-{variant_name}.json",
            semantic_only=True,
        )
        order_variants[variant_name] = {"passed": comparison["passed"], "report": comparison}

    repeat_out = order_dir / "kernel-repeat"
    repeat_run = run_kernel_simple([order_dir / "corpus.glz"], repeat_out)
    if repeat_run.returncode != 0:
        raise RuntimeError("repeat canonical run failed")
    canonical_hash = sha256_file(order_dir / "kernel" / "canonical.json")
    repeat_hash = sha256_file(repeat_out / "canonical.json")
    repeat_byte_identical = canonical_hash == repeat_hash
    max_order_batch_diff = max(
        [item["report"]["batch_difference_count"] for item in order_variants.values()] + [0]
    )
    order_passed = (
        repeat_byte_identical
        and max_order_batch_diff == 0
        and all(item["passed"] for item in order_variants.values())
    )
    order_check = {
        "passed": order_passed,
        "repeat_byte_identical": repeat_byte_identical,
        "canonical_sha256": canonical_hash,
        "repeat_sha256": repeat_hash,
        "max_batch_difference_count": max_order_batch_diff,
        "variants": order_variants,
    }

    bench_path = RUN / "bench-perf.json"
    bench_run = run_cmd(
        [
            BIN / "glaze_bench",
            "--input",
            profile_dirs["perf"] / "corpus.glz",
            "--calls",
            "201",
            "--warmup",
            "31",
            "--output",
            bench_path,
        ]
    )
    if bench_run.returncode != 0:
        print(bench_run.stdout[-12000:], file=sys.stderr)
        raise RuntimeError("benchmark failed")
    perf = json.loads(bench_path.read_text(encoding="utf-8"))
    perf["thresholds"] = {
        "throughput_codes_per_second_min": THROUGHPUT_MIN,
        "p95_latency_ms_max": P95_MAX_MS,
    }
    perf["throughput_passed"] = (
        perf["aggregate_throughput_codes_per_second"] >= THROUGHPUT_MIN
    )
    perf["p95_passed"] = perf["latency_ms"]["p95"] <= P95_MAX_MS
    perf["passed"] = perf["throughput_passed"] and perf["p95_passed"]

    memory_base_dir = RUN / "memory-base"
    memory_4x_dir = RUN / "memory-4x"
    generate_profile(
        "memory", memory_base_dir, 12750,
        ["--batches", "1000", "--families", "100", "--dup-rate", "0.98", "--no-variants"],
    )
    generate_profile(
        "memory", memory_4x_dir, 12750,
        ["--batches", "4000", "--families", "100", "--dup-rate", "0.98", "--no-variants"],
    )
    memory_runs = {
        "base_1000_batches": run_kernel_measured(
            [memory_base_dir / "corpus.glz"],
            memory_base_dir / "kernel",
            RUN / "memory-base.kernel.log",
        ),
        "four_x_4000_batches": run_kernel_measured(
            [memory_4x_dir / "corpus.glz"],
            memory_4x_dir / "kernel",
            RUN / "memory-4x.kernel.log",
        ),
    }
    rss_base = memory_runs["base_1000_batches"]["rss_kib_kernel_vm_hwm"]
    rss_4x = memory_runs["four_x_4000_batches"]["rss_kib_kernel_vm_hwm"]
    growth_ratio = rss_4x / rss_base if rss_base else float("inf")
    memory_check = {
        "passed": (
            rss_base <= RSS_LIMIT_KIB
            and rss_4x <= RSS_LIMIT_KIB
            and growth_ratio <= RSS_GROWTH_MAX
        ),
        "rss_limit_kib": RSS_LIMIT_KIB,
        "rss_growth_limit": RSS_GROWTH_MAX,
        "rss_growth_ratio": round(growth_ratio, 4),
        "runs": memory_runs,
    }

    large_scale_correctness: dict[str, Any] = {}
    large_specs = [
        ("base_1000_batches", memory_base_dir, memory_base_dir / "kernel"),
        ("four_x_4000_batches", memory_4x_dir, memory_4x_dir / "kernel"),
    ]
    for name, directory, kernel_dir in large_specs:
        reference_path = directory / "reference.json"
        require_success(
            run_cmd(
                [
                    PYTHON,
                    TOOLS / "reference.py",
                    "--input",
                    directory / "corpus.glz",
                    "--output",
                    reference_path,
                ]
            ),
            f"large-scale reference {name}",
        )
        comparison = compare_results(
            reference_path,
            kernel_dir / "canonical.json",
            directory / "compare-reference.json",
        )
        large_scale_correctness[name] = {
            "passed": comparison["passed"],
            "report": comparison,
            "reference_summary": json.loads(reference_path.read_text(encoding="utf-8"))["summary"],
        }
    large_correctness_passed = all(
        check["passed"] for check in large_scale_correctness.values()
    )

    correctness_passed = all(check["passed"] for check in correctness.values())
    passed = (
        build_ok
        and unit_passed
        and correctness_passed
        and large_correctness_passed
        and order_passed
        and perf["passed"]
        and memory_check["passed"]
    )
    report = {
        "schema": "glaze-acceptance-report/v1",
        "generated_at": now_iso(),
        "started_at": started,
        "environment": environment,
        "thresholds": {
            "batch_field_difference_max": 0,
            "throughput_codes_per_second_min": THROUGHPUT_MIN,
            "p95_latency_ms_max": P95_MAX_MS,
            "peak_rss_kib_max": RSS_LIMIT_KIB,
            "rss_growth_ratio_max": RSS_GROWTH_MAX,
        },
        "checks": {
            "build_passed": build_ok,
            "unit_tests_passed": unit_passed,
            "unit_test_output": unit_result.stdout.strip(),
            "correctness": correctness,
            "large_scale_correctness": large_scale_correctness,
            "order_invariance": order_check,
            "performance": perf,
            "memory": memory_check,
        },
        "passed": passed,
    }
    write_json(ARTIFACTS / "acceptance-report.json", report)
    write_markdown_report(report)
    print("\nACCEPTANCE", "PASS" if passed else "FAIL")
    print(f"report: {ARTIFACTS / 'acceptance-report.json'}")
    if not passed:
        print(json.dumps({
            "unit": unit_passed,
            "correctness": correctness_passed,
            "order": order_passed,
            "performance": perf["passed"],
            "memory": memory_check["passed"],
        }, indent=2))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
