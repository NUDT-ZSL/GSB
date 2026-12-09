#!/usr/bin/env python3
"""快速契约测试：构建内核 -> 生成小批次 -> 三方比对 -> 确定性/台账限额/分片合并。

仅依赖 Python 标准库；直接 `python3 tests/test_contract.py` 运行，失败退出码非 0。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
sys.path.insert(0, TOOLS)

import gen_corpus as gen_mod  # noqa: E402
import validate as validate_mod  # noqa: E402

BINARY = os.path.join(ROOT, "build", "glacier")
FAILURES: list[str] = []
CHECKS = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    print(f"[{'PASS' if condition else 'FAIL'}] {name} {detail}")
    if not condition:
        FAILURES.append(f"{name}: {detail}")


def run_binary(args: list[str]) -> dict:
    completed = subprocess.run([BINARY] + args, capture_output=True, text=True, timeout=300)
    if completed.returncode != 0:
        raise AssertionError(f"glacier {' '.join(args)} failed: {completed.stderr}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def ensure_binary() -> None:
    if os.path.exists(BINARY) and os.access(BINARY, os.X_OK):
        version = subprocess.run([BINARY, "version"], capture_output=True, text=True)
        if version.returncode != 0:
            raise SystemExit(f"binary version check failed: {version.stderr}")
        return
    print("[contract] building kernel ...")
    completed = subprocess.run(["bash", os.path.join(ROOT, "build.sh")], cwd=ROOT)
    if completed.returncode != 0:
        raise SystemExit("build failed")


def test_package(root: str, profile: str, kernels: tuple[str, ...]) -> dict:
    report = validate_mod.validate_package(
        root, BINARY, kernels=kernels, out_dir=os.path.join(root, "validation"))
    fast = report["kernels"]["fast"]
    comp = fast["result_comparison"]
    assign = fast["assignment_comparison"]
    edge = fast["edge_expectations"]
    check(f"{profile}: all kernels match reference", report["passed"],
          f"maxrel={comp['max_rate_rel_err']:.3e} diff={comp['diff_section_count']} "
          f"attrerr={assign['attribution_error_count']}")
    check(f"{profile}: rate tolerance 1e-9", comp["max_rate_rel_err"] <= 1e-9,
          f"max_rel_err={comp['max_rate_rel_err']:.3e}")
    check(f"{profile}: zero section differences", comp["diff_section_count"] == 0)
    check(f"{profile}: per-record attribution exact",
          assign["attribution_error_count"] == 0 and assign["passed"],
          f"checked={assign['records_checked']}")
    if edge.get("applicable"):
        check(f"{profile}: curated boundary/extreme expectations", edge["passed"],
              f"records={edge['curated_records']} errors={edge['errors'][:2]}")
    for kernel in kernels:
        kr = report["kernels"][kernel]
        check(f"{profile}: {kernel} result+assignment+edge", kr["passed"])
    return report


def test_determinism(root: str) -> None:
    result_a = os.path.join(root, "det-a.json")
    result_b = os.path.join(root, "det-b.json")
    run_binary(["process", "--records", os.path.join(root, "records.jsonl"),
                "--windows", os.path.join(root, "windows.json"),
                "--rules", os.path.join(root, "weight_rules.json"),
                "--result", result_a, "--kernel", "fast", "--batch-id", "det"])
    run_binary(["process", "--records", os.path.join(root, "records.jsonl"),
                "--windows", os.path.join(root, "windows.json"),
                "--rules", os.path.join(root, "weight_rules.json"),
                "--result", result_b, "--kernel", "fast", "--batch-id", "det"])
    same = open(result_a, "rb").read() == open(result_b, "rb").read()
    check("repeated calls produce byte-identical result", same)


def test_ledger_cap(root: str, work: str) -> None:
    ledger = os.path.join(work, "cap-ledger.jsonl")
    for seq in range(6):
        run_binary(["process", "--records", os.path.join(root, "records.jsonl"),
                    "--windows", os.path.join(root, "windows.json"),
                    "--rules", os.path.join(root, "weight_rules.json"),
                    "--result", os.path.join(work, f"cap-{seq}.json"),
                    "--ledger", ledger, "--ledger-max-entries", "3", "--audit-seq", str(seq)])
    rows = []
    with open(ledger, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    seqs = [row["seq"] for row in rows]
    check("ledger retention keeps newest cap rows", len(rows) == 3 and seqs == [3, 4, 5],
          f"rows={len(rows)} seqs={seqs}")
    first_fields = {key: rows[0].get(key) for key in
                    ("record_count", "assigned_counts", "effective_counts", "result_sha256")}
    consistent = all(all(row.get(key) == value for row in rows)
                     for key, value in first_fields.items())
    check("ledger deterministic fields comparable across calls", consistent)


def test_chunk_merge(root: str, reference_path: str, work: str) -> None:
    chunk_dir = os.path.join(work, "chunks")
    os.makedirs(chunk_dir, exist_ok=True)
    with open(os.path.join(root, "records.jsonl"), encoding="utf-8") as handle:
        lines = handle.readlines()
    chunk_count = 4
    size = (len(lines) + chunk_count - 1) // chunk_count
    chunk_results = []
    for index in range(chunk_count):
        chunk_path = os.path.join(chunk_dir, f"chunk-{index}.jsonl")
        with open(chunk_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.writelines(lines[index * size:(index + 1) * size])
        result_path = os.path.join(chunk_dir, f"result-{index}.json")
        run_binary(["process", "--records", chunk_path,
                    "--windows", os.path.join(root, "windows.json"),
                    "--rules", os.path.join(root, "weight_rules.json"),
                    "--result", result_path, "--batch-id", f"chunk-{index}"])
        chunk_results.append(result_path)
    merged_path = os.path.join(chunk_dir, "merged.json")
    run_binary(["merge", "--inputs", ",".join(chunk_results),
                "--rules", os.path.join(root, "weight_rules.json"),
                "--result", merged_path, "--batch-id", "merged"])
    reference = validate_mod.load_json(reference_path)
    merged = validate_mod.load_json(merged_path)
    comparison = validate_mod.compare_results(reference, merged, tol=1e-9)
    check("chunk-split merge matches whole-batch reference", comparison["passed"],
          f"maxrel={comparison['max_rate_rel_err']:.3e} diff={comparison['diff_section_count']}")


def main() -> int:
    ensure_binary()
    work = tempfile.mkdtemp(prefix="glacier-contract-", dir=os.path.join(ROOT, "build")
                            if os.path.isdir(os.path.join(ROOT, "build")) else None)
    try:
        quick_root = os.path.join(work, "quick")
        edge_root = os.path.join(work, "edge")
        gen_mod.generate_package(quick_root, "quick")
        gen_mod.generate_package(edge_root, "edge", records=6000)

        quick_report = test_package(quick_root, "quick", ("fast", "naive"))
        test_package(edge_root, "edge", ("fast", "naive"))
        test_determinism(quick_root)
        test_ledger_cap(quick_root, work)
        reference_path = os.path.join(quick_root, "validation", "reference-result.json")
        test_chunk_merge(quick_root, reference_path, work)

        # 性能冒烟：core 基准快内核应明显快于朴素归约（小剖面只验证可运行与数量级）。
        fast_bench = run_binary(["bench", "--core", "--records",
                                 os.path.join(quick_root, "records.jsonl"),
                                 "--windows", os.path.join(quick_root, "windows.json"),
                                 "--rules", os.path.join(quick_root, "weight_rules.json"),
                                 "--mode", "fast", "--warmup", "5", "--count", "50"])
        naive_bench = run_binary(["bench", "--core", "--records",
                                  os.path.join(quick_root, "records.jsonl"),
                                  "--windows", os.path.join(quick_root, "windows.json"),
                                  "--rules", os.path.join(quick_root, "weight_rules.json"),
                                  "--mode", "naive", "--warmup", "5", "--count", "50"])
        ratio = naive_bench["median_ns"] / max(fast_bench["median_ns"], 1)
        check("core bench runs both modes and reports throughput",
              fast_bench.get("throughput_rec_s_median", 0) > 0 and
              naive_bench.get("throughput_rec_s_median", 0) > 0 and ratio >= 0.5,
              f"naive/fast median ratio={ratio:.2f} (tiny quick profile; "
              "formal 2.5x gate is measured by tools/acceptance.py on base)")

    finally:
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n[contract] {CHECKS} checks, {len(FAILURES)} failures")
    if FAILURES:
        for failure in FAILURES:
            print("  -", failure)
        return 1
    print("[contract] ALL CONTRACT CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
