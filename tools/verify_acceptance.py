#!/usr/bin/env python3
"""Independent end-to-end acceptance for segmentledger.

The C++ implementation and this oracle share only the documented SLR1 wire
format.  This script recomputes every expected total/count directly from the
binary bytes, exercises cut/declaration permutations and stateful calls,
checks diagnostic locations, and measures the required scale gates.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import struct
import subprocess
import sys
import time
from pathlib import Path

MAGIC = 0x31524C53
WIRE = struct.Struct("<IIHHqII")


class Reporter:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def check(self, requirement: str, name: str, condition: bool, detail: str = "") -> bool:
        item = {
            "requirement": requirement,
            "name": name,
            "pass": bool(condition),
            "detail": detail,
        }
        self.checks.append(item)
        print(f"[{'PASS' if condition else 'FAIL'}] {requirement} {name}" +
              (f" -- {detail}" if detail and not condition else ""))
        return bool(condition)

    @property
    def passed(self) -> bool:
        return all(item["pass"] for item in self.checks)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def format_milli(value: int) -> str:
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    return f"{sign}{magnitude // 1000}.{magnitude % 1000:03d}"


def percentile_nearest_rank(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(percentile * len(ordered)) - 1)
    return ordered[min(index, len(ordered) - 1)]


def _cpu_snapshot() -> dict[int, tuple[int, int]]:
    snapshot: dict[int, tuple[int, int]] = {}
    try:
        for line in Path("/proc/stat").read_text().splitlines():
            if not line.startswith("cpu"):
                continue
            parts = line.split()
            if not parts[0][3:].isdigit():
                continue
            cpu = int(parts[0][3:])
            values = list(map(int, parts[1:]))
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            snapshot[cpu] = (idle, sum(values))
    except OSError:
        return {}
    return snapshot


def choose_quiet_cpu(allowed: set[int]) -> int | None:
    if not allowed:
        return None
    first = _cpu_snapshot()
    time.sleep(0.2)
    second = _cpu_snapshot()
    best_cpu = min(allowed)
    best_busy = float("inf")
    for cpu in allowed:
        if cpu not in first or cpu not in second:
            continue
        idle_before, total_before = first[cpu]
        idle_after, total_after = second[cpu]
        total_delta = max(1, total_after - total_before)
        busy_ratio = ((total_after - total_before) - (idle_after - idle_before)) / total_delta
        if busy_ratio < best_busy:
            best_busy = busy_ratio
            best_cpu = cpu
    return best_cpu


def oracle_manifest(manifest_path: Path, declaration_path: Path | None = None) -> dict:
    manifest = load_json(manifest_path)
    manifest_dir = manifest_path.parent
    decl_path = (declaration_path or (manifest_dir / manifest["declaration"])).resolve()
    declaration = load_json(decl_path)
    expected = {
        segment["code"]: {
            "total": 0,
            "count": 0,
            "batch_count": 0,
            "batches": set(),
            "first": None,
            "last": None,
        }
        for segment in declaration["segments"]
    }
    global_total = 0
    global_count = 0
    global_index = 0
    for sequence, batch in enumerate(manifest["batches"]):
        batch_path = manifest_dir / batch["path"]
        data = batch_path.read_bytes()
        if len(data) % WIRE.size != 0:
            raise AssertionError(f"truncated SLR1 batch: {batch_path}")
        for record_index, offset in enumerate(range(0, len(data), WIRE.size)):
            magic, _ply, _channel, _step, load_milli, code, _reserved = WIRE.unpack_from(data, offset)
            if magic != MAGIC:
                raise AssertionError(f"bad magic in {batch_path} at {offset}")
            if code not in expected:
                raise AssertionError(f"undeclared code {code} in {batch_path} at {offset}")
            segment = expected[code]
            location = {
                "batch_id": batch["id"],
                "path": str(batch_path.resolve()),
                "batch_sequence": sequence,
                "global_record_index": global_index,
                "record_index": record_index,
                "byte_offset": offset,
            }
            segment["total"] += load_milli
            segment["count"] += 1
            global_total += load_milli
            global_count += 1
            if segment["count"] == 1:
                segment["first"] = location
            if batch["id"] not in segment["batches"]:
                segment["batches"].add(batch["id"])
                segment["batch_count"] += 1
            segment["last"] = location
            global_index += 1
    return {
        "declaration": declaration,
        "declaration_path": str(decl_path.resolve()),
        "segments": expected,
        "total_records": global_count,
        "global_total": global_total,
    }


def run_cli(exe: Path, root: Path, arguments: list[str], expected_rc: int = 0) -> subprocess.CompletedProcess:
    process = subprocess.run(
        [str(exe), *arguments],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != expected_rc:
        print("COMMAND FAILED:", " ".join([str(exe), *arguments]), file=sys.stderr)
        print("STDOUT:", process.stdout, file=sys.stderr)
        print("STDERR:", process.stderr, file=sys.stderr)
        raise AssertionError(f"expected rc={expected_rc}, got {process.returncode}")
    return process


def compare_result(reporter: Reporter, label: str, result_path: Path, oracle: dict,
                   requirement: str = "r1") -> dict[str, tuple[int, int]]:
    result = load_json(result_path)
    by_code = {segment["code"]: segment for segment in result["segments"]}
    canonical: dict[str, tuple[int, int]] = {}
    reporter.check(requirement, f"{label}: global record count",
                   result["totals"]["record_count"] == oracle["total_records"],
                   f"actual={result['totals']['record_count']} expected={oracle['total_records']}")
    reporter.check(requirement, f"{label}: global total",
                   int(result["totals"]["global_total_milli"]) == oracle["global_total"],
                   f"actual={result['totals']['global_total_milli']} expected={oracle['global_total']}")
    for code, expected in oracle["segments"].items():
        actual = by_code.get(code)
        if actual is None:
            reporter.check(requirement, f"{label}: segment {code} present", False, "missing result segment")
            continue
        actual_total = int(actual["total_milli"])
        reporter.check(requirement, f"{label}: segment {code} total",
                       actual_total == expected["total"],
                       f"actual={actual_total} expected={expected['total']}")
        reporter.check(requirement, f"{label}: segment {code} count",
                       actual["count"] == expected["count"],
                       f"actual={actual['count']} expected={expected['count']}")
        reporter.check(requirement, f"{label}: segment {code} fixed decimal",
                        actual["total_value"] == format_milli(expected["total"]),
                        f"actual={actual['total_value']} expected={format_milli(expected['total'])}")
        canonical[str(code)] = (actual_total, actual["count"])
        if expected["count"] == 0:
            reporter.check(requirement, f"{label}: empty segment {code} retained",
                           actual["count"] == 0 and actual["first_location"] is None
                           and actual["last_location"] is None)
        else:
            last = actual.get("last_location")
            expected_last = expected["last"]
            location_ok = (
                last is not None
                and last["batch_id"] == expected_last["batch_id"]
                and last["record_index"] == expected_last["record_index"]
                and last["byte_offset"] == expected_last["byte_offset"]
                and Path(last["path"]).resolve() == Path(expected_last["path"]).resolve()
            )
            reporter.check("r6", f"{label}: segment {code} location traceable", location_ok,
                           f"actual={last} expected={expected_last}")
    reporter.check(requirement, f"{label}: zero reported differences",
                    result.get("difference_count") == 0 and result.get("differences") == [])
    reporter.check("r2", f"{label}: unique attribution",
                    result["attribution"]["duplicate_segment_codes"] == 0
                    and result["attribution"]["undeclared_codes"] == []
                    and result["attribution"]["declared_segment_count"] == len(oracle["segments"]))
    return canonical


def measure_subprocess_gate(root: Path, corpus: Path, verify_dir: Path, calls: int = 41,
                             warmup: int = 5) -> dict:
    exe = root / "build" / "segment_ledger"
    perf_dir = verify_dir / "perf"
    perf_dir.mkdir(parents=True, exist_ok=True)
    original_affinity = None
    pinned_cpu = None
    try:
        original_affinity = os.sched_getaffinity(0)
        pinned_cpu = choose_quiet_cpu(original_affinity) or min(original_affinity)
        os.sched_setaffinity(0, {pinned_cpu})
    except (AttributeError, OSError):
        pinned_cpu = None

    samples = {"scale_4k": [], "scale_300k": []}
    rusage_max = {"scale_4k": 0, "scale_300k": 0}

    def one_call(scale: str, index: int) -> tuple[float, int]:
        output = perf_dir / f"{scale}-{index}.json"
        arguments = [
            str(exe), "aggregate",
            "--declaration", str(corpus / scale / "declaration.json"),
            "--manifest", str(corpus / scale / "manifest_whole.json"),
            "--out", str(output),
        ]
        started = time.perf_counter()
        process = subprocess.Popen(arguments, cwd=root, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.PIPE)
        _pid, status, usage = os.wait4(process.pid, 0)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        stderr = process.stderr.read().decode(encoding="utf-8", errors="replace") if process.stderr else ""
        if os.waitstatus_to_exitcode(status) != 0:
            raise AssertionError(f"performance call failed for {scale}: {stderr}")
        rusage_max[scale] = max(rusage_max[scale], usage.ru_maxrss)
        return elapsed_ms, usage.ru_maxrss

    try:
        for index in range(warmup):
            one_call("scale_4k", 900 + index)
            one_call("scale_300k", 900 + index)
        for index in range(calls):
            for scale in ("scale_4k", "scale_300k"):
                elapsed_ms, _rss = one_call(scale, index)
                samples[scale].append(elapsed_ms)
    finally:
        if original_affinity is not None:
            try:
                os.sched_setaffinity(0, original_affinity)
            except OSError:
                pass

    scale_records = {"scale_4k": 4096, "scale_300k": 307200}
    stats = {}
    for scale, values in samples.items():
        mean_ms = statistics.mean(values)
        stats[scale] = {
            "calls": len(values),
            "mean_ms": mean_ms,
            "p95_ms": percentile_nearest_rank(values, 0.95),
            "max_ms": max(values),
            "min_ms": min(values),
            "stddev_ms": statistics.pstdev(values),
            "throughput_records_per_second": scale_records[scale] / (mean_ms / 1000.0),
            "child_ru_maxrss_kib_max": rusage_max[scale],
            "samples_ms": [round(value, 6) for value in values],
        }
    ratios = {
        "throughput_large_over_small": stats["scale_300k"]["throughput_records_per_second"]
        / stats["scale_4k"]["throughput_records_per_second"],
        "p95_large_over_small": stats["scale_300k"]["p95_ms"] / stats["scale_4k"]["p95_ms"],
        "max_large_over_small": stats["scale_300k"]["max_ms"] / stats["scale_4k"]["max_ms"],
        "child_rss_growth_large_over_small": rusage_max["scale_300k"] / max(1, rusage_max["scale_4k"]),
    }
    return {"cpu_affinity_pinned": pinned_cpu, "stats": stats, "ratios": ratios,
            "limits": {"throughput_ratio_min": 15.0, "p95_ratio_max": 5.0,
                       "max_ratio_max": 5.0, "large_rss_mib_max": 96.0,
                       "rss_growth_ratio_max": 4.0}}


def measure_repeat_throughput(root: Path, bench: Path, manifest: Path,
                               verify_dir: Path, run_count: int = 5) -> dict:
    original_affinity = None
    pinned_cpu = None
    try:
        original_affinity = os.sched_getaffinity(0)
        pinned_cpu = choose_quiet_cpu(original_affinity) or min(original_affinity)
        os.sched_setaffinity(0, {pinned_cpu})
    except (AttributeError, OSError):
        pinned_cpu = None

    run_values = []
    run_details = []
    try:
        for index in range(run_count):
            output = verify_dir / f"bench_repeat_run_{index}.json"
            process = subprocess.run(
                [str(bench), "--manifest", str(manifest), "--rounds", "31",
                 "--warmup", "5", "--out", str(output)],
                cwd=root, text=True, capture_output=True, check=False,
            )
            if process.returncode != 0:
                raise AssertionError(f"repeat bench failed: {process.stderr}")
            report = load_json(output)
            throughput = report["throughput_rps"]
            mean_rps = float(throughput.get("aggregate", throughput["mean"]))
            run_values.append(mean_rps)
            run_details.append({"run": index, "mean_rps": mean_rps,
                                 "within_run_cv_ratio": throughput["cv_ratio"]})

        detailed_output = verify_dir / "bench-repeat-300k.json"
        detailed = subprocess.run(
            [str(bench), "--manifest", str(manifest), "--rounds", "31",
             "--warmup", "5", "--out", str(detailed_output)],
            cwd=root, text=True, capture_output=True, check=False,
        )
        if detailed.returncode != 0:
            raise AssertionError(f"detailed repeat bench failed: {detailed.stderr}")
        detailed_report = load_json(detailed_output)
    finally:
        if original_affinity is not None:
            try:
                os.sched_setaffinity(0, original_affinity)
            except OSError:
                pass

    mean_rps = statistics.mean(run_values)
    stddev_rps = statistics.pstdev(run_values)
    cv_ratio = stddev_rps / mean_rps if mean_rps else 1.0
    return {
        "cpu_affinity_pinned": pinned_cpu,
        "run_count": run_count,
        "run_mean_rps": mean_rps,
        "run_stddev_rps": stddev_rps,
        "cv_ratio": cv_ratio,
        "cv_percent": cv_ratio * 100.0,
        "runs": run_details,
        "detailed_within_run_cv_ratio": detailed_report["throughput_rps"]["cv_ratio"],
        "detailed_mean_rps": detailed_report["throughput_rps"]["mean"],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    root = args.root.resolve()
    report_path = (args.report or root / "artifacts" / "runs" / "acceptance-report.json").resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    verify_dir = root / "artifacts" / "runs" / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)
    corpus = root / "artifacts" / "corpus"
    exe = root / "build" / "segment_ledger"
    bench = root / "build" / "segment_bench"
    tests = root / "build" / "segment_tests"
    reporter = Reporter()

    if not exe.exists() or not tests.exists():
        print("Missing build outputs. Run scripts/run_acceptance.sh first.", file=sys.stderr)
        return 2

    unit = subprocess.run([str(tests)], cwd=root, text=True, capture_output=True)
    print(unit.stdout.strip())
    if unit.returncode != 0:
        print(unit.stderr, file=sys.stderr)
    reporter.check("all", "C++ unit tests", unit.returncode == 0, unit.stderr[-1000:])

    required_corpus = corpus / "scale_300k" / "manifest_whole.json"
    if not required_corpus.exists():
        run_cli(exe, root, ["gen-corpus", str(corpus), "20261210"])

    # Edge case whole-file and multi-batch cross-disconnect manifests.
    edge_decl = corpus / "edge" / "declaration.json"
    edge_whole_manifest = corpus / "edge" / "manifest_whole.json"
    edge_cross_manifest = corpus / "edge" / "cross_batch" / "manifest.json"
    edge_whole_out = verify_dir / "edge_whole.json"
    edge_cross_out = verify_dir / "edge_cross_manifest.json"
    run_cli(exe, root, ["aggregate", "--declaration", str(edge_decl),
                         "--manifest", str(edge_whole_manifest), "--out", str(edge_whole_out)])
    oracle_edge_whole = oracle_manifest(edge_whole_manifest)
    canonical_edge_whole = compare_result(reporter, "edge-whole", edge_whole_out, oracle_edge_whole)

    run_cli(exe, root, ["aggregate", "--declaration", str(edge_decl),
                         "--manifest", str(edge_cross_manifest), "--out", str(edge_cross_out)])
    oracle_edge_cross = oracle_manifest(edge_cross_manifest)
    canonical_edge_cross = compare_result(reporter, "edge-cross-batches", edge_cross_out, oracle_edge_cross)
    reporter.check("r7", "cross-batch merged result equals whole-file result",
                   canonical_edge_cross == canonical_edge_whole)

    # Stateful high-frequency process calls with persisted canonical state.
    state_path = verify_dir / "edge_state.json"
    if state_path.exists():
        state_path.unlink()
    cross_manifest = load_json(edge_cross_manifest)
    call_summaries = []
    cumulative_records = 0
    for index, batch in enumerate(cross_manifest["batches"]):
        batch_input = (edge_cross_manifest.parent / batch["path"]).resolve()
        batch_out = verify_dir / f"edge_process_{index}.json"
        run_cli(exe, root, [
            "process", "--declaration", str(edge_decl),
            "--batch-id", batch["id"], "--batch-sequence", str(index),
            "--input", str(batch_input), "--state", str(state_path), "--out", str(batch_out),
        ])
        wrapper = load_json(batch_out)
        cumulative_records += batch_input.stat().st_size // WIRE.size
        call_summaries.append({
            "batch_id": wrapper["batch"]["batch_id"],
            "batch_sequence": index,
            "records": wrapper["batch"]["records"],
            "elapsed_ns": wrapper["batch"]["elapsed_ns"],
            "rss_kib_after_batch": wrapper["batch"]["rss_kib"],
            "process_peak_rss_kib": wrapper["process_peak_rss_kib"],
            "cumulative_records": wrapper["ledger"]["totals"]["record_count"],
        })
        reporter.check("r7", f"stateful call {index} exposes current cumulative result",
                       wrapper["ledger"]["totals"]["record_count"] == cumulative_records)
    sealed_out = verify_dir / "edge_sealed.json"
    run_cli(exe, root, ["seal", "--declaration", str(edge_decl),
                       "--state", str(state_path), "--out", str(sealed_out)])
    compare_result(reporter, "edge-sealed-state", sealed_out, oracle_edge_cross, requirement="r7")
    call_latencies = [item["elapsed_ns"] for item in call_summaries]
    edge_call_summary = {
        "schema": "segmentledger-edge-call-summary/v1",
        "batch_count": len(call_summaries),
        "latency_ns": {"mean": statistics.mean(call_latencies),
                       "p95": percentile_nearest_rank([float(x) for x in call_latencies], 0.95),
                       "max": max(call_latencies)},
        "calls": call_summaries,
    }
    (verify_dir / "edge_call_summary.json").write_text(
        json.dumps(edge_call_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Main scale correctness and batch-level continuous summary.
    scale4k_manifest = corpus / "scale_4k" / "manifest_whole.json"
    scale4k_out = verify_dir / "scale_4k.json"
    scale4k_summary = verify_dir / "scale_4k_summary.json"
    run_cli(exe, root, ["aggregate", "--declaration", str(corpus / "scale_4k" / "declaration.json"),
                         "--manifest", str(scale4k_manifest), "--out", str(scale4k_out),
                         "--summary-out", str(scale4k_summary)])
    compare_result(reporter, "scale-4k", scale4k_out, oracle_manifest(scale4k_manifest))

    scale300_manifest = corpus / "scale_300k" / "manifest_whole.json"
    scale300_out = verify_dir / "scale_300k_whole.json"
    scale300_summary = verify_dir / "scale_300k_whole_summary.json"
    run_cli(exe, root, ["aggregate", "--declaration", str(corpus / "scale_300k" / "declaration.json"),
                         "--manifest", str(scale300_manifest), "--out", str(scale300_out),
                         "--summary-out", str(scale300_summary)])
    oracle_300_whole = oracle_manifest(scale300_manifest)
    canonical_300_whole = compare_result(reporter, "scale-300k-whole", scale300_out, oracle_300_whole)

    continuous_manifest = corpus / "scale_300k" / "manifest_continuous.json"
    continuous_out = verify_dir / "scale_300k_continuous.json"
    batch_jsonl = verify_dir / "scale_300k_batches.jsonl"
    continuous_summary = verify_dir / "scale_300k_continuous_summary.json"
    run_cli(exe, root, ["aggregate", "--declaration", str(corpus / "scale_300k" / "declaration.json"),
                         "--manifest", str(continuous_manifest), "--out", str(continuous_out),
                         "--batch-summary", str(batch_jsonl), "--summary-out", str(continuous_summary)])
    oracle_300_continuous = oracle_manifest(continuous_manifest)
    canonical_300_continuous = compare_result(reporter, "scale-300k-continuous", continuous_out,
                                              oracle_300_continuous)
    reporter.check("r2/r7", "continuous 1200-batch merge equals one whole aggregation",
                   canonical_300_continuous == canonical_300_whole)
    batch_lines = batch_jsonl.read_text(encoding="utf-8").splitlines()
    summary = load_json(continuous_summary)
    reporter.check("r8", "batch summary has exactly one row per batch",
                   len(batch_lines) == 1200 and summary["batch_count"] == 1200,
                   f"jsonl={len(batch_lines)} summary={summary['batch_count']}")
    reporter.check("r8", "batch rows contain bounded batch-level fields",
                   all({"batch_id", "records", "elapsed_ns", "rss_kib"} <= set(json.loads(line))
                       for line in batch_lines))

    # Cut positions x declaration order matrix on the same 30,720 records.
    determinism = corpus / "determinism_30k"
    declarations = [
        determinism / "declaration.json",
        determinism / "declarations" / "declaration_reversed.json",
        determinism / "declarations" / "declaration_shuffled.json",
        determinism / "declarations" / "declaration_code_asc.json",
    ]
    cuts = ["equal_1024", "fine_256", "irregular", "special_boundary"]
    baseline_canonical = None
    matrix_count = 0
    for cut in cuts:
        manifest = determinism / "cuts" / cut / "manifest.json"
        for declaration in declarations:
            matrix_count += 1
            output = verify_dir / f"det_{cut}_{declaration.stem}.json"
            run_cli(exe, root, ["aggregate", "--declaration", str(declaration),
                                 "--manifest", str(manifest), "--out", str(output)])
            oracle = oracle_manifest(manifest, declaration)
            canonical = compare_result(reporter, f"det-{cut}-{declaration.stem}", output, oracle,
                                       requirement="r5")
            if baseline_canonical is None:
                baseline_canonical = canonical
            reporter.check("r5", f"deterministic semantic equality {cut}/{declaration.stem}",
                           canonical == baseline_canonical)
    reporter.check("r5", "cut/declaration matrix executed", matrix_count == 16, f"matrix={matrix_count}")

    same_output_a = verify_dir / "det_repeat_a.json"
    same_output_b = verify_dir / "det_repeat_b.json"
    repeat_manifest = determinism / "cuts" / "equal_1024" / "manifest.json"
    repeat_decl = determinism / "declaration.json"
    for output in (same_output_a, same_output_b):
        run_cli(exe, root, ["aggregate", "--declaration", str(repeat_decl),
                             "--manifest", str(repeat_manifest), "--out", str(output)])
    reporter.check("r5", "same configuration repeated output is byte-identical",
                   same_output_a.read_bytes() == same_output_b.read_bytes())

    # Diagnostic discrepancy list with code, direction, value and byte location.
    correct_edge = load_json(edge_whole_out)
    fault_candidate = {
        "schema": "fault-candidate/v1",
        "segments": [segment for segment in correct_edge["segments"] if segment["code"] != 9003],
    }
    for segment in fault_candidate["segments"]:
        if segment["code"] == 9004:
            segment["total_milli"] = str(int(segment["total_milli"]) + 234)
    fault_candidate_path = verify_dir / "fault_candidate.json"
    fault_diffs_path = verify_dir / "fault_diffs.json"
    fault_candidate_path.write_text(json.dumps(fault_candidate, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    reconcile = run_cli(exe, root, [
        "reconcile", "--declaration", str(edge_decl),
        "--manifest", str(edge_whole_manifest), "--candidate", str(fault_candidate_path),
        "--out", str(fault_diffs_path),
    ], expected_rc=3)
    fault_report = load_json(fault_diffs_path)
    diffs_by_code = {item["segment_code"]: item for item in fault_report["differences"]}
    reporter.check("r6", "fault reconcile reports two mismatches",
                   fault_report["overall_match"] is False and fault_report["difference_count"] == 2,
                   json.dumps(fault_report, ensure_ascii=False))
    cross_diff = diffs_by_code.get(9004)
    solo_diff = diffs_by_code.get(9003)
    reporter.check("r6", "cross-segment difference direction and value",
                   cross_diff is not None
                   and cross_diff["direction"] == "candidate_over_expected"
                   and cross_diff["difference_milli"] == "234"
                   and cross_diff["difference_value"] == "0.234",
                   json.dumps(cross_diff, ensure_ascii=False) if cross_diff else "missing")
    reporter.check("r6", "missing solo segment difference",
                   solo_diff is not None and solo_diff["direction"] == "missing_candidate_segment"
                   and solo_diff["expected_count"] == 1 and solo_diff["difference_milli"] == "-500",
                   json.dumps(solo_diff, ensure_ascii=False) if solo_diff else "missing")
    trace_ok = True
    trace_details = []
    for diff in fault_report["differences"]:
        location = diff.get("location")
        if not location:
            trace_ok = False
            continue
        record_bytes = Path(location["path"]).read_bytes()[location["byte_offset"]:
                                                                 location["byte_offset"] + WIRE.size]
        _magic, _ply, _ch, _step, _load, code, _reserved = WIRE.unpack(record_bytes)
        ok = code == diff["segment_code"] and location["record_index"] == location["byte_offset"] // WIRE.size
        trace_ok &= ok
        trace_details.append({"code": code, "expected_code": diff["segment_code"], "ok": ok})
    reporter.check("r6", "every diff location reads back the matching original record",
                   trace_ok, json.dumps(trace_details, ensure_ascii=False))
    clean_diffs = verify_dir / "clean_diffs.json"
    run_cli(exe, root, [
        "reconcile", "--declaration", str(edge_decl),
        "--manifest", str(edge_whole_manifest), "--candidate", str(edge_whole_out),
        "--out", str(clean_diffs),
    ], expected_rc=0)
    reporter.check("r6", "correct result reconciles with zero differences",
                   load_json(clean_diffs)["difference_count"] == 0)

    # Formal throughput/tail-latency and memory gates on the same corpora.
    performance = measure_subprocess_gate(root, corpus, verify_dir)
    (verify_dir / "performance-gate.json").write_text(
        json.dumps(performance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    ratios = performance["ratios"]
    reporter.check("r3", "large/small throughput ratio >= 15",
                   ratios["throughput_large_over_small"] >= 15.0,
                   f"ratio={ratios['throughput_large_over_small']:.3f}")
    reporter.check("r3", "large/small p95 call latency ratio <= 5",
                   ratios["p95_large_over_small"] <= 5.0,
                   f"ratio={ratios['p95_large_over_small']:.3f} "
                   f"small_p95={performance['stats']['scale_4k']['p95_ms']:.3f}ms "
                   f"large_p95={performance['stats']['scale_300k']['p95_ms']:.3f}ms")
    reporter.check("r3", "large/small max call latency ratio <= 5",
                   ratios["max_large_over_small"] <= 5.0,
                   f"ratio={ratios['max_large_over_small']:.3f}")

    memory_4k = load_json(scale4k_summary)
    memory_300 = load_json(scale300_summary)
    rss_4k_kib = int(memory_4k["process_peak_rss_kib"])
    rss_300_kib = int(memory_300["process_peak_rss_kib"])
    rss_300_mib = rss_300_kib / 1024.0
    rss_growth = rss_300_kib / max(1, rss_4k_kib)
    reporter.check("r4", "300k process peak RSS <= 96 MiB", rss_300_mib <= 96.0,
                   f"rss={rss_300_mib:.2f} MiB")
    reporter.check("r4", "RSS growth from 4k to 300k <= 4x", rss_growth <= 4.0,
                   f"small={rss_4k_kib}KiB large={rss_300_kib}KiB growth={rss_growth:.3f}x")

    repeat_metrics = measure_repeat_throughput(root, bench, scale300_manifest, verify_dir)
    cv_ratio = float(repeat_metrics["cv_ratio"])
    reporter.check("r5", "repeated throughput CV <= 10%", cv_ratio <= 0.10,
                   f"cv={cv_ratio * 100:.2f}%")

    report = {
        "tool": "segmentledger_acceptance",
        "seed": 20261210,
        "overall_pass": reporter.passed,
        "check_count": len(reporter.checks),
        "failed_count": sum(1 for item in reporter.checks if not item["pass"]),
        "performance_gate": performance,
        "memory": {
            "scale_4k_peak_rss_kib": rss_4k_kib,
            "scale_300k_peak_rss_kib": rss_300_kib,
            "scale_300k_peak_rss_mib": rss_300_mib,
            "growth_ratio": rss_growth,
        },
        "throughput_repeat": {"cv_ratio": cv_ratio,
                              "cv_percent": repeat_metrics["cv_percent"],
                              "mean_rps": repeat_metrics["run_mean_rps"],
                              "run_count": repeat_metrics["run_count"]},
        "checks": reporter.checks,
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    summary_path = report_path.parent / "summary.txt"
    summary_lines = [
        "SegmentLedger acceptance summary",
        f"overall_pass={reporter.passed}",
        f"checks={len(reporter.checks)} passed={sum(1 for c in reporter.checks if c['pass'])} "
        f"failed={report['failed_count']}",
        f"performance_pin_cpu={performance.get('cpu_affinity_pinned')}",
        f"throughput_ratio_large_over_small={ratios['throughput_large_over_small']:.3f} "
        "(limit >= 15)",
        f"p95_latency_ratio_large_over_small={ratios['p95_large_over_small']:.3f} (limit <= 5)",
        f"max_latency_ratio_large_over_small={ratios['max_large_over_small']:.3f} (limit <= 5)",
        f"memory_300k_peak_rss_mib={rss_300_mib:.2f} (limit <= 96)",
        f"memory_growth_4k_to_300k={rss_growth:.3f}x (limit <= 4)",
        f"repeat_throughput_cv_percent={cv_ratio * 100:.2f} (limit <= 10)",
        f"report={report_path}",
    ]
    summary_path.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    print(f"\nAcceptance report: {report_path}")
    print(f"Summary: {summary_path}")
    print(f"Checks: {len(reporter.checks)} passed={sum(1 for c in reporter.checks if c['pass'])} "
          f"failed={report['failed_count']}")
    print(f"Performance ratios: throughput={ratios['throughput_large_over_small']:.2f}x "
          f"p95={ratios['p95_large_over_small']:.2f}x max={ratios['max_large_over_small']:.2f}x")
    print(f"Memory: large={rss_300_mib:.2f} MiB growth={rss_growth:.2f}x; "
          f"throughput CV={cv_ratio * 100:.2f}%")
    print("ACCEPTANCE", "PASS" if reporter.passed else "FAIL")
    return 0 if reporter.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
