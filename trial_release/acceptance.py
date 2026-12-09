from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch

from .config import (
    ACCEPTANCE_ROOT,
    DATA_ROOT,
    MEMORY_LIMIT_MIB,
    MICROBATCH_GRID,
    PROJECT_ROOT,
    REPORTS_ROOT,
    RUNS_ROOT,
    TIME_RATIO_LIMIT,
    WINDOW_GRID,
    TrainConfig,
    ensure_runtime_dirs,
)
from .corpus import generate_boundary_corpus, generate_profile_corpus
from .diagnose import diagnose_attribution_faults, diagnose_training_faults, build_fault_corpus
from .io_utils import read_json, read_jsonl, sha256_file, write_json
from .parallel import run_parallel_training
from .reference import run_reference_training
from .resources import measure_call, median
from .stream import load_corpus, query_attribution
from .verify import compare_runs


CANONICAL_CONFIG = TrainConfig(microbatch_size=8, window_microbatches=2, worker_count=2)


def _comparison_summary(comparison: dict[str, Any]) -> dict[str, Any]:
    return {
        "passed": comparison["passed"],
        "first_failure": comparison.get("first_failure"),
        "id_order_equal": comparison["identity"]["id_order_equal"],
        "exactly_once_audit_passed": comparison["identity"]["parallel_audit"]["passed"],
        "output_max_logit_abs_diff": comparison["outputs"]["max_prediction_logit_abs_diff"],
        "output_max_position_abs_diff": comparison["outputs"]["max_position_logit_abs_diff"],
        "output_all_finite": comparison["outputs"]["all_outputs_finite"],
        "gradient_max_abs_diff": comparison["gradients"]["max_abs_gradient_diff"],
        "gradient_ledger_records_equal": comparison["gradients"]["ledger_records_equal"],
        "gradient_account_mismatch_count": len(comparison["gradients"]["account_mismatches"]),
        "first_gradient_violation": comparison["gradients"]["first_violation"],
        "commit_count_ref": comparison["optimizer"]["reference_commit_count"],
        "commit_count_par": comparison["optimizer"]["parallel_commit_count"],
        "duplicate_windows": comparison["optimizer"]["duplicate_windows"],
        "missing_windows": comparison["optimizer"]["missing_windows"],
        "version_sequence_equal": comparison["optimizer"]["version_sequence_equal"],
        "first_commit_drift": comparison["optimizer"]["first_drift"],
        "weighted_max_relative_error": comparison["weighted_stats"]["max_relative_error"],
        "weighted_field_error_count": len(comparison["weighted_stats"]["field_errors"]),
    }


def compare_repeat_directories(a: str | Path, b: str | Path) -> dict[str, Any]:
    files = [
        "step_outputs.jsonl",
        "gradient_ledger.jsonl",
        "optimizer_ledger.jsonl",
        "weighted_stats.json",
        "attribution_table.jsonl",
        "quota_ledger.jsonl",
        "run_manifest.json",
    ]
    hashes: dict[str, dict[str, str]] = {}
    all_equal = True
    for filename in files:
        hash_a = sha256_file(Path(a) / filename)
        hash_b = sha256_file(Path(b) / filename)
        hashes[filename] = {"round_a": hash_a, "round_b": hash_b, "equal": hash_a == hash_b}
        all_equal = all_equal and hash_a == hash_b
    return {"passed": all_equal, "file_hashes": hashes}


