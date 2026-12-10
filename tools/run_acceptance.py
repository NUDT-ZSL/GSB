#!/usr/bin/env python3
"""Reproducible DFK acceptance orchestrator and record generator."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from dfk_common import read_full_output, read_mask, read_reference, tie_cells  # noqa: E402

RECORDS = ROOT / "artifacts" / "records"
LOGS = RECORDS / "logs"
GEN = ROOT / "workloads" / "generated"
DFK = ROOT / "build" / "dfkctl"

VERIFY_SUITES = [
    ("correctness", "correctness.json"),
    ("sparse_512", "sparse_512.json"),
    ("dense_512", "dense_512.json"),
    ("extreme_512", "extreme_512.json"),
]

PERF_SPECS = [
    {"key": "main_512", "manifest": "perf_mixed_512.json", "rounds": 2, "threads": 12},
    {"key": "sparse_512", "manifest": "sparse_512.json", "rounds": 4, "threads": 8},
    {"key": "dense_512", "manifest": "dense_512.json", "rounds": 4, "threads": 8},
    {"key": "extreme_512", "manifest": "extreme_512.json", "rounds": 2, "threads": 8},
    {"key": "repeat_run_1", "manifest": "repeat_512.json", "rounds": 8, "threads": 8},
    {"key": "repeat_run_2", "manifest": "repeat_512.json", "rounds": 8, "threads": 8},
    {"key": "memory_full_256", "manifest": "mem_256.json", "rounds": 1, "threads": 1},
    {"key": "memory_full_2048", "manifest": "mem_2048.json", "rounds": 1, "threads": 1},
]

TIE_IDS = {
    "tie_two_row_128",
    "tie_four_corners_121",
    "tie_eight_circle_96",
    "tie_diagonal_corners_100",
}


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_command(cmd: list[str], log_name: str | None = None, check: bool = True):
    LOGS.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / log_name if log_name else None
    if log_path is not None:
        with log_path.open("wb") as log_handle:
            result = subprocess.run(
                [str(part) for part in cmd],
                cwd=ROOT,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
    else:
        result = subprocess.run(
            [str(part) for part in cmd],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    if check and result.returncode != 0:
        tail = ""
        if log_path is not None and log_path.exists():
            tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-30:])
        raise RuntimeError(f"command failed rc={result.returncode}: {cmd}\n{tail}")
    return result


def resolve_output_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def run_verification() -> tuple[dict, dict]:
    summaries = {}
    total = {
        "masks": 0,
        "cells": 0,
        "distance_mismatches": 0,
        "owner_mismatches": 0,
        "mismatch_cells": 0,
        "missing_references": 0,
    }
    for key, manifest in VERIFY_SUITES:
        report_path = RECORDS / f"verification_{key}.json"
        run_command(
            [DFK, "verify", "--manifest", GEN / manifest, "--report", report_path],
            log_name=f"verify_{key}.log",
        )
        data = load_json(report_path)
        if not data.get("ok") or data["mismatch_cells"] != 0 or data["missing_references"] != 0:
            raise RuntimeError(f"verification failed for {key}: {report_path}")
        summaries[key] = data
        for field in total:
            if field == "masks":
                total[field] += data["mask_count"]
            else:
                total[field] += data[field]
    return summaries, total


def check_order_invariance() -> dict:
    order_index = load_json(GEN / "order_index.json")
    run_names = order_index["manifests"]
    selected_ids = order_index["selected_ids"]
    order_dir = RECORDS / "order-runs"
    shutil.rmtree(order_dir, ignore_errors=True)

    run_maps: dict[str, dict[str, dict]] = {}
    for name in run_names:
        stem = Path(name).stem
        output_dir = order_dir / stem
        run_command(
            [DFK, "batch", "--manifest", GEN / name, "--output-dir", output_dir, "--full"],
            log_name=f"batch_order_{stem}.log",
        )
        index = load_json(output_dir / "batch_index.json")
        run_maps[stem] = {item["id"]: item for item in index["entries"]}

    result = {
        "manifests": run_names,
        "mask_count": len(selected_ids),
        "reference_distance_mismatches": 0,
        "reference_owner_mismatches": 0,
        "cross_run_distance_diffs": 0,
        "cross_run_owner_flips": 0,
        "summary_field_differences": 0,
        "json_list_count_errors": 0,
        "json_entry_field_errors": 0,
        "tie_cells": 0,
        "tie_cell_flips": 0,
        "per_mask": {},
        "ok": False,
    }
    mask_cache: dict[str, tuple] = {}
    baseline_run = "order_forward"

    for mask_id in selected_ids:
        baseline_item = run_maps[baseline_run][mask_id]
        baseline_full = resolve_output_path(baseline_item["full_path"])
        width, height, baseline_dist, baseline_owner = read_full_output(baseline_full)

        _ref_id, ref_w, ref_h, ref_dist, ref_owner_y, ref_owner_x = read_reference(
            GEN / "correctness" / "refs" / f"{mask_id}.ref"
        )
        expected_owner_index = np.where(ref_dist >= 0, ref_owner_y * ref_w + ref_owner_x, -1)
        ref_distance_bad = int(np.count_nonzero(baseline_dist != ref_dist))
        ref_owner_bad = int(np.count_nonzero(baseline_owner != expected_owner_index))
        result["reference_distance_mismatches"] += ref_distance_bad
        result["reference_owner_mismatches"] += ref_owner_bad

        if mask_id not in mask_cache:
            mask_cache[mask_id] = read_mask(
                GEN / "correctness" / "masks" / f"{mask_id}.mask"
            )
        _mid, mask_w, mask_h, categories, obstacle = mask_cache[mask_id]
        result_json = load_json(resolve_output_path(baseline_item["json_path"]))
        if result_json["insufficient_count"] != len(result_json["insufficient_cells"]):
            result["json_list_count_errors"] += 1
        if set(result_json["category_codes"]) != {int(code) for code in np.unique(categories)}:
            result["json_entry_field_errors"] += 1

        entry_errors = 0
        for entry in result_json["insufficient_cells"]:
            row = int(entry["row"])
            col = int(entry["col"])
            index = row * mask_w + col
            owner_index = int(baseline_owner[row, col])
            owner_row = -1 if owner_index < 0 else owner_index // mask_w
            owner_col = -1 if owner_index < 0 else owner_index % mask_w
            if (
                int(entry["distance_squared"]) != int(baseline_dist[row, col])
                or int(entry["owner"]["row"]) != owner_row
                or int(entry["owner"]["col"]) != owner_col
                or int(entry["category"]) != int(categories[row, col])
                or int(entry["category"]) not in result_json["category_codes"]
            ):
                entry_errors += 1
        result["json_entry_field_errors"] += entry_errors

        tie_mask = None
        tie_count = 0
        if mask_id in TIE_IDS:
            tie_mask = tie_cells(obstacle)
            tie_count = int(tie_mask.sum())
            result["tie_cells"] += tie_count

        mask_cross_distance = 0
        mask_cross_owner = 0
        mask_tie_flips = 0
        mask_summary_diff = 0
        for run_name, run_map in run_maps.items():
            if mask_id not in run_map:
                continue
            item = run_map[mask_id]
            _w, _h, distance, owner = read_full_output(resolve_output_path(item["full_path"]))
            mask_cross_distance += int(np.count_nonzero(distance != baseline_dist))
            mask_cross_owner += int(np.count_nonzero(owner != baseline_owner))
            if tie_mask is not None:
                mask_tie_flips += int(np.count_nonzero(owner[tie_mask] != baseline_owner[tie_mask]))
            if (
                item["max_distance_squared"] != baseline_item["max_distance_squared"]
                or item["insufficient_count"] != baseline_item["insufficient_count"]
                or item["unreachable_cells"] != baseline_item["unreachable_cells"]
                or item["field_checksum"] != baseline_item["field_checksum"]
            ):
                mask_summary_diff += 1

        result["cross_run_distance_diffs"] += mask_cross_distance
        result["cross_run_owner_flips"] += mask_cross_owner
        result["tie_cell_flips"] += mask_tie_flips
        result["summary_field_differences"] += mask_summary_diff
        result["per_mask"][mask_id] = {
            "reference_distance_mismatches": ref_distance_bad,
            "reference_owner_mismatches": ref_owner_bad,
            "cross_run_distance_diffs": mask_cross_distance,
            "cross_run_owner_flips": mask_cross_owner,
            "tie_cells": tie_count,
            "tie_cell_flips": mask_tie_flips,
            "summary_field_differences": mask_summary_diff,
            "json_entry_errors": entry_errors,
        }

    result["ok"] = (
        result["reference_distance_mismatches"] == 0
        and result["reference_owner_mismatches"] == 0
        and result["cross_run_distance_diffs"] == 0
        and result["cross_run_owner_flips"] == 0
        and result["tie_cell_flips"] == 0
        and result["summary_field_differences"] == 0
        and result["json_list_count_errors"] == 0
        and result["json_entry_field_errors"] == 0
    )
    (RECORDS / "order_invariance.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if not result["ok"]:
        raise RuntimeError("order invariance check failed")
    return result


def check_repeat_batch() -> dict:
    directories = [RECORDS / "repeat-run-1", RECORDS / "repeat-run-2"]
    maps = []
    for index, directory in enumerate(directories, start=1):
        shutil.rmtree(directory, ignore_errors=True)
        run_command(
            [DFK, "batch", "--manifest", GEN / "repeat_512.json",
             "--output-dir", directory, "--full"],
            log_name=f"batch_repeat_{index}.log",
        )
        maps.append({item["id"]: item for item in load_json(directory / "batch_index.json")["entries"]})

    mismatches = []
    compared_files = 0
    for mask_id, first in maps[0].items():
        second = maps[1][mask_id]
        for key in ("json_path", "full_path"):
            first_path = resolve_output_path(first[key])
            second_path = resolve_output_path(second[key])
            compared_files += 1
            if sha256_file(first_path) != sha256_file(second_path):
                mismatches.append({"id": mask_id, "file": key})
    result = {
        "batches": 2,
        "masks": len(maps[0]),
        "compared_files": compared_files,
        "hash_mismatches": mismatches,
        "match": not mismatches,
    }
    (RECORDS / "repeat_batch_check.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if not result["match"]:
        raise RuntimeError("repeat batch output hash mismatch")
    return result


def run_performance() -> tuple[list[dict], dict]:
    table = []
    for spec in PERF_SPECS:
        report_path = RECORDS / f"performance_{spec['key']}.json"
        command = [
            DFK, "bench",
            "--manifest", GEN / spec["manifest"],
            "--rounds", str(spec["rounds"]),
            "--threads", str(spec["threads"]),
            "--label", spec["key"],
            "--report", report_path,
        ]
        process = run_command(command, log_name=f"bench_{spec['key']}.log", check=False)
        data = load_json(report_path)
        row = {
            "key": spec["key"],
            "manifest": spec["manifest"],
            "rounds": spec["rounds"],
            "threads": spec["threads"],
            "returncode": process.returncode,
            "calls": data["workload"]["calls"],
            "throughput_masks_per_s": data["timing"]["throughput_masks_per_s"],
            "cell_throughput_mcells_per_s": data["timing"]["cell_throughput_mcells_per_s"],
            "p50_ms": data["latency_ms"]["p50_nearest_rank"],
            "p95_ms": data["latency_ms"]["p95_nearest_rank"],
            "p99_ms": data["latency_ms"]["p99_nearest_rank"],
            "max_ms": data["latency_ms"]["max"],
            "peak_rss_kb": data["memory_kb"]["peak_used"],
            "task_errors": data["workload"].get("task_errors", 0),
            "strict_pass": data["criteria"]["strict_400_mps_p95_25ms"],
            "relaxed_pass": data["criteria"]["relaxed_260_mps_p95_40ms"],
            "memory_pass": data["criteria"]["memory_peak_le_512mib"],
            "accepted_profile": data["criteria"]["accepted_profile"],
        }
        table.append(row)
    (RECORDS / "performance_table.json").write_text(
        json.dumps({"runs": table}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return table, {row["key"]: row for row in table}


def run_memory_scaling(verification_summaries: dict) -> dict:
    stream_correctness_report = RECORDS / "stream_crosscheck_correctness.json"
    run_command(
        [DFK, "memory-probe", "--manifest", GEN / "correctness.json",
         "--report", stream_correctness_report],
        log_name="stream_crosscheck_correctness.log",
    )
    stream_correctness = load_json(stream_correctness_report)
    stream_by_id = {item["id"]: item for item in stream_correctness["entries"]}
    verification_by_id = {
        item["id"]: item for item in verification_summaries["correctness_512" if False else "correctness"]["masks"]
    }
    crosscheck_errors = []
    for mask_id, expected in verification_by_id.items():
        actual = stream_by_id[mask_id]
        if (
            actual["max_distance_squared"] != expected["actual_max_distance_squared"]
            or actual["insufficient_count"] != expected["actual_insufficient_count"]
        ):
            crosscheck_errors.append(mask_id)

    size_reports = {}
    for size in (256, 2048):
        report_path = RECORDS / f"performance_memory_stream_{size}.json"
        run_command(
            [DFK, "memory-probe", "--manifest", GEN / f"mem_{size}.json",
             "--report", report_path],
            log_name=f"memory_probe_{size}.log",
        )
        size_reports[size] = load_json(report_path)
        solve_process = run_command(
            [DFK, "solve", "--mask", GEN / "memory" / "masks" / f"mem_scale_{size}.mask",
             "--clearance-cells", "2"],
            log_name=f"solve_memory_{size}.log",
            check=False,
        )
        output = (LOGS / f"solve_memory_{size}.log").read_text(errors="replace")
        max_match = f"max_sq={size == 256 and 4 or 8}" in output
        if not max_match or solve_process.returncode != 0:
            crosscheck_errors.append(f"solve_{size}")

    peak_256 = size_reports[256]["memory_kb"]["peak_used"]
    peak_2048 = size_reports[2048]["memory_kb"]["peak_used"]
    ratio = peak_2048 / peak_256
    result = {
        "mode": "streaming-column-envelope",
        "peak_rss_kb_256": peak_256,
        "peak_rss_kb_2048": peak_2048,
        "growth_ratio_2048_over_256": ratio,
        "ratio_limit": 3.0,
        "absolute_limit_kib": 524288,
        "absolute_pass": peak_2048 <= 524288 and peak_256 <= 524288,
        "ratio_pass": ratio <= 3.0,
        "stream_vs_full_summary_errors": crosscheck_errors,
        "stream_correctness_masks": len(stream_by_id),
        "ok": ratio <= 3.0 and peak_2048 <= 524288 and not crosscheck_errors,
    }
    (RECORDS / "memory_scaling.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if not result["ok"]:
        raise RuntimeError(f"memory scaling check failed: {result}")
    return result


def write_markdown(summary: dict, table: list[dict], order: dict, repeat_batch: dict,
                   verification_total: dict, memory: dict) -> None:
    lines = [
        "# DFK 距离场内核对账验收记录",
        "",
        f"生成时间（UTC）：{summary['generated_utc']}",
        f"机器：{summary['machine']['cpu_model']}；逻辑 CPU {summary['machine']['cpu_count']}；内存 {summary['machine']['mem_total_kb']} KiB",
        "",
        "## 总体结论",
        "",
        f"- 总判定：**{'PASS' if summary['all_checks_pass'] else 'FAIL'}**",
        f"- 逐格对账：{verification_total['masks']} 份掩膜、{verification_total['cells']} 格；距离差异 {verification_total['distance_mismatches']}，归属差异 {verification_total['owner_mismatches']}",
        f"- 顺序/分批对账：跨提交距离差异 {order['cross_run_distance_diffs']}，等距/归属翻转 {order['cross_run_owner_flips']}，指定等距格翻转 {order['tie_cell_flips']}",
        f"- 重复批次文件哈希：{repeat_batch['compared_files']} 个文件比较，不一致 {len(repeat_batch['hash_mismatches'])}",
        f"- 内存尺寸倍率：256→2048 流式探针峰值 {memory['peak_rss_kb_256']}→{memory['peak_rss_kb_2048']} KiB，比率 {memory['growth_ratio_2048_over_256']:.3f}（限 3.0）",
        "",
        "## 同轮性能与尾耗时",
        "",
        "| 负载 | 调用数 | 线程 | 吞吐(份/s) | P50(ms) | P95(ms) | P99(ms) | 峰值RSS(KiB) | 判定 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in table:
        if row["key"].startswith("memory_full"):
            profile = "informational-memory-probe"
        else:
            profile = row["accepted_profile"] or "FAIL"
        lines.append(
            f"| {row['key']} | {row['calls']} | {row['threads']} | {row['throughput_masks_per_s']:.2f} "
            f"| {row['p50_ms']:.3f} | {row['p95_ms']:.3f} | {row['p99_ms']:.3f} "
            f"| {row['peak_rss_kb']} | {profile} |"
        )
    lines.extend([
        "",
        "严格档要求：≥400 份 512×512/s 且 P95≤25ms；放宽档：≥260 份/s 且 P95≤40ms。每一行的吞吐与 P95 来自同一次 `dfkctl bench` 连续运行报告。",
        "`memory_full_256/2048` 是单份全量字段保守内存/延迟探针，不参与 512 份批次吞吐判据；256→2048 倍率以 `memory_scaling.json` 的流式探针为准。",
        "",
        "## 证据文件",
        "",
        "- `verification_correctness.json`、`verification_sparse_512.json`、`verification_dense_512.json`、`verification_extreme_512.json`",
        "- `order_invariance.json` 与 `order-runs/`（8 种顺序/分批输出及 `batch_index.json`）",
        "- `repeat_batch_check.json`、`repeat-run-1/`、`repeat-run-2/`",
        "- `performance_table.json` 与 `performance_*.json`、`logs/bench_*.log`",
        "- `memory_scaling.json`、`performance_memory_stream_256.json`、`performance_memory_stream_2048.json`",
        "- `logs/cpp_unit_test.log`、`logs/build.log`、`generate.log`（根目录另存同名摘要副本）",
        "- `final_acceptance_console.log`：最终全项 PASS 运行的控制台 JSON",
        "",
    ])
    (RECORDS / "acceptance_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--generate", action="store_true", help="regenerate fixtures before acceptance")
    args = parser.parse_args()
    RECORDS.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)

    if args.generate:
        run_command([sys.executable, str(ROOT / "tools" / "generate_fixtures.py"), "--clean"],
                     log_name="generate.log")
    if not (GEN / "generation_index.json").exists():
        raise RuntimeError("workloads/generated is missing; run tools/generate_fixtures.py or pass --generate")

    build_started = time.time()
    if not args.skip_build:
        run_command(["bash", str(ROOT / "scripts" / "build.sh")], log_name="build.log")
        unit = run_command([str(ROOT / "build" / "test_kernel")], log_name="cpp_unit_test.log")
        if unit.returncode != 0:
            raise RuntimeError("C++ unit tests failed")
    build_seconds = time.time() - build_started

    verification_summaries, verification_total = run_verification()
    order_result = check_order_invariance()
    repeat_batch = check_repeat_batch()
    performance_table, perf_by_key = run_performance()
    memory_result = run_memory_scaling(verification_summaries)

    main_row = perf_by_key["main_512"]
    sparse_row = perf_by_key["sparse_512"]
    dense_row = perf_by_key["dense_512"]
    extreme_row = perf_by_key["extreme_512"]
    repeat_1 = perf_by_key["repeat_run_1"]
    repeat_2 = perf_by_key["repeat_run_2"]

    main_profile_pass = bool(main_row["strict_pass"] or main_row["relaxed_pass"])
    sparse_dense_pass = bool(
        (sparse_row["strict_pass"] or sparse_row["relaxed_pass"])
        and (dense_row["strict_pass"] or dense_row["relaxed_pass"])
        and sparse_row["task_errors"] == 0
        and dense_row["task_errors"] == 0
    )
    dense_sparse_ratio = dense_row["throughput_masks_per_s"] / sparse_row["throughput_masks_per_s"]
    extreme_pass = bool(
        extreme_row["throughput_masks_per_s"] >= 220.0
        and extreme_row["p95_ms"] <= 40.0
        and extreme_row["peak_rss_kb"] <= 524288
        and extreme_row["task_errors"] == 0
    )
    repeat_tp_diff = abs(repeat_1["throughput_masks_per_s"] - repeat_2["throughput_masks_per_s"]) / max(
        repeat_1["throughput_masks_per_s"], repeat_2["throughput_masks_per_s"]
    )
    repeat_perf_pass = repeat_tp_diff <= 0.12
    all_performance_memory_pass = all(
        row["peak_rss_kb"] <= 524288 and row["task_errors"] == 0 for row in performance_table
    )

    checks = {
        "zero_cell_mismatches_all_suites": verification_total["mismatch_cells"] == 0,
        "all_morphology_verification_ok": all(v["ok"] for v in verification_summaries.values()),
        "order_and_batch_invariance": order_result["ok"],
        "repeat_batch_fields_hashes": repeat_batch["match"],
        "main_throughput_p95_profile": main_profile_pass,
        "sparse_dense_correct_performance_limits": sparse_dense_pass,
        "dense_throughput_at_least_60pct_sparse": dense_sparse_ratio >= 0.60,
        "extreme_batch_220_mps_p95_40ms": extreme_pass,
        "repeat_throughput_relative_diff_le_12pct": repeat_perf_pass,
        "all_process_peak_rss_le_512mib": all_performance_memory_pass,
        "memory_size_growth_ratio_le_3": memory_result["ratio_pass"],
        "streaming_memory_crosscheck": not memory_result["stream_vs_full_summary_errors"],
    }
    all_pass = all(checks.values())
    summary = {
        "schema": "dfk.acceptance-summary/v1",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "all_checks_pass": all_pass,
        "checks": checks,
        "metrics": {
            "verification_total": verification_total,
            "order": {
                "cross_run_distance_diffs": order_result["cross_run_distance_diffs"],
                "cross_run_owner_flips": order_result["cross_run_owner_flips"],
                "tie_cells": order_result["tie_cells"],
                "tie_cell_flips": order_result["tie_cell_flips"],
            },
            "main_512": {
                "throughput_masks_per_s": main_row["throughput_masks_per_s"],
                "p95_ms": main_row["p95_ms"],
                "peak_rss_kb": main_row["peak_rss_kb"],
                "strict_pass": main_row["strict_pass"],
                "relaxed_pass": main_row["relaxed_pass"],
                "accepted_profile": main_row["accepted_profile"],
            },
            "sparse_512": {
                "throughput_masks_per_s": sparse_row["throughput_masks_per_s"],
                "p95_ms": sparse_row["p95_ms"],
                "peak_rss_kb": sparse_row["peak_rss_kb"],
                "accepted_profile": sparse_row["accepted_profile"],
            },
            "dense_512": {
                "throughput_masks_per_s": dense_row["throughput_masks_per_s"],
                "p95_ms": dense_row["p95_ms"],
                "peak_rss_kb": dense_row["peak_rss_kb"],
                "accepted_profile": dense_row["accepted_profile"],
            },
            "dense_to_sparse_throughput_ratio": dense_sparse_ratio,
            "extreme_512": {
                "throughput_masks_per_s": extreme_row["throughput_masks_per_s"],
                "p95_ms": extreme_row["p95_ms"],
                "peak_rss_kb": extreme_row["peak_rss_kb"],
            },
            "repeat_throughput_relative_diff": repeat_tp_diff,
            "repeat_throughput_runs": [
                repeat_1["throughput_masks_per_s"], repeat_2["throughput_masks_per_s"]
            ],
            "memory_scaling": memory_result,
            "build_seconds": build_seconds,
        },
        "machine": {
            "cpu_count": os_cpu_count(),
            "cpu_model": read_cpu_model(),
            "mem_total_kb": read_mem_total_kb(),
        },
    }
    (RECORDS / "acceptance_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    write_markdown(summary, performance_table, order_result, repeat_batch,
                   verification_total, memory_result)
    print(json.dumps({"all_checks_pass": all_pass, "checks": checks,
                      "acceptance_summary": str(RECORDS / "acceptance_summary.json")},
                     indent=2, ensure_ascii=False))
    return 0 if all_pass else 1


def os_cpu_count() -> int:
    import os
    return os.cpu_count() or 0


def read_cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def read_mem_total_kb() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1])
    except OSError:
        pass
    return -1


if __name__ == "__main__":
    raise SystemExit(main())
