#!/usr/bin/env python3
"""Full local acceptance for the waste-assignment kernel."""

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
from pathlib import Path
from typing import Any

from validate import compare_decisions_files, validate_run

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build" / "wasteassign"
GENERATOR = ROOT / "tools" / "generate_corpus.py"
REFERENCE = ROOT / "tools" / "reference.py"


def run(command: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(
        command,
        cwd=str(cwd or ROOT),
        text=True,
        capture_output=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            "command failed: " + " ".join(command) + "\nstdout:\n" + result.stdout + "\nstderr:\n" + result.stderr
        )
    return result


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any, indent: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def generate(root: Path, profile: str) -> dict[str, Any]:
    result = run(
        [
            sys.executable,
            str(GENERATOR),
            "--out",
            str(root),
            "--profile",
            profile,
        ]
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def make_reference(root: Path) -> Path:
    out = root / "reference"
    run([sys.executable, str(REFERENCE), "--manifest", str(root / "manifest.json"), "--out", str(out)])
    return out


def process_manifest(root: Path, out: Path, mode: str = "fast", extra: list[str] | None = None) -> dict[str, Any]:
    command = [
        str(BINARY),
        "process-manifest",
        "--manifest",
        str(root / "manifest.json"),
        "--out-dir",
        str(out),
        "--mode",
        mode,
    ]
    if extra:
        command.extend(extra)
    result = run(command)
    return json.loads(result.stdout.strip().splitlines()[-1])


def nearest_rank(values: list[int], percentile: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(math.ceil(percentile * len(ordered))) - 1))
    return ordered[index]


def timing_values(path: Path) -> list[int]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [int(row["elapsed_ns"]) for row in rows]


def bench(root: Path, mode: str, repeat: int, warmup: int, timings_path: Path) -> dict[str, Any]:
    timings_path.parent.mkdir(parents=True, exist_ok=True)
    result = run(
        [
            str(BINARY),
            "bench",
            "--manifest",
            str(root / "manifest.json"),
            "--mode",
            mode,
            "--repeat",
            str(repeat),
            "--warmup",
            str(warmup),
            "--timings",
            str(timings_path),
        ]
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def read_all_events(root: Path) -> list[dict[str, Any]]:
    manifest = read_json(root / "manifest.json")
    events = []
    for batch in manifest["batches"]:
        for line in (root / batch["path"]).read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    return events


class SplitMix64:
    def __init__(self, seed: int) -> None:
        self.state = seed & ((1 << 64) - 1)

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & ((1 << 64) - 1)
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & ((1 << 64) - 1)
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & ((1 << 64) - 1)
        return z ^ (z >> 31)


def write_manifest_with_events(
    directory: Path,
    geometry_value: str,
    events: list[dict[str, Any]],
    sizes: list[int] | None = None,
    batch_size: int = 2000,
    profile: str = "variant",
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    batch_dir = directory / "batches"
    batch_dir.mkdir(parents=True, exist_ok=True)
    batches = []
    if sizes is None:
        sizes = [batch_size] * (len(events) // batch_size)
        if len(events) % batch_size:
            sizes.append(len(events) % batch_size)
    if not sizes and events:
        sizes = [len(events)]
    cursor = 0
    for index, size in enumerate(sizes):
        size = min(size, len(events) - cursor)
        if size <= 0:
            continue
        batch_id = f"V{index:05d}"
        rel = f"batches/{batch_id}.jsonl"
        with (directory / rel).open("w", encoding="utf-8", newline="\n") as handle:
            for event in events[cursor : cursor + size]:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        batches.append({"batch_id": batch_id, "path": rel, "event_count": size})
        cursor += size
    if cursor < len(events):
        rel = "batches/V99999.jsonl"
        with (directory / rel).open("w", encoding="utf-8", newline="\n") as handle:
            for event in events[cursor:]:
                handle.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
        batches.append({"batch_id": "V99999", "path": rel, "event_count": len(events) - cursor})
    if not batches:
        rel = "batches/V00000.jsonl"
        (directory / rel).write_text("", encoding="utf-8")
        batches.append({"batch_id": "V00000", "path": rel, "event_count": 0})
    manifest = {
        "schema": "waste-manifest-v1",
        "profile": profile,
        "geometry": geometry_value,
        "batch_size": batch_size,
        "event_count": len(events),
        "batches": batches,
    }
    write_json(directory / "manifest.json", manifest)


def check_record(
    checks: list[dict[str, Any]],
    check_id: str,
    description: str,
    actual: Any,
    threshold: Any,
    passed: bool,
) -> None:
    checks.append(
        {
            "id": check_id,
            "description": description,
            "actual": actual,
            "threshold": threshold,
            "passed": bool(passed),
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", default=str(ROOT / "artifacts" / "acceptance-work"))
    parser.add_argument("--reports", default=str(ROOT / "reports"))
    args = parser.parse_args()
    work = Path(args.work)
    reports = Path(args.reports)
    work.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)
    if not BINARY.exists():
        raise SystemExit("build/wasteassign not found; run ./build.sh first")

    checks: list[dict[str, Any]] = []
    profile_reports: dict[str, Any] = {}
    aggregate_diffs: list[dict[str, Any]] = []
    profile_generation = {}

    profiles = [
        ("base", "base"),
        ("boundary25", "boundary25"),
        ("empty", "empty"),
        ("single", "single"),
        ("samepoint", "samepoint"),
        ("triangle", "triangle"),
        ("nearhole", "nearhole"),
        ("scale4x", "scale4x"),
    ]
    base_state_path = work / "base" / "state.json"
    for label, profile in profiles:
        root = work / label
        generation = generate(root, profile)
        profile_generation[label] = generation
        make_reference(root)
        extra = ["--state-out", str(root / "state.json")] if label == "base" else None
        process_manifest(root, root / "kernel", "fast", extra)
        validation = validate_run(root / "manifest.json", root / "kernel", root / "reference")
        profile_reports[label] = {
            "generation": generation,
            "validation": {k: v for k, v in validation.items() if k != "differences"},
        }
        for diff in validation["differences"]:
            item = dict(diff)
            item["profile"] = label
            aggregate_diffs.append(item)

    all_zero = all(report["validation"]["difference_count"] == 0 for report in profile_reports.values())
    check_record(checks, "r1_reference_zero_difference", "全部剖面逐事件归属与独立参考零差异", all_zero, True, all_zero)
    boundary_validation = profile_reports["boundary25"]["validation"]
    boundary_ok = (
        boundary_validation["boundary_ratio"] >= 0.25
        and boundary_validation["boundary_without_ownership_count"] == 0
        and boundary_validation["boundary_ambiguous_count"] == 0
    )
    check_record(
        checks,
        "r2_boundary_stress_unique",
        "边界事件占比≥25%时仍唯一归属并带裁决",
        {
            "boundary_ratio": boundary_validation["boundary_ratio"],
            "without_ownership": boundary_validation["boundary_without_ownership_count"],
            "ambiguous": boundary_validation["boundary_ambiguous_count"],
        },
        {"boundary_ratio_min": 0.25, "without_ownership": 0, "ambiguous": 0},
        boundary_ok,
    )
    summary_ok = all(
        report["validation"]["summary_difference_count"] == 0
        for report in profile_reports.values()
    )
    check_record(
        checks,
        "r3_summary_self_consistent",
        "明细反算的区域/片区汇总与参考逐项一致",
        summary_ok,
        True,
        summary_ok,
    )
    evidence_ok = all(
        report["validation"]["missing_evidence_count"] == 0
        and report["validation"]["orphan_evidence_count"] == 0
        and report["validation"]["evidence_difference_count"] == 0
        for report in profile_reports.values()
    )
    check_record(
        checks,
        "r7_evidence_one_to_one",
        "每条事件恰好一条依据记录且区域指向一致",
        evidence_ok,
        True,
        evidence_ok,
    )

    edge_ok = all(
        profile_reports[label]["validation"]["difference_count"] == 0
        for label in ("empty", "single", "samepoint", "triangle", "nearhole")
    )
    check_record(
        checks,
        "r8_edge_configurations",
        "空批/单事件/同点/三角形/近满内洞均不崩溃且零差异",
        edge_ok,
        True,
        edge_ok,
    )

    nearhole_rows = [
        json.loads(line)
        for line in (work / "nearhole" / "kernel" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    hole_interior_ok = all(
        not row["assigned"]
        for row in nearhole_rows
        if row["evidence_category"] == "inside_hole"
    )
    check_record(
        checks,
        "r8_hole_interior_not_counted",
        "近满内洞内部事件不计入洞主片区",
        hole_interior_ok,
        True,
        hole_interior_ok,
    )

    base_rows = [
        json.loads(line)
        for line in (work / "base" / "kernel" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_container: dict[tuple[str, int], set[str]] = {}
    for row in base_rows:
        by_container.setdefault((row["container_id"], int(row["net_weight_g"])), set()).add(row["area_id"])
    duplicate_consistency = all(len(areas) <= 1 for areas in by_container.values())
    repeated_groups = sum(1 for areas in by_container.values() if len(areas) == 1)
    check_record(
        checks,
        "r1_same_container_weight_consistent",
        "同一容器同一净重的跨班次事件不翻转片区",
        {"groups": repeated_groups, "max_distinct_areas": max((len(v) for v in by_container.values()), default=0)},
        1,
        duplicate_consistency,
    )

    bench_dir = reports / "bench"
    bench_dir.mkdir(parents=True, exist_ok=True)
    fast_timings = bench_dir / "base-fast.jsonl"
    naive_timings = bench_dir / "base-naive.jsonl"
    fast_summary = bench(work / "base", "fast", 50, 8, fast_timings)
    naive_summary = bench(work / "base", "naive", 8, 2, naive_timings)
    fast_values = timing_values(fast_timings)
    naive_values = timing_values(naive_timings)
    fast_throughput = float(fast_summary["throughput_events_per_sec"])
    naive_throughput = float(naive_summary["throughput_events_per_sec"])
    speedup = fast_throughput / naive_throughput if naive_throughput else 0.0
    fast_p95_ns = nearest_rank(fast_values, 0.95)
    naive_median_ns = int(statistics.median(naive_values)) if naive_values else 0
    p95_ratio = fast_p95_ns / naive_median_ns if naive_median_ns else float("inf")
    steps = max(0, int(math.floor((speedup - 3.0) / 0.5 + 1e-12)))
    allowed_p95_ratio = min(1.5, 1.2 + 0.1 * steps)
    throughput_ok = speedup >= 3.0
    tail_ok = p95_ratio <= allowed_p95_ratio and p95_ratio <= 1.5
    check_record(
        checks,
        "r4_throughput_speedup",
        "快速内核整批吞吐相对逐事件重算基线",
        {"speedup": speedup, "fast_events_per_sec": fast_throughput, "naive_events_per_sec": naive_throughput},
        {"speedup_min": 3.0},
        throughput_ok,
    )
    check_record(
        checks,
        "r4_batch_p95",
        "单次批次耗时 P95 相对基线中位",
        {
            "fast_p95_ms": fast_p95_ns / 1e6,
            "naive_median_ms": naive_median_ns / 1e6,
            "ratio": p95_ratio,
            "allowed_ratio": allowed_p95_ratio,
        },
        {"allowed_ratio_max": allowed_p95_ratio, "hard_max": 1.5},
        tail_ok,
    )

    # Whole-process wall clock comparison for the same day manifest.
    wall_fast_out = work / "wall-fast"
    wall_naive_out = work / "wall-naive"
    start = time.perf_counter()
    process_manifest(work / "base", wall_fast_out, "fast")
    fast_wall_s = time.perf_counter() - start
    start = time.perf_counter()
    process_manifest(work / "base", wall_naive_out, "naive")
    naive_wall_s = time.perf_counter() - start
    wall_speedup = naive_wall_s / fast_wall_s if fast_wall_s else 0.0
    wall_ok = wall_speedup >= 3.0
    check_record(
        checks,
        "r4_external_wall_speedup",
        "外部进程连续处理全日清单的墙钟吞吐比",
        {"speedup": wall_speedup, "fast_s": fast_wall_s, "naive_s": naive_wall_s},
        {"speedup_min": 3.0},
        wall_ok,
    )

    # Memory probes: fresh processes, streaming production path.
    fast_base_metrics = process_manifest(work / "base", work / "mem-fast-base", "fast")
    del fast_base_metrics
    fast_base_hwm = read_json(work / "mem-fast-base" / "metrics.json")["peak_rss_kb"]
    naive_base_metrics = process_manifest(work / "base", work / "mem-naive-base", "naive")
    del naive_base_metrics
    naive_base_hwm = read_json(work / "mem-naive-base" / "metrics.json")["peak_rss_kb"]
    fast_4x_hwm = read_json(work / "scale4x" / "kernel" / "metrics.json")["peak_rss_kb"]
    rss_ratio = fast_base_hwm / naive_base_hwm if naive_base_hwm else float("inf")
    growth_ratio = fast_4x_hwm / fast_base_hwm if fast_base_hwm else float("inf")
    rss_ok = rss_ratio <= 1.6
    growth_ok = growth_ratio <= 1.3
    check_record(
        checks,
        "r5_peak_rss_ratio",
        "快速路径峰值 RSS 相对逐事件重算基线",
        {"fast_base_kb": fast_base_hwm, "naive_base_kb": naive_base_hwm, "ratio": rss_ratio},
        {"ratio_max": 1.6},
        rss_ok,
    )
    check_record(
        checks,
        "r5_4x_memory_growth",
        "事件量扩至 4 倍时快速路径峰值 RSS 增长",
        {"base_kb": fast_base_hwm, "scale4x_kb": fast_4x_hwm, "ratio": growth_ratio},
        {"ratio_max": 1.3},
        growth_ok,
    )

    # Split and reorder the same day with a different batch layout, reusing state.
    base_events = read_all_events(work / "base")
    rng = SplitMix64(0xD15EA5E)
    shuffled = list(base_events)
    for i in range(len(shuffled) - 1, 0, -1):
        j = rng.next() % (i + 1)
        shuffled[i], shuffled[j] = shuffled[j], shuffled[i]
    split_root = work / "split"
    sizes = [37, 103, 211, 509, 997, 1999, 4001, 7001]
    write_manifest_with_events(
        split_root,
        "../base/geometry.json",
        shuffled,
        sizes=sizes,
        profile="split-reorder",
    )
    split_run = process_manifest(
        split_root,
        split_root / "kernel",
        "fast",
        ["--state-in", str(base_state_path), "--state-out", str(split_root / "state.json")],
    )
    split_diffs, split_diff_count = compare_decisions_files(
        split_root / "kernel" / "decisions.jsonl",
        work / "base" / "kernel" / "decisions.jsonl",
    )
    split_metrics = read_json(split_root / "kernel" / "metrics.json")
    split_summary_ok = all(
        read_json(split_root / "kernel" / name) == read_json(work / "base" / "kernel" / name)
        for name in ("region_summary.json", "area_summary.json", "unassigned_summary.json")
    )
    split_ok = (
        split_diff_count == 0
        and split_summary_ok
        and not split_metrics["state_invalidated"]
        and split_metrics["state_hit_count"] >= len(base_events)
    )
    check_record(
        checks,
        "r6_split_order_consistency",
        "不同批次切分与提交顺序逐事件及汇总一致",
        {
            "differences": split_diff_count,
            "summaries_equal": split_summary_ok,
            "state_hits": split_metrics["state_hit_count"],
            "events": len(base_events),
        },
        {"differences": 0, "summaries_equal": True},
        split_ok,
    )
    reuse_rss_ratio = (
        split_metrics["peak_rss_kb"] / naive_base_hwm if naive_base_hwm else float("inf")
    )
    reuse_rss_ok = reuse_rss_ratio <= 1.6
    check_record(
        checks,
        "r5_reuse_peak_rss_ratio",
        "状态复用路径峰值 RSS 相对逐事件重算基线",
        {
            "reuse_kb": split_metrics["peak_rss_kb"],
            "naive_base_kb": naive_base_hwm,
            "ratio": reuse_rss_ratio,
        },
        {"ratio_max": 1.6},
        reuse_rss_ok,
    )
    write_json(reports / "split-reorder-diff.json", {"difference_count": split_diff_count, "differences": split_diffs}, 2)

    # Change geometry while reusing the previous cache: cache must invalidate.
    base_geometry = read_json(work / "base" / "geometry.json")
    mutated_root = work / "mutated-geometry"
    mutated_root.mkdir(parents=True, exist_ok=True)
    mutated_geometry = json.loads(json.dumps(base_geometry))
    for area in mutated_geometry["areas"]:
        if area["area_id"] == "A00000":
            area["outer"][1][0] = 200
            area["outer"][2][0] = 200
            break
    write_json(mutated_root / "geometry.json", mutated_geometry)
    write_manifest_with_events(
        mutated_root,
        "geometry.json",
        base_events,
        sizes=[2000] * (len(base_events) // 2000),
        profile="mutated-geometry",
    )
    make_reference(mutated_root)
    process_manifest(mutated_root, mutated_root / "full", "fast")
    process_manifest(
        mutated_root,
        mutated_root / "reuse",
        "fast",
        ["--state-in", str(base_state_path), "--state-out", str(mutated_root / "state.json")],
    )
    mutation_diffs, mutation_diff_count = compare_decisions_files(
        mutated_root / "reuse" / "decisions.jsonl",
        mutated_root / "full" / "decisions.jsonl",
    )
    mutated_validation = validate_run(
        mutated_root / "manifest.json", mutated_root / "full", mutated_root / "reference"
    )
    mutation_metrics = read_json(mutated_root / "reuse" / "metrics.json")
    geometry_change_ok = (
        mutation_diff_count == 0
        and mutation_metrics["state_invalidated"]
        and mutated_validation["difference_count"] == 0
    )
    check_record(
        checks,
        "r6_geometry_change_full_equivalence",
        "边界变化后复用状态与全量重算逐事件一致且参考仍成立",
        {
            "reuse_vs_full_differences": mutation_diff_count,
            "state_invalidated": mutation_metrics["state_invalidated"],
            "reference_differences": mutated_validation["difference_count"],
        },
        {"differences": 0, "state_invalidated": True},
        geometry_change_ok,
    )

    # Change event contents: weights change and some points move.
    content_root = work / "changed-events"
    changed = json.loads(json.dumps(base_events))
    for index, event in enumerate(changed):
        event["net_weight_g"] = int(event["net_weight_g"]) + 777 + (index % 19)
        if index % 5 == 0:
            event["x"] = int(event["x"]) + 17
            event["y"] = int(event["y"]) + 23
    write_manifest_with_events(
        content_root,
        "../base/geometry.json",
        changed,
        sizes=[2000] * (len(changed) // 2000) + ([len(changed) % 2000] if len(changed) % 2000 else []),
        profile="changed-events",
    )
    make_reference(content_root)
    process_manifest(content_root, content_root / "full", "fast")
    process_manifest(
        content_root,
        content_root / "reuse",
        "fast",
        ["--state-in", str(base_state_path), "--state-out", str(content_root / "state.json")],
    )
    content_diffs, content_diff_count = compare_decisions_files(
        content_root / "reuse" / "decisions.jsonl",
        content_root / "full" / "decisions.jsonl",
    )
    content_validation = validate_run(
        content_root / "manifest.json", content_root / "full", content_root / "reference"
    )
    content_metrics = read_json(content_root / "reuse" / "metrics.json")
    content_ok = (
        content_diff_count == 0
        and not content_metrics["state_invalidated"]
        and content_metrics["state_hit_count"] > 0
        and content_metrics["state_miss_count"] > 0
        and content_validation["difference_count"] == 0
    )
    check_record(
        checks,
        "r6_event_content_change_full_equivalence",
        "事件净重与点位变化后增量复用与全量重算逐事件一致",
        {
            "reuse_vs_full_differences": content_diff_count,
            "state_hits": content_metrics["state_hit_count"],
            "state_misses": content_metrics["state_miss_count"],
            "reference_differences": content_validation["difference_count"],
        },
        {"differences": 0, "hits": ">0", "misses": ">0"},
        content_ok,
    )
    write_json(reports / "reuse-diff.json", {"difference_count": content_diff_count, "differences": content_diffs}, 2)

    diff_output = {
        "schema": "waste-diff-list-v1",
        "difference_count": len(aggregate_diffs),
        "profiles": [
            {
                "profile": label,
                "difference_count": profile_reports[label]["validation"]["difference_count"],
                "differences": [],
            }
            for label in profile_reports
        ],
        "differences": aggregate_diffs,
    }
    write_json(reports / "diff-list.json", diff_output, 2)

    overall_passed = all(check["passed"] for check in checks)
    cpu_model = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    environment = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": cpu_model,
        "logical_cpus": os.cpu_count(),
        "compiler": run(["/usr/bin/g++", "--version"]).stdout.splitlines()[0],
        "binary": str(BINARY),
        "git_sha": run(["git", "rev-parse", "HEAD"], check=False).stdout.strip() or "unknown",
    }
    acceptance = {
        "schema": "waste-acceptance-v1",
        "overall_passed": overall_passed,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "environment": environment,
        "thresholds": {
            "speedup_min": 3.0,
            "p95_ratio_base": 1.2,
            "p95_ratio_hard_max": 1.5,
            "p95_relax_per_0_5_speedup": 0.1,
            "peak_rss_ratio_max": 1.6,
            "scale4x_rss_ratio_max": 1.3,
            "boundary_ratio_min": 0.25,
        },
        "profiles": profile_reports,
        "performance": {
            "fast_bench": fast_summary,
            "naive_bench": naive_summary,
            "speedup": speedup,
            "fast_p95_ns": fast_p95_ns,
            "naive_median_ns": naive_median_ns,
            "p95_median_ratio": p95_ratio,
            "allowed_p95_ratio": allowed_p95_ratio,
            "external_wall_speedup": wall_speedup,
            "fast_wall_s": fast_wall_s,
            "naive_wall_s": naive_wall_s,
            "fast_base_hwm_kb": fast_base_hwm,
            "naive_base_hwm_kb": naive_base_hwm,
            "fast_4x_hwm_kb": fast_4x_hwm,
            "rss_ratio": rss_ratio,
            "rss_4x_growth_ratio": growth_ratio,
            "reuse_rss_ratio": reuse_rss_ratio,
        },
        "checks": checks,
        "diff_list": str(reports / "diff-list.json"),
    }
    write_json(reports / "acceptance.json", acceptance, 2)

    markdown = [
        "# 城市废物收运归属内核验收报告",
        "",
        f"- 总体结论: **{'PASS' if overall_passed else 'FAIL'}**",
        f"- 生成时间: {acceptance['generated_utc']}",
        f"- 编译器: {environment['compiler']}",
        "",
        "## 业务闸门",
        "",
        "| 检查 | 实测 | 界限 | 结论 |",
        "| --- | --- | --- | --- |",
    ]
    for check in checks:
        markdown.append(
            f"| {check['id']} | `{json.dumps(check['actual'], ensure_ascii=False)}` | "
            f"`{json.dumps(check['threshold'], ensure_ascii=False)}` | {'PASS' if check['passed'] else 'FAIL'} |"
        )
    markdown.extend(
        [
            "",
            "## 关键实测",
            "",
            f"- 基准吞吐: 快速 {fast_throughput:,.0f} events/s；逐事件重算 {naive_throughput:,.0f} events/s；"
            f"倍数 {speedup:.3f}x。",
            f"- 批次尾耗时: 快速 P95 {fast_p95_ns/1e6:.3f} ms；基线中位 {naive_median_ns/1e6:.3f} ms；"
            f"比值 {p95_ratio:.3f}（允许 {allowed_p95_ratio:.3f}）。",
            f"- 外部墙钟: 快速 {fast_wall_s:.3f}s；逐事件重算 {naive_wall_s:.3f}s；倍数 {wall_speedup:.3f}x。",
            f"- RSS: 快速基准 {fast_base_hwm} KiB；重算基准 {naive_base_hwm} KiB；4×事件 {fast_4x_hwm} KiB；"
            f"比值 {rss_ratio:.3f}；4×增长 {growth_ratio:.3f}。",
            f"- 状态复用 RSS: {split_metrics['peak_rss_kb']} KiB；相对基线 {reuse_rss_ratio:.3f}。",
            f"- 差异清单: `{reports / 'diff-list.json'}`，差异数 {len(aggregate_diffs)}。",
            "",
            "## 剖面",
            "",
            "| 剖面 | 事件 | 边界数 | 边界占比 | 差异 | 证据缺失/孤立 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for label, report in profile_reports.items():
        validation = report["validation"]
        markdown.append(
            f"| {label} | {validation['kernel_event_count']} | {validation['boundary_event_count']} | "
            f"{validation['boundary_ratio']:.3f} | {validation['difference_count']} | "
            f"{validation['missing_evidence_count']}/{validation['orphan_evidence_count']} |"
        )
    markdown.append("")
    (reports / "acceptance.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    print(json.dumps({"overall_passed": overall_passed, "checks": len(checks),
                      "failed": [c["id"] for c in checks if not c["passed"]],
                      "speedup": speedup, "p95_ratio": p95_ratio,
                      "rss_ratio": rss_ratio, "rss_4x_growth": growth_ratio}, ensure_ascii=False))
    return 0 if overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
