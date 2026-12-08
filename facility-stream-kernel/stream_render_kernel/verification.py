"""End-to-end acceptance verification for the streaming render kernel."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .accounting import diff_fields, recompute_curve, to_jsonable
from .generator import (
    CAPACITY_SEED,
    DEFAULT_SEED,
    build_canonical_scenario,
    build_capacity_scenario,
)
from .kernel import CollectingSink, StreamingRenderKernel
from .records import ensure_directory, load_json, load_jsonl, write_json, write_run_records
from .reference import build_reference, expected_prefix

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RECORDS_ROOT = PROJECT_ROOT / "records"
BENCHMARK_PATH = RECORDS_ROOT / "benchmark" / "benchmark.json"


class CheckCollector:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, passed: bool, **details: Any) -> bool:
        row = {"name": name, "passed": bool(passed), "details": details}
        self.checks.append(row)
        return bool(passed)

    @property
    def passed_count(self) -> int:
        return sum(1 for check in self.checks if check["passed"])

    @property
    def failed_count(self) -> int:
        return sum(1 for check in self.checks if not check["passed"])


def run_kernel(scenario: Any, max_slots: int, sink: Any = None) -> StreamingRenderKernel:
    kernel = StreamingRenderKernel(max_slots=max_slots, sink=sink, record_curve=True)
    for event in scenario.events:
        kernel.process_event(event)
    kernel.close()
    return kernel


def check_classification(
    scenario: Any,
    kernel: StreamingRenderKernel,
    collector: CheckCollector,
    prefix: str,
) -> list[dict[str, Any]]:
    records_by_key = {
        (record.cancel_seq, record.call_id): record for record in kernel.cancellations
    }
    rows: list[dict[str, Any]] = []
    matched = 0
    mismatches: list[dict[str, Any]] = []

    for plan in scenario.plans:
        record = records_by_key.get((plan.cancel_seq, plan.call_id))
        if record is None:
            mismatches.append({"call_id": plan.call_id, "problem": "missing cancel record"})
            continue
        actual_path = tuple(record.path)
        expected_path = tuple(plan.path)
        ok = (
            record.category == plan.category
            and record.event_seq == plan.cancel_event_seq
            and record.after_event_seq == plan.after_event_seq
            and record.after_fragment_seq == plan.after_fragment_seq
            and record.after_call_fragment_index == plan.after_call_fragment_index
            and record.depth == plan.depth
            and actual_path == expected_path
        )
        matched += int(ok)
        row = {
            "call_id": plan.call_id,
            "expected_category": plan.category,
            "actual_category": record.category,
            "boundary_event_seq": plan.after_event_seq,
            "boundary_fragment_seq": plan.after_fragment_seq,
            "call_fragment_index": plan.after_call_fragment_index,
            "depth": plan.depth,
            "nesting_path": list(plan.path),
            "strategy": plan.strategy,
            "matched": ok,
        }
        rows.append(row)
        if not ok:
            mismatches.append(
                {
                    "call_id": plan.call_id,
                    "expected": {
                        "category": plan.category,
                        "after_event_seq": plan.after_event_seq,
                        "after_fragment_seq": plan.after_fragment_seq,
                        "index": plan.after_call_fragment_index,
                        "depth": plan.depth,
                        "path": list(plan.path),
                    },
                    "actual": {
                        "category": record.category,
                        "after_event_seq": record.after_event_seq,
                        "after_fragment_seq": record.after_fragment_seq,
                        "index": record.after_call_fragment_index,
                        "depth": record.depth,
                        "path": list(record.path),
                    },
                }
            )

    categories = Counter(record.category for record in kernel.cancellations)
    required = {
        "tool_name_middle",
        "arguments_middle",
        "nested_arguments_middle",
        "after_finish",
    }
    collector.check(
        f"{prefix}: four landing classes and exact boundaries",
        matched == len(scenario.plans) and required.issubset(categories),
        total_plans=len(scenario.plans),
        matched=matched,
        accuracy=matched / len(scenario.plans) if scenario.plans else 0.0,
        category_counts=dict(categories),
        mismatches=mismatches,
        classifications=rows,
    )
    return rows


def check_cancellation_accounting(
    scenario: Any,
    kernel: StreamingRenderKernel,
    collector: CheckCollector,
    prefix: str,
    sink: CollectingSink | None = None,
) -> dict[str, Any]:
    reference = build_reference(scenario.events)
    releases_by_seq = {release.release_seq: release for release in kernel.releases}
    cancel_by_key = {
        (record.cancel_seq, record.call_id): record for record in kernel.cancellations
    }
    plan_call_ids = {plan.call_id for plan in scenario.plans}
    mismatches: list[dict[str, Any]] = []
    plan_rows: list[dict[str, Any]] = []

    for plan in scenario.plans:
        account = kernel.accounts[plan.call_id]
        cancel_record = cancel_by_key[(plan.cancel_seq, plan.call_id)]
        release = releases_by_seq.get(cancel_record.release_seq) if cancel_record.release_seq else None
        prefix_truth = expected_prefix(reference, plan.call_id, plan.after_fragment_seq)
        step_bytes = sum(step.bytes for step in account.render_steps)
        later_stream_fragments = [
            event
            for event in scenario.events
            if event.__class__.__name__ == "FragmentEvent"
            and event.call_id == plan.call_id
            and event.event_seq > plan.cancel_event_seq
        ]
        expected_reason = (
            "cancel_after_finish"
            if plan.category == "after_finish"
            else "cancel_midstream"
        )
        checks = {
            "prefix_fragment_count": account.rendered_fragment_count
            == prefix_truth["fragment_count"],
            "prefix_bytes": account.rendered_bytes == prefix_truth["rendered_bytes"],
            "step_bytes_sum": step_bytes == account.rendered_bytes,
            "cancel_record_amounts": (
                cancel_record.rendered_blocks_at_cancel == account.rendered_fragment_count
                and cancel_record.rendered_bytes_at_cancel == account.rendered_bytes
                and cancel_record.released_blocks == account.rendered_fragment_count
                and cancel_record.released_bytes == account.rendered_bytes
            ),
            "release_exists": release is not None,
            "release_blocks_exact": release is not None
            and release.blocks == account.rendered_fragment_count,
            "release_bytes_exact": release is not None
            and release.bytes == account.rendered_bytes == step_bytes,
            "slot_released": account.slot is None,
            "release_timing": release is not None
            and release.event_seq == plan.cancel_event_seq
            and release.fragment_seq == plan.after_fragment_seq,
            "release_reason": release is not None and release.reason == expected_reason,
            "no_later_stream_fragments": len(later_stream_fragments) == 0,
            "no_negative_buffer": kernel.live_buffer_bytes >= 0 and release is not None and release.bytes >= 0,
        }
        failed = [name for name, ok in checks.items() if not ok]
        row = {
            "call_id": plan.call_id,
            "category": plan.category,
            "rendered_fragments": account.rendered_fragment_count,
            "rendered_bytes": account.rendered_bytes,
            "released_blocks": release.blocks if release else None,
            "released_bytes": release.bytes if release else None,
            "slot": release.slot if release else None,
            "release_seq": cancel_record.release_seq,
            "later_stream_fragments": len(later_stream_fragments),
            "failed_checks": failed,
        }
        plan_rows.append(row)
        if failed:
            mismatches.append({"call_id": plan.call_id, "failed_checks": failed, "row": row})

    uncancelled_rows: list[dict[str, Any]] = []
    reference_diff_count = 0
    for call_id in reference["call_order"]:
        if call_id in plan_call_ids:
            continue
        ref_call = reference["calls"][call_id]
        account = kernel.accounts[call_id]
        count_delta = account.rendered_fragment_count - int(ref_call["fragment_count"])
        bytes_delta = account.rendered_bytes - int(ref_call["rendered_bytes"])
        text_delta = None
        if sink is not None:
            actual_text = sink.rendered_text(call_id)
            text_delta = 0 if actual_text == ref_call["stream_text"] else 1
        row = {
            "call_id": call_id,
            "reference_fragment_count": ref_call["fragment_count"],
            "kernel_fragment_count": account.rendered_fragment_count,
            "fragment_count_delta": count_delta,
            "reference_bytes": ref_call["rendered_bytes"],
            "kernel_bytes": account.rendered_bytes,
            "bytes_delta": bytes_delta,
            "stream_text_diff": text_delta,
        }
        uncancelled_rows.append(row)
        if count_delta != 0 or bytes_delta != 0 or text_delta not in (None, 0):
            reference_diff_count += 1

    collector.check(
        f"{prefix}: cancellation release equals rendered amount",
        not mismatches,
        cancellation_count=len(plan_rows),
        mismatches=mismatches,
        plan_accounting=plan_rows,
    )
    collector.check(
        f"{prefix}: uncancelled calls match one-shot reference",
        reference_diff_count == 0,
        compared_calls=len(uncancelled_rows),
        differing_calls=reference_diff_count,
        rows=uncancelled_rows,
    )
    return {
        "reference": reference,
        "plan_rows": plan_rows,
        "uncancelled_rows": uncancelled_rows,
        "mismatches": mismatches,
    }


def check_curve_from_disk(out_dir: Path, collector: CheckCollector, prefix: str) -> dict[str, Any]:
    admissions = load_jsonl(out_dir / "admissions.jsonl")
    accounts = load_jsonl(out_dir / "call_accounts.jsonl")
    releases = load_jsonl(out_dir / "releases.jsonl")
    curve = load_jsonl(out_dir / "capacity_curve.jsonl")
    report = recompute_curve(admissions, accounts, releases, curve)
    collector.check(
        f"{prefix}: capacity curve recomputes from persisted accounts",
        report["mismatch_count"] == 0,
        **report,
    )
    return report


def check_required_records(out_dir: Path, collector: CheckCollector, prefix: str) -> None:
    required_files = [
        "call_accounts.jsonl",
        "releases.jsonl",
        "capacity_curve.jsonl",
        "admissions.jsonl",
        "cancel_classifications.jsonl",
        "reference_render.json",
        "run_summary.json",
        "events.jsonl",
    ]
    missing = [name for name in required_files if not (out_dir / name).is_file()]
    accounts = load_jsonl(out_dir / "call_accounts.jsonl") if not missing else []
    required_fields = {
        "call_id",
        "slot",
        "arrival_event_seq",
        "admitted_event_seq",
        "rendered_fragment_count",
        "rendered_bytes",
        "render_steps",
        "state",
    }
    field_missing = []
    for account in accounts:
        absent = required_fields - set(account)
        if absent:
            field_missing.append({"call_id": account.get("call_id"), "missing": sorted(absent)})
    reference_problems: list[dict[str, Any]] = []
    reference_path = out_dir / "reference_render.json"
    reference_call_count = 0
    if reference_path.is_file():
        reference = load_json(reference_path)
        reference_call_count = len(reference.get("calls", {}))
        for call_id, call in reference.get("calls", {}).items():
            if not call.get("reference_complete", False) or call.get("arguments") is None:
                reference_problems.append(
                    {"call_id": call_id, "parse_error": call.get("parse_error")}
                )
    collector.check(
        f"{prefix}: persisted lifecycle records contain required fields",
        not missing
        and not field_missing
        and bool(accounts)
        and not reference_problems
        and reference_call_count == len(accounts),
        missing_files=missing,
        field_missing=field_missing,
        account_count=len(accounts),
        reference_call_count=reference_call_count,
        reference_problems=reference_problems,
        directory=str(out_dir),
    )


def check_capacity_order_and_timing(
    scenario: Any,
    kernel: StreamingRenderKernel,
    collector: CheckCollector,
) -> dict[str, Any]:
    first_arrival: dict[str, int] = {}
    for event in scenario.events:
        if event.__class__.__name__ == "FragmentEvent":
            first_arrival.setdefault(event.call_id, event.event_seq)

    arrival_order = sorted(first_arrival, key=lambda call_id: (first_arrival[call_id], call_id))
    admission_order = [
        admission.call_id
        for admission in sorted(kernel.admissions, key=lambda item: item.admission_seq)
    ]
    arrival_rank = {call_id: index for index, call_id in enumerate(arrival_order)}
    inversions = 0
    inversion_pairs: list[list[str]] = []
    for left in range(len(admission_order)):
        for right in range(left + 1, len(admission_order)):
            if arrival_rank[admission_order[left]] > arrival_rank[admission_order[right]]:
                inversions += 1
                inversion_pairs.append([admission_order[left], admission_order[right]])

    releases_by_seq = {release.release_seq: release for release in kernel.releases}
    queued_admissions = [admission for admission in kernel.admissions if admission.was_queued]
    timing_mismatches: list[dict[str, Any]] = []
    max_release_to_admit_gap = 0
    for admission in queued_admissions:
        release = releases_by_seq.get(admission.trigger_release_seq or -1)
        if release is None:
            timing_mismatches.append({"call_id": admission.call_id, "problem": "missing trigger release"})
            continue
        gap = int(admission.allocated_fragment_seq - release.fragment_seq)
        max_release_to_admit_gap = max(max_release_to_admit_gap, gap)
        if (
            admission.allocated_event_seq != release.event_seq
            or gap < 0
            or gap > 1
        ):
            timing_mismatches.append(
                {
                    "call_id": admission.call_id,
                    "release_event_seq": release.event_seq,
                    "admission_event_seq": admission.allocated_event_seq,
                    "release_fragment_seq": release.fragment_seq,
                    "admission_fragment_seq": admission.allocated_fragment_seq,
                    "gap_fragment_cycles": gap,
                }
            )

    max_used = max(point.used_slots for point in kernel.curve)
    max_queued = max(point.queued_calls for point in kernel.curve)
    max_buffer = max(point.buffer_bytes for point in kernel.curve)
    slot_violations = [
        point.event_seq
        for point in kernel.curve
        if point.used_slots > kernel.max_slots or any(slot > kernel.max_slots for slot in point.slot_numbers)
    ]

    collector.check(
        "capacity: 40+ calls and 8-slot peak",
        len(kernel.accounts) >= 40 and max_used == 8 and max_queued == 40,
        call_count=len(kernel.accounts),
        max_slots=kernel.max_slots,
        max_used_slots=max_used,
        max_queued_calls=max_queued,
        max_buffer_bytes=max_buffer,
    )
    collector.check(
        "capacity: FIFO admission order has zero inversions",
        admission_order == arrival_order and inversions == 0,
        arrival_order=arrival_order,
        admission_order=admission_order,
        inversion_count=inversions,
        inversion_pairs=inversion_pairs[:20],
    )
    collector.check(
        "capacity: queued admission within one fragment cycle after release",
        not timing_mismatches and len(queued_admissions) == 40,
        queued_admission_count=len(queued_admissions),
        max_release_to_admit_gap_fragment_cycles=max_release_to_admit_gap,
        mismatches=timing_mismatches,
    )
    collector.check(
        "capacity: no slot oversubscription and zero residual at end",
        not slot_violations
        and kernel.used_slots() == 0
        and kernel.live_buffer_bytes == 0
        and kernel.curve[-1].used_slots == 0
        and kernel.curve[-1].buffer_bytes == 0,
        slot_violation_events=slot_violations,
        final_used_slots=kernel.used_slots(),
        final_buffer_bytes=kernel.live_buffer_bytes,
        final_curve_point=to_jsonable(kernel.curve[-1]),
    )
    return {
        "arrival_order": arrival_order,
        "admission_order": admission_order,
        "inversions": inversions,
        "max_used": max_used,
        "max_queued": max_queued,
        "max_gap": max_release_to_admit_gap,
    }


def compare_record_directories(directory_a: Path, directory_b: Path) -> dict[str, Any]:
    files_a = {path.relative_to(directory_a).as_posix(): path for path in directory_a.rglob("*") if path.is_file()}
    files_b = {path.relative_to(directory_b).as_posix(): path for path in directory_b.rglob("*") if path.is_file()}
    all_names = sorted(set(files_a) | set(files_b))
    byte_different: list[str] = []
    field_differences: list[dict[str, Any]] = []

    for name in all_names:
        if name not in files_a or name not in files_b:
            byte_different.append(name)
            continue
        bytes_a = files_a[name].read_bytes()
        bytes_b = files_b[name].read_bytes()
        if bytes_a != bytes_b:
            byte_different.append(name)
        if name.endswith(".json"):
            field_differences.extend(diff_fields(json.loads(bytes_a), json.loads(bytes_b), name))
        elif name.endswith(".jsonl"):
            rows_a = [json.loads(line) for line in bytes_a.decode("utf-8").splitlines() if line.strip()]
            rows_b = [json.loads(line) for line in bytes_b.decode("utf-8").splitlines() if line.strip()]
            field_differences.extend(diff_fields(rows_a, rows_b, name))

    return {
        "file_count_a": len(files_a),
        "file_count_b": len(files_b),
        "byte_different_files": byte_different,
        "field_diff_count": len(field_differences),
        "field_differences": field_differences[:50],
    }


def check_determinism(collector: CheckCollector) -> dict[str, Any]:
    root = RECORDS_ROOT / "determinism"
    run_a = root / "run-a"
    run_b = root / "run-b"
    shutil.rmtree(root, ignore_errors=True)

    scenario_a = build_canonical_scenario(DEFAULT_SEED)
    kernel_a = run_kernel(scenario_a, 16)
    write_run_records(run_a, scenario_a, kernel_a)

    scenario_b = build_canonical_scenario(DEFAULT_SEED)
    kernel_b = run_kernel(scenario_b, 16)
    write_run_records(run_b, scenario_b, kernel_b)

    comparison = compare_record_directories(run_a, run_b)
    collector.check(
        "determinism: same seed and timeline produce identical ledgers",
        comparison["field_diff_count"] == 0 and not comparison["byte_different_files"],
        **comparison,
    )
    return comparison


def check_pause_resume(collector: CheckCollector) -> dict[str, Any]:
    scenario = build_canonical_scenario(DEFAULT_SEED)
    one_shot = run_kernel(scenario, 16)

    paused_kernel = StreamingRenderKernel(max_slots=16, record_curve=True)
    split_at = len(scenario.events) // 2
    for event in scenario.events[:split_at]:
        paused_kernel.process_event(event)
    time.sleep(0.02)
    for event in scenario.events[split_at:]:
        paused_kernel.process_event(event)
    paused_kernel.close()

    expected_bundle = to_jsonable(one_shot.export_bundle())
    resumed_bundle = to_jsonable(paused_kernel.export_bundle())
    differences = diff_fields(expected_bundle, resumed_bundle, "pause_resume")
    result = {
        "pause_after_event_index": split_at,
        "pause_seconds_without_new_fragment": 0.02,
        "difference_count": len(differences),
        "differences": differences[:50],
    }
    collector.check(
        "pause/resume: resumed ledger equals one-shot feeding",
        len(differences) == 0,
        **result,
    )
    return result


def run_benchmark_check(collector: CheckCollector) -> dict[str, Any]:
    ensure_directory(BENCHMARK_PATH.parent)
    command = [
        sys.executable,
        "-m",
        "stream_render_kernel.benchmark",
        "--fragments",
        "220000",
        "--seed",
        str(DEFAULT_SEED),
        "--output",
        str(BENCHMARK_PATH),
    ]
    try:
        process = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            text=True,
            capture_output=True,
            timeout=180,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        collector.check("benchmark: 220000 fragments completed", False, error="timeout")
        return {"error": "timeout", "stdout": exc.stdout, "stderr": exc.stderr}

    if process.returncode != 0 or not BENCHMARK_PATH.is_file():
        collector.check(
            "benchmark: 220000 fragments completed",
            False,
            returncode=process.returncode,
            stdout=process.stdout[-4000:],
            stderr=process.stderr[-4000:],
        )
        return {"returncode": process.returncode, "stderr": process.stderr}

    metrics = load_json(BENCHMARK_PATH)
    collector.check(
        "performance: at least 200000 fragments fed one-by-one",
        metrics["processed_fragment_events"] >= 200_000,
        processed_fragment_events=metrics["processed_fragment_events"],
    )
    collector.check(
        "performance: throughput >= 8000 fragments/s",
        metrics["throughput_fragments_per_second"] >= 8_000,
        throughput_fragments_per_second=metrics["throughput_fragments_per_second"],
        threshold=8_000,
        elapsed_seconds=metrics["elapsed_seconds"],
    )
    collector.check(
        "performance: max single-fragment processing <= 40 ms",
        metrics["max_single_fragment_process_ms"] <= 40.0,
        max_single_fragment_process_ms=metrics["max_single_fragment_process_ms"],
        limit_ms=40.0,
    )
    collector.check(
        "performance: peak process RSS <= 192 MiB",
        metrics["peak_rss_mib"] <= 192.0,
        peak_rss_mib=metrics["peak_rss_mib"],
        peak_rss_kib=metrics["peak_rss_kib"],
        limit_mib=192.0,
        measurement="resource.getrusage(RUSAGE_SELF).ru_maxrss in fresh benchmark subprocess",
    )
    return metrics


def write_markdown_report(report: dict[str, Any], path: Path) -> None:
    checks = report["checks"]
    passed = report["summary"]["passed"]
    total = report["summary"]["total"]
    metrics = report.get("benchmark", {})
    lines: list[str] = []
    lines.append("# 流式工具调用增量渲染内核验收报告")
    lines.append("")
    lines.append(f"- 生成时间（UTC）：`{report['generated_at_utc']}`")
    lines.append(f"- Python：`{report['python_version']}`")
    lines.append(f"- 平台：`{report['platform']}`")
    lines.append(f"- 验收结论：**{'全部通过' if report['summary']['failed'] == 0 else '存在失败项'}**（{passed}/{total}）")
    lines.append("")
    lines.append("## 实测容量与资源")
    lines.append("")
    if metrics and "throughput_fragments_per_second" in metrics:
        lines.append("| 指标 | 实测 | 门槛 | 结果 |")
        lines.append("| --- | ---: | ---: | --- |")
        rows = [
            (
                "逐片段处理数",
                f"{metrics['processed_fragment_events']:,}",
                "≥ 200,000",
                metrics["passes"]["fragment_count_at_least_200000"],
            ),
            (
                "端到端吞吐（含固定种子生成）",
                f"{metrics['throughput_fragments_per_second']:,.1f} 片段/秒",
                "≥ 8,000 片段/秒",
                metrics["passes"]["throughput"],
            ),
            (
                "最长单片段处理",
                f"{metrics['max_single_fragment_process_ms']:.3f} ms",
                "≤ 40 ms",
                metrics["passes"]["max_latency"],
            ),
            (
                "进程峰值内存",
                f"{metrics['peak_rss_mib']:.1f} MiB（{metrics['peak_rss_kib']:,} KiB）",
                "≤ 192 MiB",
                metrics["passes"]["peak_memory"],
            ),
        ]
        for name, actual, limit, ok in rows:
            lines.append(f"| {name} | {actual} | {limit} | {'PASS' if ok else 'FAIL'} |")
    lines.append("")
    lines.append("## 验收项")
    lines.append("")
    lines.append("| 检查项 | 结果 | 关键证据 |")
    lines.append("| --- | --- | --- |")
    for check in checks:
        details = check["details"]
        evidence_parts = []
        for key in [
            "matched",
            "total_plans",
            "accuracy",
            "category_counts",
            "mismatch_count",
            "compared_calls",
            "differing_calls",
            "call_count",
            "max_used_slots",
            "max_queued_calls",
            "inversion_count",
            "queued_admission_count",
            "max_release_to_admit_gap_fragment_cycles",
            "difference_count",
            "field_diff_count",
            "throughput_fragments_per_second",
            "max_single_fragment_process_ms",
            "peak_rss_mib",
        ]:
            if key in details:
                value = details[key]
                if isinstance(value, float):
                    value = round(value, 4)
                evidence_parts.append(f"{key}={value}")
        evidence = "; ".join(evidence_parts)[:500].replace("|", "\\|")
        lines.append(
            f"| {check['name'].replace('|', '\\|')} | {'PASS' if check['passed'] else 'FAIL'} | {evidence} |"
        )
    lines.append("")
    lines.append("## 可回看记录")
    lines.append("")
    lines.append("- `records/canonical/`：四类落点、逐调用账目、释放清单、分类、真值和全量容量曲线。")
    lines.append("- `records/capacity/`：48 调用、8 槽位、40 个排队准入和 FIFO 逆序核对。")
    lines.append("- `records/determinism/run-a/` 与 `run-b/`：同种子重复运行的逐字段一致记录。")
    lines.append("- `records/benchmark/benchmark.json`：220,000 片段性能与峰值内存。")
    lines.append("- `records/verification_report.json`：机器可读完整验收结果。")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def run_verification() -> dict[str, Any]:
    ensure_directory(RECORDS_ROOT)
    collector = CheckCollector()

    canonical_dir = RECORDS_ROOT / "canonical"
    canonical_scenario = build_canonical_scenario(DEFAULT_SEED)
    canonical_sink = CollectingSink()
    canonical_kernel = run_kernel(canonical_scenario, 16, canonical_sink)
    write_run_records(canonical_dir, canonical_scenario, canonical_kernel, {
        "verification_role": "canonical_four_landing_points",
    })
    check_classification(canonical_scenario, canonical_kernel, collector, "canonical")
    check_cancellation_accounting(
        canonical_scenario, canonical_kernel, collector, "canonical", canonical_sink
    )
    check_curve_from_disk(canonical_dir, collector, "canonical")
    check_required_records(canonical_dir, collector, "canonical")

    capacity_dir = RECORDS_ROOT / "capacity"
    capacity_scenario = build_capacity_scenario(CAPACITY_SEED, max_slots=8, call_count=48)
    capacity_kernel = run_kernel(capacity_scenario, 8)
    write_run_records(capacity_dir, capacity_scenario, capacity_kernel, {
        "verification_role": "capacity_slot_wave",
    })
    check_classification(capacity_scenario, capacity_kernel, collector, "capacity")
    check_cancellation_accounting(capacity_scenario, capacity_kernel, collector, "capacity")
    check_capacity_order_and_timing(capacity_scenario, capacity_kernel, collector)
    check_curve_from_disk(capacity_dir, collector, "capacity")
    check_required_records(capacity_dir, collector, "capacity")

    check_determinism(collector)
    check_pause_resume(collector)
    benchmark_metrics = run_benchmark_check(collector)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "project_root": str(PROJECT_ROOT),
        "seed": DEFAULT_SEED,
        "capacity_seed": CAPACITY_SEED,
        "summary": {
            "total": len(collector.checks),
            "passed": collector.passed_count,
            "failed": collector.failed_count,
        },
        "checks": collector.checks,
        "benchmark": benchmark_metrics,
        "artifact_directories": {
            "canonical": str(canonical_dir),
            "capacity": str(capacity_dir),
            "determinism": str(RECORDS_ROOT / "determinism"),
            "benchmark": str(BENCHMARK_PATH),
        },
    }
    write_json(RECORDS_ROOT / "verification_report.json", report)
    write_markdown_report(report, PROJECT_ROOT / "VERIFICATION_REPORT.md")
    return report


def main() -> int:
    report = run_verification()
    print(
        f"Verification: {report['summary']['passed']}/{report['summary']['total']} checks passed, "
        f"{report['summary']['failed']} failed"
    )
    for check in report["checks"]:
        if not check["passed"]:
            print("FAILED:", check["name"])
            print(json.dumps(check["details"], ensure_ascii=False, indent=2)[:6000])
    print(f"Report: {PROJECT_ROOT / 'VERIFICATION_REPORT.md'}")
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