def compare_arrival_orders(default_par: dict[str, Any], alt_par: dict[str, Any]) -> dict[str, Any]:
    default_by_step = {row["step_id"]: row for row in default_par["step_outputs"]}
    alt_by_step = {row["step_id"]: row for row in alt_par["step_outputs"]}
    common = sorted(set(default_by_step) & set(alt_by_step), key=lambda step_id: default_by_step[step_id]["processing_seq"])
    changed = []
    max_diff = 0.0
    experiment_changes: dict[str, int] = {}
    first_changed = None
    for step_id in common:
        left = default_by_step[step_id]
        right = alt_by_step[step_id]
        diff = abs(float(left["prediction_logit"]) - float(right["prediction_logit"]))
        max_diff = max(max_diff, diff)
        if diff > 1.0e-6:
            changed.append(step_id)
            experiment_id = left["experiment_id"]
            experiment_changes[experiment_id] = experiment_changes.get(experiment_id, 0) + 1
            if first_changed is None:
                first_changed = {
                    "step_id": step_id,
                    "experiment_id": experiment_id,
                    "default_processing_seq": left["processing_seq"],
                    "alt_processing_seq": right["processing_seq"],
                    "default_window_id": left["window_id"],
                    "alt_window_id": right["window_id"],
                    "logit_abs_diff": diff,
                }
    return {
        "common_steps": len(common),
        "changed_step_count": len(changed),
        "max_prediction_logit_diff": max_diff,
        "experiment_changed": experiment_changes,
        "first_changed": first_changed,
        "default_overall_weighted_judgment": default_par["stats"]["overall"]["weighted_judgment"],
        "alt_overall_weighted_judgment": alt_par["stats"]["overall"]["weighted_judgment"],
        "attribution": "Same corpus and deterministic seed; order-dependent window assignment/trajectory explains differences. Alt run independently matches its own sequential reference.",
    }


def run_resource_benchmark(output_path: Path | None = None) -> dict[str, Any]:
    corpus = DATA_ROOT / "resource_scale"
    corpus_manifest = generate_profile_corpus(corpus, "resource_scale")
    config = TrainConfig(microbatch_size=32, window_microbatches=4, worker_count=2)
    baseline_times: list[float] = []
    parallel_times: list[float] = []
    peak_rss_kib: list[int] = []
    details: list[dict[str, Any]] = []

    for index in range(2):
        measured = measure_call(
            lambda index=index: run_reference_training(
                corpus,
                config,
                out_dir=RUNS_ROOT / f"resource_scale_reference_{index}",
            )
        )
        baseline_times.append(measured["wall_seconds"])
        details.append({"mode": "reference", "repeat": index, "wall_seconds": measured["wall_seconds"]})

    for index in range(2):
        measured = measure_call(
            lambda index=index: run_parallel_training(
                corpus,
                config,
                out_dir=RUNS_ROOT / f"resource_scale_parallel_{index}",
            ),
            sample_memory=True,
            interval_seconds=0.02,
        )
        parallel_times.append(measured["wall_seconds"])
        peak_rss_kib.append(measured["peak_tree_rss_kib"])
        details.append(
            {
                "mode": "parallel",
                "repeat": index,
                "wall_seconds": measured["wall_seconds"],
                "peak_tree_rss_kib": measured["peak_tree_rss_kib"],
                "peak_tree_rss_mib": measured["peak_tree_rss_kib"] / 1024.0,
            }
        )

    baseline_median = median(baseline_times)
    parallel_median = median(parallel_times)
    time_ratio = parallel_median / baseline_median if baseline_median > 0 else float("inf")
    peak_rss_mib = max(peak_rss_kib) / 1024.0
    report = {
        "config": config.as_dict(),
        "baseline_wall_seconds_samples": baseline_times,
        "parallel_wall_seconds_samples": parallel_times,
        "baseline_median_wall_seconds": baseline_median,
        "parallel_median_wall_seconds": parallel_median,
        "time_ratio": time_ratio,
        "time_ratio_limit": TIME_RATIO_LIMIT,
        "time_passed": time_ratio <= TIME_RATIO_LIMIT,
        "peak_tree_rss_mib": peak_rss_mib,
        "memory_limit_mib": MEMORY_LIMIT_MIB,
        "memory_passed": peak_rss_mib <= MEMORY_LIMIT_MIB,
        "samples": details,
        "passed": time_ratio <= TIME_RATIO_LIMIT and peak_rss_mib <= MEMORY_LIMIT_MIB,
        "measurement_note": "RSS is summed across coordinator and all fork worker processes by walking /proc; wall time includes pool creation and IPC.",
        "corpus": {
            "dir": str(corpus),
            "counts": corpus_manifest["counts"],
            "scenario_counts": corpus_manifest["expected_resolution"],
        },
    }
    target = output_path or (ACCEPTANCE_ROOT / "resource_report.json")
    write_json(target, report)
    return report


