#!/usr/bin/env python3
"""End-to-end acceptance verifier for the NightPatrol batch kernel."""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


class Reporter:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, requirement: str, name: str, passed: bool, detail: str = "") -> bool:
        item = {"requirement": requirement, "name": name, "pass": bool(passed), "detail": detail}
        self.checks.append(item)
        print(f"[{'PASS' if passed else 'FAIL'}] {requirement} {name}" +
              (f" -- {detail}" if detail and not passed else ""))
        return bool(passed)

    @property
    def passed(self) -> bool:
        return all(item["pass"] for item in self.checks)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def percentile_nearest_rank(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[min(index, len(ordered) - 1)]


def median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def choose_quiet_cpu() -> int | None:
    try:
        allowed = sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return None

    def snapshot() -> dict[int, tuple[int, int]]:
        result: dict[int, tuple[int, int]] = {}
        for line in Path("/proc/stat").read_text().splitlines():
            if not line.startswith("cpu") or not line[3].isdigit():
                continue
            parts = list(map(int, line.split()[1:]))
            cpu = int(line.split()[0][3:])
            idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
            result[cpu] = (idle, sum(parts))
        return result

    first = snapshot()
    time.sleep(0.25)
    second = snapshot()
    best_cpu = allowed[0]
    best_busy = float("inf")
    for cpu in allowed:
        if cpu not in first or cpu not in second:
            continue
        idle_before, total_before = first[cpu]
        idle_after, total_after = second[cpu]
        total_delta = max(1, total_after - total_before)
        busy = ((total_after - total_before) - (idle_after - idle_before)) / total_delta
        if busy < best_busy:
            best_busy = busy
            best_cpu = cpu
    try:
        os.sched_setaffinity(0, {best_cpu})
        print(f"pinned acceptance process to CPU {best_cpu} (busy={best_busy:.2f})")
    except OSError:
        pass
    return best_cpu


def run_command(command: list[str], cwd: Path, timeout: int = 120,
                expected_rc: int = 0) -> subprocess.CompletedProcess[str]:
    try:
        process = subprocess.run(command, cwd=cwd, text=True, capture_output=True,
                                timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise AssertionError(f"command timed out after {timeout}s: {' '.join(command)}") from exc
    if process.returncode != expected_rc:
        print("COMMAND FAILED:", " ".join(command), file=sys.stderr)
        print("STDOUT:", process.stdout[-4000:], file=sys.stderr)
        print("STDERR:", process.stderr[-4000:], file=sys.stderr)
        raise AssertionError(f"expected rc={expected_rc}, got {process.returncode}: {' '.join(command)}")
    return process


def compare_evaluation(cpp: dict[str, Any], oracle: dict[str, Any]) -> list[str]:
    mismatches: list[str] = []
    if cpp.get("target_count") != oracle.get("target_count"):
        mismatches.append(f"target count cpp={cpp.get('target_count')} oracle={oracle.get('target_count')}")
    if cpp.get("view_count") != oracle.get("view_count"):
        mismatches.append(f"view count cpp={cpp.get('view_count')} oracle={oracle.get('view_count')}")
    cpp_targets = cpp.get("targets", [])
    oracle_targets = oracle.get("targets", [])
    for i, (actual, expected) in enumerate(zip(cpp_targets, oracle_targets)):
        if actual.get("target_id") != expected.get("target_id"):
            mismatches.append(f"target {i} id {actual.get('target_id')} != {expected.get('target_id')}")
        if actual.get("results") != expected.get("results"):
            first = next((v for v, (a, b) in enumerate(zip(actual.get("results", []),
                                                           expected.get("results", []))) if a != b), -1)
            mismatches.append(f"target {i} ({actual.get('target_id')}) matrix differs at view {first}")
    cpp_views = cpp.get("views", [])
    oracle_views = oracle.get("views", [])
    for v, (actual, expected) in enumerate(zip(cpp_views, oracle_views)):
        if actual.get("view_id") != expected.get("view_id"):
            mismatches.append(f"view {v} id {actual.get('view_id')} != {expected.get('view_id')}")
        if actual.get("hit_target_indices") != expected.get("hit_target_indices"):
            mismatches.append(
                f"view {v} ({actual.get('view_id')}) indices cpp={actual.get('hit_target_indices')} "
                f"oracle={expected.get('hit_target_indices')}")
        if actual.get("hit_target_ids") != expected.get("hit_target_ids"):
            mismatches.append(f"view {v} ({actual.get('view_id')}) ids differ")
    return mismatches


def run_bench(bench: Path, out_dir: Path, profile: str, batches: int, warmup: int,
              extra: list[str] | None = None) -> dict[str, Any]:
    output = out_dir / f"bench-{profile}.json"
    command = [str(bench), "--profile", profile, "--batches", str(batches),
               "--warmup", str(warmup), "--out", str(output)]
    if extra:
        command.extend(extra)
    run_command(command, Path.cwd(), timeout=240)
    return load_json(output)


def check_bench_gate(reporter: Reporter, report: dict[str, Any], requirement: str,
                     label: str, batches_min: int = 4000, p99_limit_ms: float = 12.0,
                     tail_limit: float = 8.0, rss_limit_mib: float = 96.0,
                     throughput_limit: float | None = 120_000_000.0) -> dict[str, Any]:
    samples = [float(x) for x in report.get("samples_ms", [])]
    p99 = percentile_nearest_rank(samples, 0.99)
    median_ms = median(samples)
    maximum = max(samples) if samples else 0.0
    tail_ratio = maximum / median_ms if median_ms > 0 else float("inf")
    rss_mib = float(report.get("peak_rss_mib", 0.0))
    throughput = float(report.get("throughput_per_second", {}).get("atom_conditions", 0.0))
    cell_throughput = float(report.get("throughput_per_second", {}).get("target_view_cells", 0.0))
    metrics = {"label": label, "batches": report.get("batches"), "samples": len(samples),
               "mean_ms": report.get("latency_ms", {}).get("mean"), "median_ms": median_ms,
               "p99_ms": p99, "max_ms": maximum, "max_over_median": tail_ratio,
               "rss_mib": rss_mib, "atom_condition_throughput": throughput,
               "target_view_cell_throughput": cell_throughput,
               "hit_ratio": report.get("counts", {}).get("hit_ratio")}
    reporter.check(requirement, f"{label}: at least {batches_min} measured batches",
                   int(report.get("batches", 0)) >= batches_min, f"batches={report.get('batches')}")
    reporter.check(requirement, f"{label}: p99 <= {p99_limit_ms} ms", p99 <= p99_limit_ms,
                   f"p99={p99:.4f}ms")
    reporter.check(requirement, f"{label}: max/median <= {tail_limit}", tail_ratio <= tail_limit,
                   f"max={maximum:.4f} median={median_ms:.4f} ratio={tail_ratio:.3f}")
    reporter.check(requirement, f"{label}: peak RSS <= {rss_limit_mib} MiB", rss_mib <= rss_limit_mib,
                   f"rss={rss_mib:.2f} MiB")
    if throughput_limit is not None:
        reporter.check(requirement,
                       f"{label}: leaf condition throughput >= {throughput_limit:,.0f}/s",
                       throughput >= throughput_limit, f"atom_conditions/s={throughput:,.0f}")
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--corpus", default="artifacts/corpus")
    parser.add_argument("--build", default="build")
    parser.add_argument("--out", default="artifacts/runs")
    parser.add_argument("--skip-long-bench", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    corpus = (root / args.corpus).resolve() if not Path(args.corpus).is_absolute() else Path(args.corpus)
    build = (root / args.build).resolve() if not Path(args.build).is_absolute() else Path(args.build)
    out_dir = (root / args.out).resolve() if not Path(args.out).is_absolute() else Path(args.out)
    results_dir = out_dir / "results"
    oracle_dir = out_dir / "oracle"
    query_dir = out_dir / "queries"
    reconcile_dir = out_dir / "reconcile"
    mutation_dir = out_dir / "mutation"
    for directory in (results_dir, oracle_dir, query_dir, reconcile_dir, mutation_dir):
        directory.mkdir(parents=True, exist_ok=True)

    reporter = Reporter()
    choose_quiet_cpu()
    exe = build / "nightpatrol"
    bench = build / "nightpatrol_bench"
    tests = build / "nightpatrol_tests"
    oracle_script = root / "tools" / "oracle.py"
    python = sys.executable

    reporter.check("build", "nightpatrol CLI exists", exe.exists(), str(exe))
    reporter.check("build", "nightpatrol bench exists", bench.exists(), str(bench))
    if tests.exists():
        test_process = run_command([str(tests), "--gtest_color=no"], root, timeout=120)
        reporter.check("all", "GoogleTest suite passes", test_process.returncode == 0,
                       test_process.stdout[-1000:])
    else:
        reporter.check("all", "GoogleTest binary exists", False, str(tests))

    manifest = load_json(corpus / "manifest.json")
    datasets = [item["name"] for item in manifest["datasets"]]
    all_metrics: dict[str, Any] = {}
    query_all_views = {"edge-empty", "edge-single", "edge-constants", "edge-repeat",
                       "nested-deep", "dense"}

    for name in datasets:
        dataset_dir = corpus / name
        batch_path = dataset_dir / "batch.json"
        reference_path = dataset_dir / "reference.json"
        cpp_path = results_dir / f"{name}.cpp.json"
        summary_path = results_dir / f"{name}.summary.json"
        oracle_path = oracle_dir / f"{name}.oracle.json"
        diff_path = reconcile_dir / f"{name}.diff.json"

        run_command([str(exe), "evaluate", "--input", str(batch_path), "--output", str(cpp_path),
                     "--summary-out", str(summary_path)], root, timeout=60)
        run_command([python, str(oracle_script), "evaluate", "--input", str(batch_path),
                     "--output", str(oracle_path)], root, timeout=60)
        cpp_result = load_json(cpp_path)
        oracle_result = load_json(oracle_path)
        mismatches = compare_evaluation(cpp_result, oracle_result)
        reporter.check("r1/r5/r6", f"{name}: zero matrix and attribution differences",
                       not mismatches, "; ".join(mismatches[:5]))

        reconcile_process = run_command([str(exe), "reconcile", "--main", str(batch_path),
                                         "--reference", str(reference_path), "--diff-out", str(diff_path)],
                                        root, timeout=60, expected_rc=0)
        diff_report = load_json(diff_path)
        reporter.check("r8", f"{name}: reconcile with independent reference has zero differences",
                       diff_report.get("verdict_difference_count") == 0 and
                       diff_report.get("hit_list_difference_count") == 0 and
                       diff_report.get("input_data_match") is True and
                       diff_report.get("status") == "match",
                       f"status={diff_report.get('status')} diffs={diff_report.get('verdict_difference_count')}")
        reporter.check("r8", f"{name}: reconcile CLI succeeds",
                       reconcile_process.returncode == 0)

        query0_path = query_dir / f"{name}.view0.json"
        run_command([str(exe), "query-view", "--input", str(batch_path), "--view", "0",
                     "--output", str(query0_path)], root, timeout=60)
        query0 = load_json(query0_path)
        cpp_view0 = cpp_result["views"][0]
        reporter.check("r7", f"{name}: view-0 query hit list matches output",
                       query0.get("hit_target_indices") == cpp_view0["hit_target_indices"] and
                       query0.get("hit_target_ids") == cpp_view0["hit_target_ids"] and
                       query0.get("view", {}).get("entry", {}).get("entry_index") == 0,
                       f"query_count={query0.get('hit_count')} output_count={cpp_view0.get('hit_count')}")

        if cpp_result.get("target_count", 0) > 0:
            target0_path = query_dir / f"{name}.target0.json"
            run_command([str(exe), "query-target", "--input", str(batch_path), "--target", "0",
                         "--output", str(target0_path)], root, timeout=60)
            target_query = load_json(target0_path)
            expected_vector = cpp_result["targets"][0]["results"]
            reporter.check("r7", f"{name}: target-0 query vector matches output",
                           target_query.get("result_vector") == expected_vector and
                           len(target_query.get("views", [])) == cpp_result["view_count"],
                           "target query vector mismatch")

        if name in query_all_views:
            for v in range(cpp_result["view_count"]):
                path = query_dir / f"{name}.view-{v:03d}.json"
                run_command([str(exe), "query-view", "--input", str(batch_path), "--view", str(v),
                             "--output", str(path)], root, timeout=60)
                query = load_json(path)
                expected_view = cpp_result["views"][v]
                ok = (query.get("hit_target_indices") == expected_view["hit_target_indices"] and
                      query.get("hit_target_ids") == expected_view["hit_target_ids"] and
                      query.get("view", {}).get("entry", {}).get("entry_index") == v and
                      all(item.get("decision") is True for item in query.get("hits", [])))
                reporter.check("r7", f"{name}: all-view query {v} corresponds to result", ok,
                               f"view={v}")
            target_count = int(cpp_result.get("target_count", 0))
            for v, view in enumerate(cpp_result["views"]):
                hit_set = set(view.get("hit_target_indices", []))
                if target_count > 0 and len(hit_set) < target_count:
                    missed_target = next(i for i in range(target_count) if i not in hit_set)
                    path = query_dir / f"{name}.view{v}.target{missed_target}.json"
                    run_command([str(exe), "query-view", "--input", str(batch_path), "--view", str(v),
                                 "--target", str(missed_target), "--output", str(path)], root, timeout=60)
                    missed_query = load_json(path)
                    missed_target_value = missed_query.get("target", {})
                    evidence = missed_target_value.get("evidence")
                    reporter.check("r7", f"{name}: missed-target explanation is consistent for view {v}",
                                   missed_target_value.get("decision") is False and
                                   isinstance(evidence, list) and
                                   bool(missed_query.get("view", {}).get("expression")),
                                   f"view={v} target={missed_target} evidence={len(evidence) if isinstance(evidence, list) else 'missing'}")
                    break

        summary = load_json(summary_path)
        all_metrics[name] = summary

    dense_meta = load_json(corpus / "dense" / "dense-meta.json")
    reporter.check("r6", "dense corpus hit ratio above 90%",
                   float(dense_meta["hit_ratio"]) > 0.90,
                   f"hit_ratio={dense_meta['hit_ratio']:.4f}")

    mutation_reference = load_json(reference := corpus / "edge-single" / "reference.json")
    mutation_reference["judgments"]["target_results"][0][0] = not mutation_reference["judgments"][
        "target_results"][0][0]
    mutated_view = mutation_reference["judgments"]["views"][0]
    mutated_view["hit_target_indices"] = [
        index for index in mutated_view.get("hit_target_indices", []) if index != 0]
    mutated_view["hit_target_ids"] = [
        target_id for target_id in mutated_view.get("hit_target_ids", []) if target_id != "T-SOLO"]
    mutated_view["hit_count"] = len(mutated_view["hit_target_indices"])
    mutation_path = mutation_dir / "flip-first-cell.json"
    write_json(mutation_path, mutation_reference)
    mutation_diff = mutation_dir / "flip-first-cell.diff.json"
    mutation_process = run_command([str(exe), "reconcile", "--main",
                                    str(corpus / "edge-single" / "batch.json"),
                                    "--reference", str(mutation_path), "--diff-out", str(mutation_diff)],
                                   root, timeout=60, expected_rc=3)
    mutation_report = load_json(mutation_diff)
    first = mutation_report.get("first_difference") or {}
    reporter.check("r8", "mutated reference returns rc=3", mutation_process.returncode == 3)
    reporter.check("r8", "first difference identifies target and view",
                   mutation_report.get("verdict_difference_count", 0) >= 1 and
                   first.get("target_id") == "T-SOLO" and first.get("view_id") == "SOLO-GE" and
                   first.get("target_index") == 0 and first.get("view_index") == 0,
                   json.dumps(first, ensure_ascii=False))

    input_mutation = load_json(corpus / "edge-single" / "reference.json")
    input_mutation["semantic_batch"]["batch_id"] = "MUTATED-INPUT-DATA"
    input_mutation_path = mutation_dir / "input-data-mismatch.json"
    input_diff_path = mutation_dir / "input-data-mismatch.diff.json"
    write_json(input_mutation_path, input_mutation)
    input_process = run_command([str(exe), "reconcile", "--main",
                                 str(corpus / "edge-single" / "batch.json"),
                                 "--reference", str(input_mutation_path),
                                 "--diff-out", str(input_diff_path)],
                                root, timeout=60, expected_rc=4)
    input_report = load_json(input_diff_path)
    reporter.check("r8", "input data difference is distinguished from verdict mismatch",
                   input_process.returncode == 4 and
                   input_report.get("input_data_match") is False and
                   input_report.get("verdict_difference_count") == 0 and
                   input_report.get("status") == "input_data_mismatch",
                   f"status={input_report.get('status')} path={input_report.get('input_difference_path')}")

    performance: dict[str, Any] = {}
    if not args.skip_long_bench:
        perf_report = run_bench(bench, out_dir, "perf-4000", 4000, 64)
        performance["perf_4000"] = check_bench_gate(reporter, perf_report, "r2/r3", "4000-batch perf",
                                                   batches_min=4000)
        dense_report = run_bench(bench, out_dir, "dense-4000", 4000, 32)
        performance["dense_4000"] = check_bench_gate(reporter, dense_report, "r6", "dense 4000-batch",
                                                     batches_min=4000)
        scale_report = run_bench(bench, out_dir, "scale4x-1001", 1001, 16)
        performance["scale4x"] = check_bench_gate(reporter, scale_report, "r4", "4x combo",
                                                 batches_min=1001)

        base_summary = results_dir / "scale-base.summary.json"
        scale_summary = results_dir / "scale-4x.summary.json"
        cli_base_rss = int(load_json(base_summary).get("peak_rss_kib", 0))
        cli_scale_rss = int(load_json(scale_summary).get("peak_rss_kib", 0))
        reporter.check("r3/r4", "1x streaming CLI peak RSS <= 96 MiB",
                       cli_base_rss / 1024 <= 96, f"{cli_base_rss / 1024:.2f} MiB")
        reporter.check("r4", "4x streaming CLI peak RSS <= 96 MiB",
                       cli_scale_rss / 1024 <= 96, f"{cli_scale_rss / 1024:.2f} MiB")

        memory_base = run_bench(bench, out_dir, "memory-base", 1, 0,
                                ["--mode", "generated", "--targets", "1024", "--views", "16",
                                 "--depth", "4"])
        memory_4x = run_bench(bench, out_dir, "memory-4x", 1, 0,
                              ["--mode", "generated", "--targets", "4096", "--views", "64",
                               "--depth", "5"])
        kernel_base_rss = int(memory_base.get("peak_rss_kib", 0))
        kernel_4x_rss = int(memory_4x.get("peak_rss_kib", 0))
        growth = kernel_4x_rss / max(1, kernel_base_rss)
        performance["memory_growth"] = {
            "cli_base_rss_kib": cli_base_rss, "cli_scale4x_rss_kib": cli_scale_rss,
            "kernel_base_rss_kib": kernel_base_rss, "kernel_scale4x_rss_kib": kernel_4x_rss,
            "growth_ratio": growth}
        reporter.check("r4", "kernel 4x RSS growth relative to 1x <= 1.6", growth <= 1.6,
                       f"base={kernel_base_rss}KiB 4x={kernel_4x_rss}KiB ratio={growth:.3f}")
        reporter.check("r3/r4", "kernel 1x/4x peak RSS <= 96 MiB",
                       kernel_base_rss / 1024 <= 96 and kernel_4x_rss / 1024 <= 96,
                       f"base={kernel_base_rss / 1024:.2f}MiB 4x={kernel_4x_rss / 1024:.2f}MiB")

    report = {"tool": "nightpatrol_acceptance", "overall_pass": reporter.passed,
              "check_count": len(reporter.checks), "failed_count": sum(not c["pass"] for c in reporter.checks),
              "performance": performance, "dataset_summaries": all_metrics, "checks": reporter.checks}
    write_json(out_dir / "acceptance-report.json", report)

    lines = [
        "NightPatrol acceptance summary",
        f"overall_pass={str(reporter.passed).lower()}",
        f"checks={len(reporter.checks)} passed={sum(c['pass'] for c in reporter.checks)} "
        f"failed={sum(not c['pass'] for c in reporter.checks)}",
    ]
    for key, metrics in performance.items():
        if key == "memory_growth":
            lines.append(f"memory_growth={metrics['growth_ratio']:.3f}x "
                         f"kernel_base={metrics['kernel_base_rss_kib']}KiB "
                         f"kernel_4x={metrics['kernel_scale4x_rss_kib']}KiB "
                         f"cli_4x={metrics['cli_scale4x_rss_kib']}KiB")
        else:
            lines.append(
                f"{key}: p99={metrics['p99_ms']:.4f}ms max/median={metrics['max_over_median']:.3f} "
                f"atom_cond/s={metrics['atom_condition_throughput']:,.0f} "
                f"cell/s={metrics['target_view_cell_throughput']:,.0f} rss={metrics['rss_mib']:.2f}MiB")
    (out_dir / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    artifacts_root = root / "artifacts"
    write_json(artifacts_root / "acceptance-report.json", report)
    (artifacts_root / "acceptance-summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_json(artifacts_root / "verdict.json", {
        "schema": "nightpatrol-verdict/v1",
        "overall_pass": reporter.passed,
        "check_count": len(reporter.checks),
        "failed_count": sum(not item["pass"] for item in reporter.checks),
        "summary": lines,
    })
    print("\n" + "\n".join(lines))
    return 0 if reporter.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