def run_resource_benchmark_subprocess() -> dict[str, Any]:
    command = [sys.executable, "-m", "trial_release.cli", "benchmark-resource"]
    completed = subprocess.run(
        command,
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    report_path = ACCEPTANCE_ROOT / "resource_report.json"
    if completed.returncode != 0 or not report_path.exists():
        report = {
            "passed": False,
            "command": command,
            "returncode": completed.returncode,
            "stdout_tail": completed.stdout[-4000:],
            "stderr_tail": completed.stderr[-8000:],
        }
        write_json(report_path, report)
        return report
    return read_json(report_path)


def _write_markdown_report(report: dict[str, Any], path: Path) -> None:
    lines: list[str] = []
    lines.append("# 航天器试验步骤多进程训练放行复验报告")
    lines.append("")
    lines.append(f"**裁定：{report['verdict']}**")
    lines.append("")
    lines.append(f"- 总体通过：`{report['passed']}`")
    lines.append(f"- Python：`{report['environment']['python']}`；PyTorch：`{report['environment']['torch']}`；NumPy：`{report['environment']['numpy']}`")
    lines.append(f"- 运行环境：`{report['environment']['platform']}`，CPU 核数 `{report['environment']['cpu_count']}`")
    lines.append("")
    lines.append("## 门槛结果")
    lines.append("")
    lines.append("| 要求 | 结果 | 关键证据 |")
    lines.append("| --- | --- | --- |")
    for gate in report["gates"]:
        lines.append(f"| {gate['id']} | {'PASS' if gate['passed'] else 'FAIL'} | {gate['detail']} |")
    lines.append("")
    lines.append("## 矩阵摘要")
    lines.append("")
    lines.append("| 语料 | microbatch | 累积窗口 | 比对 | 输出最大差 | 梯度最大差 | 加权相对误差 | 提交 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for row in report["matrix"]:
        summary = row["comparison_summary"]
        lines.append(
            f"| {row['corpus']} | {row['microbatch_size']} | {row['window_microbatches']} | "
            f"{'PASS' if summary['passed'] else 'FAIL'} | {summary['output_max_logit_abs_diff']:.3e} | "
            f"{summary['gradient_max_abs_diff']:.3e} | {summary['weighted_max_relative_error']:.3e} | "
            f"{summary['commit_count_par']} |"
        )
    lines.append("")
    lines.append("## 资源")
    resource = report["resources"]
    lines.append(
        f"- 墙钟比值：`{resource['time_ratio']:.3f}x`（限 `<= {resource['time_ratio_limit']}x`），"
        f"基线中位 `{resource['baseline_median_wall_seconds']:.4f}s`，并行中位 `{resource['parallel_median_wall_seconds']:.4f}s`。"
    )
    lines.append(
        f"- 进程树峰值 RSS 合计：`{resource['peak_tree_rss_mib']:.1f} MiB`（限 `<= {resource['memory_limit_mib']} MiB`）。"
    )
    lines.append("")
    lines.append("## 可复验证据")
    for name, value in report["evidence_files"].items():
        lines.append(f"- `{name}`：`{value}`")
    lines.append("")
    lines.append("## 故障定位演练")
    for case in report["fault_diagnosis"]["cases"]:
        location = case["located_evidence"].get("gradient_first_violation") or case["located_evidence"].get("optimizer_first_drift") or {}
        lines.append(
            f"- `{case['fault_class']}`：检出 `{case['detected']}`；定位 `{json.dumps(location, ensure_ascii=False, sort_keys=True)[:500]}`"
        )
    lines.append("")
    lines.append("## 归属凭据")
    attribution = report["attribution_diagnosis"]
    lines.append(
        f"- 干净解析通过：`{attribution['clean_resolution_passed']}`；重复事件抑制 "
        f"`{attribution['credential_readback']['duplicate_suppressed_events']}`；撤销交付 "
        f"`{attribution['credential_readback']['revoked_delivery_events']}`；配额凭据 "
        f"`{attribution['credential_readback']['quota_credentials']}`。"
    )
    lines.append(
        f"- 取消步骤误计定位到 `{attribution['canceled_step_fault']['manifest_experiment']}` / "
        f"`{attribution['canceled_step_fault']['step_id']}`。"
    )
    lines.append(
        f"- 取消后补传重复定位到 `{attribution['post_cancel_retransmit_duplicate_fault']['manifest_experiment']}` / "
        f"`{attribution['post_cancel_retransmit_duplicate_fault']['step_id']}`。"
    )
    if report["first_failures"]:
        lines.append("")
        lines.append("## 首个失败")
        for failure in report["first_failures"]:
            lines.append(f"- {failure}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_full_acceptance() -> dict[str, Any]:
    ensure_runtime_dirs()
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    ACCEPTANCE_ROOT.mkdir(parents=True, exist_ok=True)

    standard_root = DATA_ROOT / "standard"
    stress_root = DATA_ROOT / "stress_max"
    alt_root = DATA_ROOT / "stress_max_alt"
    generate_profile_corpus(standard_root, "standard")
    stress_manifest = generate_profile_corpus(stress_root, "stress_max")
    generate_profile_corpus(alt_root, "stress_max", arrival_variant="fully_shuffled_alt")

    daily_reference = run_reference_training(standard_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "daily_standard_reference")
    daily_parallel = run_parallel_training(standard_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "daily_standard_parallel")
    daily_comparison = compare_runs(daily_reference, daily_parallel)
    write_json(ACCEPTANCE_ROOT / "daily_comparison.json", daily_comparison)

    matrix: list[dict[str, Any]] = []
    stress_canonical_parallel: dict[str, Any] | None = None
    for microbatch_size in MICROBATCH_GRID:
        for window_microbatches in WINDOW_GRID:
            config = TrainConfig(microbatch_size=microbatch_size, window_microbatches=window_microbatches, worker_count=2)
            tag = f"mb{microbatch_size}_aw{window_microbatches}"
            reference = run_reference_training(
                stress_root,
                config,
                out_dir=RUNS_ROOT / f"stress_{tag}_reference",
            )
            parallel = run_parallel_training(
                stress_root,
                config,
                out_dir=RUNS_ROOT / f"stress_{tag}_parallel",
            )
            comparison = compare_runs(reference, parallel)
            write_json(ACCEPTANCE_ROOT / f"comparison_stress_{tag}.json", comparison)
            entry = {
                "corpus": "stress_max",
                "microbatch_size": microbatch_size,
                "window_microbatches": window_microbatches,
                "reference_dir": str(RUNS_ROOT / f"stress_{tag}_reference"),
                "parallel_dir": str(RUNS_ROOT / f"stress_{tag}_parallel"),
                "comparison_file": str(ACCEPTANCE_ROOT / f"comparison_stress_{tag}.json"),
                "comparison_summary": _comparison_summary(comparison),
            }
            matrix.append(entry)
            if microbatch_size == 8 and window_microbatches == 2:
                stress_canonical_parallel = parallel

    repeat_a = run_parallel_training(standard_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "repeat_round_a")
    repeat_b = run_parallel_training(standard_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "repeat_round_b")
    repeat_consistency = compare_repeat_directories(RUNS_ROOT / "repeat_round_a", RUNS_ROOT / "repeat_round_b")
    write_json(ACCEPTANCE_ROOT / "repeat_consistency.json", repeat_consistency)

    alt_reference = run_reference_training(alt_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "arrival_alt_reference")
    alt_parallel = run_parallel_training(alt_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "arrival_alt_parallel")
    alt_comparison = compare_runs(alt_reference, alt_parallel)
    write_json(ACCEPTANCE_ROOT / "arrival_alt_comparison.json", alt_comparison)
    alt_repeat = run_parallel_training(alt_root, CANONICAL_CONFIG, out_dir=RUNS_ROOT / "arrival_alt_repeat")
    alt_repeat_consistency = compare_repeat_directories(RUNS_ROOT / "arrival_alt_parallel", RUNS_ROOT / "arrival_alt_repeat")
    arrival_comparison = compare_arrival_orders(stress_canonical_parallel or daily_parallel, alt_parallel)
    arrival_report = {
        "same_order_alternative_passed": alt_comparison["passed"],
        "alt_repeat_consistency": alt_repeat_consistency,
        "order_effect": arrival_comparison,
    }
    write_json(ACCEPTANCE_ROOT / "arrival_order_comparison.json", arrival_report)

    boundary_specs = [
        ("single_parameter_fragment", TrainConfig(microbatch_size=4, window_microbatches=2, worker_count=2)),
        ("all_padding_positions", TrainConfig(microbatch_size=4, window_microbatches=2, worker_count=2)),
        ("steps_lt_microbatch", TrainConfig(microbatch_size=8, window_microbatches=2, worker_count=2)),
        ("equal_fragment_lengths", TrainConfig(microbatch_size=4, window_microbatches=2, worker_count=2)),
        ("single_step", TrainConfig(microbatch_size=8, window_microbatches=2, worker_count=2)),
        ("mixed_boundary_tail", TrainConfig(microbatch_size=4, window_microbatches=2, worker_count=2)),
    ]
    boundary_results: list[dict[str, Any]] = []
    for case, config in boundary_specs:
        corpus_root = DATA_ROOT / "boundary" / case
        generate_boundary_corpus(corpus_root, case)
        reference = run_reference_training(corpus_root, config, out_dir=RUNS_ROOT / f"boundary_{case}_reference")
        parallel = run_parallel_training(corpus_root, config, out_dir=RUNS_ROOT / f"boundary_{case}_parallel")
        comparison = compare_runs(reference, parallel)
        write_json(ACCEPTANCE_ROOT / f"boundary_{case}_comparison.json", comparison)
        all_padding_shared_max = 0.0
        if case == "all_padding_positions":
            all_padding_shared_max = max(
                (
                    float(row.get("gradient_max_abs", 0.0))
                    for row in parallel["gradient_ledger"]
                    if row.get("record_type") == "parameter_reduction"
                    and row.get("parameter_role") == "shared_submodule"
                ),
                default=0.0,
            )
        boundary_results.append(
            {
                "case": case,
                "config": config.as_dict(),
                "corpus_dir": str(corpus_root),
                "boundary_flags": parallel["boundary"],
                "step_count": len(parallel["step_outputs"]),
                "commit_count": len(parallel["commit_ledger"]),
                "all_outputs_finite": comparison["outputs"]["all_outputs_finite"],
                "max_output_diff": comparison["outputs"]["max_prediction_logit_abs_diff"],
                "gradient_max_abs_diff": comparison["gradients"]["max_abs_gradient_diff"],
                "passed": comparison["passed"] and parallel["boundary"]["boundary_config_detected"],
                "comparison_file": str(ACCEPTANCE_ROOT / f"boundary_{case}_comparison.json"),
                "all_padding_shared_gradient_max_abs": all_padding_shared_max,
                "padding_contribution_zero": bool(all_padding_shared_max == 0.0) if case == "all_padding_positions" else None,
            }
        )
    boundary_report = {"cases": boundary_results, "passed": all(item["passed"] for item in boundary_results)}
    write_json(ACCEPTANCE_ROOT / "boundary_report.json", boundary_report)

    resources = run_resource_benchmark_subprocess()

    fault_corpus = build_fault_corpus(DATA_ROOT / "fault_small")
    fault_diagnosis = diagnose_training_faults(fault_corpus)
    write_json(ACCEPTANCE_ROOT / "fault_diagnosis.json", fault_diagnosis)
    attribution_diagnosis = diagnose_attribution_faults(stress_root)
    write_json(ACCEPTANCE_ROOT / "attribution_diagnosis.json", attribution_diagnosis)

    stress_outputs = stress_canonical_parallel["step_outputs"] if stress_canonical_parallel else []
    tier_evidence = {
        "profile": stress_manifest["profile"]["name"],
        "declared_short_fragment_ratio": stress_manifest["profile"]["short_fragment_ratio"],
        "declared_high_padding_ratio": stress_manifest["profile"]["high_padding_ratio"],
        "steps_with_short_fragment": sum("short_fragment" in row.get("profile_tags", []) for row in stress_outputs),
        "steps_with_high_padding": sum("high_padding" in row.get("profile_tags", []) for row in stress_outputs),
        "total_steps": len(stress_outputs),
        "stress_segment_stats": stress_canonical_parallel["stats"]["profile_segments"] if stress_canonical_parallel else {},
        "excluded_or_filtered_steps": 0,
        "method": "All upper-tier steps remain in the same stress run; no tier removal or ratio reduction.",
    }
    write_json(ACCEPTANCE_ROOT / "stress_tier_evidence.json", tier_evidence)

    readback_resolved = load_corpus(stress_root)
    sample_cancel = stress_manifest["scenarios"]["canceled_step_ids"][0]
    sample_retx = stress_manifest["scenarios"]["post_cancel_retransmitted_step_ids"][0]
    readback_check = {
        "canceled_step_query": query_attribution(readback_resolved, step_id=sample_cancel),
        "retransmit_step_query": query_attribution(readback_resolved, step_id=sample_retx),
        "daily_gradient_ledger_records": len(read_jsonl(RUNS_ROOT / "daily_standard_parallel" / "gradient_ledger.jsonl")),
        "daily_commit_records": len(read_jsonl(RUNS_ROOT / "daily_standard_parallel" / "optimizer_ledger.jsonl")),
    }
    write_json(ACCEPTANCE_ROOT / "ledger_readback_check.json", readback_check)

    matrix_passed = all(row["comparison_summary"]["passed"] for row in matrix)
    max_gradient_diff = max(
        float(row["comparison_summary"]["gradient_max_abs_diff"] or 0.0) for row in matrix + [{"comparison_summary": _comparison_summary(daily_comparison)}]
    )
    max_weighted_rel = max(
        float(row["comparison_summary"]["weighted_max_relative_error"] or 0.0) for row in matrix + [{"comparison_summary": _comparison_summary(daily_comparison)}]
    )
    gates = [
        {
            "id": "R1_exactly_once_output_identity",
            "passed": daily_comparison["passed"] and all(
                row["comparison_summary"]["id_order_equal"] and row["comparison_summary"]["exactly_once_audit_passed"]
                for row in matrix
            ),
            "detail": f"daily ids/outputs match; matrix id order and zero duplicate/missing/cancel inclusion; daily max logit diff={daily_comparison['outputs']['max_prediction_logit_abs_diff']:.3e}",
        },
        {
            "id": "R2_shared_gradient_accounts",
            "passed": bool(
                daily_comparison["gradients"]["passed"]
                and all(
                    row["comparison_summary"]["gradient_ledger_records_equal"]
                    and row["comparison_summary"]["gradient_account_mismatch_count"] == 0
                    for row in matrix
                )
                and max_gradient_diff <= 1e-5
                and all(
                    int(row.get("virtual_duplicate_position_count", 0)) == 0
                    for row in daily_parallel["gradient_ledger"]
                    if row.get("record_type") == "path_consumption"
                )
            ),
            "detail": f"max gradient abs diff={max_gradient_diff:.3e} <= 1e-5; window path/reduction accounts equal; virtual duplicate positions=0; first violation locator available",
        },
        {
            "id": "R3_optimizer_commit_windows",
            "passed": daily_comparison["optimizer"]["passed"] and all(row["comparison_summary"]["passed"] and not row["comparison_summary"]["duplicate_windows"] and not row["comparison_summary"]["missing_windows"] and row["comparison_summary"]["version_sequence_equal"] for row in matrix),
            "detail": "Four microbatch/window grids have one commit per window, equal parameter version sequence and equal tail counts.",
        },
        {
            "id": "R4_upper_stress_weighted_stats",
            "passed": matrix_passed and max_weighted_rel <= 1e-3 and tier_evidence["steps_with_short_fragment"] > 0 and tier_evidence["steps_with_high_padding"] > 0,
            "detail": f"stress short={tier_evidence['steps_with_short_fragment']}/{tier_evidence['total_steps']}, high-padding={tier_evidence['steps_with_high_padding']}/{tier_evidence['total_steps']}; max weighted relative error={max_weighted_rel:.3e} <= 1e-3",
        },
        {
            "id": "R5_time_memory_budget",
            "passed": resources["passed"],
            "detail": f"time ratio={resources['time_ratio']:.3f} <= 4.0; peak total RSS={resources['peak_tree_rss_mib']:.1f} MiB <= 1536 MiB",
        },
        {
            "id": "R6_repeat_and_arrival_replay",
            "passed": repeat_consistency["passed"] and alt_comparison["passed"] and alt_repeat_consistency["passed"],
            "detail": f"two standard rounds canonical artifact hashes equal={repeat_consistency['passed']}; alt arrival matches reference and alt repeat hashes equal={alt_repeat_consistency['passed']}; order effect changed={arrival_comparison['changed_step_count']} steps",
        },
        {
            "id": "R7_attribution_quota_credentials",
            "passed": bool(
                attribution_diagnosis["all_attribution_faults_detected"]
                and attribution_diagnosis["canceled_step_fault"]["detected"]
                and attribution_diagnosis["post_cancel_retransmit_duplicate_fault"]["detected"]
                and readback_check["canceled_step_query"]["attribution"]
                and readback_check["retransmit_step_query"]["attribution"]
            ),
            "detail": "Canceled-step and post-cancel retransmit duplicate faults locate to separate experiments; attribution and quota tables cross-read.",
        },
        {
            "id": "R8_boundary_batches",
            "passed": bool(
                boundary_report["passed"]
                and all(item.get("padding_contribution_zero", True) is not False for item in boundary_results)
            ),
            "detail": "; ".join(
                f"{item['case']}:{'PASS' if item['passed'] else 'FAIL'} finite={item['all_outputs_finite']} "
                f"flags={item['boundary_flags']['boundary_config_detected']} padding_zero={item.get('padding_contribution_zero')}"
                for item in boundary_results
            ),
        },
        {
            "id": "R9_ledger_readback_and_fault_localization",
            "passed": fault_diagnosis["all_faults_detected"] and bool(readback_check["daily_gradient_ledger_records"]) and bool(readback_check["daily_commit_records"]),
            "detail": f"All {len(fault_diagnosis['cases'])} injected reduction/commit faults detected with window/process/step location; daily ledger rows gradient={readback_check['daily_gradient_ledger_records']}, commits={readback_check['daily_commit_records']}.",
        },
    ]
    first_failures = [f"{gate['id']}: {gate['detail']}" for gate in gates if not gate["passed"]]
    verdict = "RELEASE" if not first_failures else "HOLD"
    report = {
        "schema": "spacecraft-acceptance-report/v1",
        "verdict": verdict,
        "passed": not first_failures,
        "generated_for_uid": "42a8691e-default-1242",
        "thresholds": {
            "gradient_max_abs": 1e-5,
            "output_max_abs": 1e-6,
            "weighted_relative_error": 1e-3,
            "time_ratio_max": TIME_RATIO_LIMIT,
            "memory_mib_max": MEMORY_LIMIT_MIB,
        },
        "environment": {
            "python": sys.version.split()[0],
            "torch": torch.__version__,
            "numpy": np.__version__,
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "corpora": {
            "standard": str(standard_root),
            "stress_max": str(stress_root),
            "stress_max_alt": str(alt_root),
            "stress_manifest_counts": stress_manifest["counts"],
        },
        "daily_comparison_summary": _comparison_summary(daily_comparison),
        "matrix": matrix,
        "repeat_consistency": repeat_consistency,
        "arrival_report": arrival_report,
        "boundary_report": boundary_report,
        "resources": resources,
        "fault_diagnosis": fault_diagnosis,
        "attribution_diagnosis": attribution_diagnosis,
        "stress_tier_evidence": tier_evidence,
        "ledger_readback_check": {
            "daily_gradient_ledger_records": readback_check["daily_gradient_ledger_records"],
            "daily_commit_records": readback_check["daily_commit_records"],
            "canceled_step_query_step_id": sample_cancel,
            "retransmit_step_query_step_id": sample_retx,
        },
        "gates": gates,
        "first_failures": first_failures,
        "evidence_files": {
            "daily_comparison": str(ACCEPTANCE_ROOT / "daily_comparison.json"),
            "matrix_directory": str(ACCEPTANCE_ROOT),
            "repeat_consistency": str(ACCEPTANCE_ROOT / "repeat_consistency.json"),
            "arrival_order_comparison": str(ACCEPTANCE_ROOT / "arrival_order_comparison.json"),
            "boundary_report": str(ACCEPTANCE_ROOT / "boundary_report.json"),
            "resource_report": str(ACCEPTANCE_ROOT / "resource_report.json"),
            "fault_diagnosis": str(ACCEPTANCE_ROOT / "fault_diagnosis.json"),
            "attribution_diagnosis": str(ACCEPTANCE_ROOT / "attribution_diagnosis.json"),
            "release_decision": str(REPORTS_ROOT / "release_decision.json"),
            "acceptance_markdown": str(ACCEPTANCE_ROOT / "acceptance_report.md"),
        },
    }
    write_json(ACCEPTANCE_ROOT / "acceptance_report.json", report)
    write_json(REPORTS_ROOT / "release_decision.json", {
        "verdict": verdict,
        "passed": report["passed"],
        "basis": gates,
        "first_failures": first_failures,
        "report": str(ACCEPTANCE_ROOT / "acceptance_report.json"),
    })
    _write_markdown_report(report, ACCEPTANCE_ROOT / "acceptance_report.md")
    return report
