#!/usr/bin/env python3
"""Verify replay outputs against independent references and aggregate report."""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_SCHEMES = ["byte", "half_tag", "utf8_mid", "burst"]
ALL_SCHEMES = REQUIRED_SCHEMES + ["regular"]
SCALES = ["min", "small", "medium", "bench", "max"]


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def first_diff(expected: Any, actual: Any, path: str = "$") -> dict[str, Any] | None:
    if type(expected) is not type(actual):
        return {"path": path, "expected": expected, "actual": actual,
                "reason": "value type differs"}
    if isinstance(expected, dict):
        expected_keys = list(expected.keys())
        actual_keys = set(actual.keys())
        for key in expected_keys:
            if key not in actual:
                return {"path": f"{path}.{key}", "expected": expected[key],
                        "actual": None, "reason": "missing field"}
            diff = first_diff(expected[key], actual[key], f"{path}.{key}")
            if diff:
                return diff
        for key in actual.keys():
            if key not in expected:
                return {"path": f"{path}.{key}", "expected": None,
                        "actual": actual[key], "reason": "unexpected field"}
        return None
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return {"path": path, "expected_length": len(expected),
                    "actual_length": len(actual),
                    "expected": expected[:3], "actual": actual[:3],
                    "reason": "list length differs"}
        for index, (expected_item, actual_item) in enumerate(zip(expected, actual)):
            diff = first_diff(expected_item, actual_item, f"{path}[{index}]")
            if diff:
                return diff
        return None
    if expected != actual:
        return {"path": path, "expected": expected, "actual": actual,
                "reason": "scalar value differs"}
    return None


def facility_comparison(reference: dict[str, Any], kernel: dict[str, Any]) -> dict[str, Any]:
    ref_candidates = {item["id"]: item for item in reference["candidates"]}
    kernel_candidates = {item["id"]: item for item in kernel["candidates"]}
    ref_ids = [item["id"] for item in reference["candidates"]]
    kernel_ids = [item["id"] for item in kernel["candidates"]]
    missing_ids = sorted(set(ref_candidates) - set(kernel_candidates))
    extra_ids = sorted(set(kernel_candidates) - set(ref_candidates))
    mismatched_ids = []
    field_diffs = []
    for facility_id in sorted(set(ref_candidates) & set(kernel_candidates)):
        if ref_candidates[facility_id] != kernel_candidates[facility_id]:
            mismatched_ids.append(facility_id)
            diff = first_diff(ref_candidates[facility_id],
                              kernel_candidates[facility_id],
                              f"$.candidates[{ref_ids.index(facility_id)}]")
            if diff:
                field_diffs.append(diff)
    duplicate_inclusion_count = len(kernel_ids) - len(set(kernel_ids))
    difference_facility_count = (
        len(missing_ids) + len(extra_ids) + len(mismatched_ids)
    )
    return {
        "reference_candidate_count": len(ref_ids),
        "kernel_candidate_count": len(kernel_ids),
        "missing_count": len(missing_ids),
        "extra_count": len(extra_ids),
        "field_mismatch_count": len(mismatched_ids),
        "duplicate_inclusion_count": duplicate_inclusion_count,
        "difference_facility_count": difference_facility_count,
        "missing_ids": missing_ids[:20],
        "extra_ids": extra_ids[:20],
        "mismatched_ids": mismatched_ids[:20],
        "first_facility_field_diff": field_diffs[0] if field_diffs else None,
    }


def attribute_diff(root: Path, scale: str, diff: dict[str, Any] | None,
                  kernel: dict[str, Any]) -> dict[str, Any] | None:
    if diff is None:
        return None
    attribution: dict[str, Any] = {"diff_path": diff.get("path")}
    path = diff.get("path", "")
    facility_id = None
    if ".candidates[" in path:
        try:
            index_text = path.split(".candidates[", 1)[1].split("]", 1)[0]
            facility_id = kernel["candidates"][int(index_text)]["id"]
        except (IndexError, ValueError, KeyError):
            facility_id = None
    elif ".facility_ids[" in path:
        try:
            index_text = path.split(".facility_ids[", 1)[1].split("]", 1)[0]
            facility_id = kernel["status_filter_result"]["facility_ids"][int(index_text)]
        except (IndexError, ValueError, KeyError):
            facility_id = None
    if facility_id is not None:
        attribution["facility_id"] = facility_id
        index_path = root / "datasets" / f"{scale}.records.jsonl"
        if index_path.exists():
            for line in index_path.read_text(encoding="utf-8").splitlines():
                record_index = json.loads(line)
                if record_index.get("id") == facility_id:
                    attribution["source_record"] = {
                        "first_offset": record_index["first_offset"],
                        "payload_length": record_index["payload_length"],
                        "field_spans": record_index["fields"],
                    }
                    break
    return attribution


def load_plan_audit(root: Path, scale: str, scheme: str) -> dict[str, Any] | None:
    path = root / "splits" / scale / "split-manifest.json"
    if not path.exists():
        return None
    manifest = load_json(path)
    for entry in manifest.get("schemes", []):
        if entry.get("scheme") == scheme:
            return entry
    return None


def check_generator_ground_truth(root: Path, scale: str,
                                 reference: dict[str, Any]) -> dict[str, Any]:
    path = root / "references" / f"{scale}.generator-ground-truth.json"
    if not path.exists():
        return {"checked": False}
    ground_truth = load_json(path)
    checks = {
        "checked": True,
        "unique_count_match": ground_truth["counts"]["unique_facilities"]
        == reference["counts"]["unique_facilities"],
        "candidate_ids_match": ground_truth["candidate_ids"]
        == reference["status_filter_result"]["facility_ids"],
        "district_stats_match": ground_truth["district_stats"]
        == reference["district_stats"],
        "status_counts_match": ground_truth["status_counts"]
        == reference["status_counts"],
    }
    checks["pass"] = all(value for key, value in checks.items()
                         if key.endswith("match"))
    return checks


def gather_cases(root: Path, reports: Path) -> tuple[list[dict[str, Any]], list[str]]:
    cases = []
    errors = []
    for scale in SCALES:
        reference_path = root / "references" / f"{scale}.reference.json"
        if not reference_path.exists():
            errors.append(f"missing reference {reference_path}")
            continue
        reference = load_json(reference_path)
        dataset_manifest_path = root / "datasets" / "manifest.json"
        dataset_manifest = load_json(dataset_manifest_path) if dataset_manifest_path.exists() else {"scales": []}
        dataset_info = next((item for item in dataset_manifest["scales"]
                             if item["name"] == scale), {})

        for scheme in ALL_SCHEMES:
            kernel_path = reports / "results" / f"{scale}.{scheme}.kernel.json"
            metrics_path = reports / "metrics" / f"{scale}.{scheme}.json"
            if not kernel_path.exists():
                errors.append(f"missing kernel result {kernel_path}")
                continue
            kernel = load_json(kernel_path)
            diff = first_diff(reference, kernel)
            facility = facility_comparison(reference, kernel)
            metrics = load_json(metrics_path) if metrics_path.exists() else None
            plan_entry = load_plan_audit(root, scale, scheme)
            gt_check = check_generator_ground_truth(root, scale, reference)

            duplicate_count_ok = (
                kernel["counts"]["duplicate_records"]
                == dataset_info.get("duplicate_events", kernel["counts"]["duplicate_records"])
                and kernel["counts"]["physical_records"]
                == dataset_info.get("physical_records", kernel["counts"]["physical_records"])
            )
            case_pass = (
                diff is None
                and facility["difference_facility_count"] == 0
                and facility["duplicate_inclusion_count"] == 0
                and facility["missing_count"] == 0
                and duplicate_count_ok
                and gt_check.get("pass", True)
            )
            cases.append({
                "scale": scale,
                "scheme": scheme,
                "pass": case_pass,
                "matching": diff is None,
                "first_diff": diff,
                "attribution": attribute_diff(root, scale, diff, kernel),
                "facility_comparison": facility,
                "counts": kernel["counts"],
                "duplicate_count_alignment": duplicate_count_ok,
                "generator_ground_truth": gt_check,
                "plan": plan_entry,
                "metrics": metrics,
            })
    return cases, errors


def percentile_from_metrics(metrics: dict[str, Any] | None, key: str) -> int | None:
    if not metrics:
        return None
    return metrics.get("call_latency_ns", {}).get(key)


def build_markdown(report: dict[str, Any], reports_dir: Path) -> str:
    lines = []
    lines.append("# 设施快照原生内核可重放验收报告")
    lines.append("")
    lines.append(f"- 生成时间(UTC): `{report['generated_at_utc']}`")
    lines.append(f"- 固定种子: `{report['seed']}`")
    lines.append(f"- 总体结论: **{'PASS' if report['pass'] else 'FAIL'}**")
    env = report.get("environment", {})
    if env:
        lines.append(f"- 工具链: `{env.get('cxx', 'unknown')}`; CMake `{env.get('cmake', 'unknown')}`; Python `{env.get('python', 'unknown')}`")
    lines.append("")
    lines.append("## 门槛总览")
    lines.append("")
    lines.append("| 项目 | 结果 | 门槛/记录 |")
    lines.append("| --- | ---: | --- |")
    gates = report["gates"]
    gate_labels = {
        "consistency": "四类切分逐字段一致",
        "throughput_byte": "逐字节吞吐",
        "throughput_regular": "常规分块吞吐",
        "latency_external": "外部五万次调用尾时延",
        "latency_thread": "POSIX 线程驱动尾时延",
        "crosstalk": "调用顺序交换/状态串扰",
        "memory_peak": "最大规模峰值 RSS",
        "memory_growth": "最小到最大 RSS 增长",
    }
    for key, label in gate_labels.items():
        gate = gates[key]
        status = "✅ PASS" if gate.get("pass") else "❌ FAIL"
        detail = gate.get("detail", "")
        lines.append(f"| {label} | {status} | {detail} |")
    lines.append("")

    lines.append("## 一致性与去重")
    lines.append("")
    lines.append("| 规模 | 方案 | 一致 | 差异设施 | 漏计 | 多计 | 重复计入 | 物理条目 | 唯一设施 | 已识别重发 | 首个差异 |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for case in report["cases"]:
        facility = case["facility_comparison"]
        counts = case["counts"]
        first = "无" if case["first_diff"] is None else json.dumps(case["first_diff"], ensure_ascii=False)[:120]
        lines.append(
            f"| {case['scale']} | {case['scheme']} | {'是' if case['matching'] else '否'} | "
            f"{facility['difference_facility_count']} | {facility['missing_count']} | "
            f"{facility['extra_count']} | {facility['duplicate_inclusion_count']} | "
            f"{counts['physical_records']} | {counts['unique_facilities']} | "
            f"{counts['duplicate_records']} | {first} |"
        )
    lines.append("")

    lines.append("## 吞吐与单次调用时延")
    lines.append("")
    lines.append("| 规模 | 方案 | 字节 | 块数 | 投喂中位 MB/s | 投喂最低 MB/s | 含结果端到端 MB/s | p95(ns) | 最大(ns) | 峰值 RSS KiB |")
    lines.append("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for case in report["cases"]:
        metrics = case.get("metrics") or {}
        throughput = metrics.get("throughput", {})
        feed_throughput = metrics.get("feed_throughput", {})
        latency = metrics.get("call_latency_ns", {})
        memory = metrics.get("memory_kb", {})
        lines.append(
            f"| {case['scale']} | {case['scheme']} | {case['counts']['bytes_processed']} | "
            f"{metrics.get('chunk_count', '')} | {feed_throughput.get('throughput_mbps', '')} | "
            f"{feed_throughput.get('min_mbps', '')} | {throughput.get('throughput_mbps', '')} | "
            f"{latency.get('p95', '')} | "
            f"{latency.get('max', '')} | {memory.get('peak_rss', '')} |"
        )
    lines.append("")
    pair = report.get("throughput_pair")
    if pair:
        lines.append("### 同一输入同进程双场景测量")
        lines.append("")
        lines.append(f"- 输入: `{pair['scale']}` / `{pair['input_bytes']}` bytes")
        byte_latency = pair["byte"]["call_latency_ns"]
        regular_latency = pair["regular"]["call_latency_ns"]
        lines.append(f"- 逐字节投喂: `{pair['byte']['feed_throughput_mbps']}` MB/s "
                     f"(含 JSON 收尾端到端 `{pair['byte']['end_to_end_throughput_mbps']}`), "
                     f"p95 `{byte_latency.get('p95_ns', byte_latency.get('p95'))}` ns, "
                     f"max `{byte_latency.get('max_ns', byte_latency.get('max'))}` ns")
        lines.append(f"- 常规 64KiB 投喂: `{pair['regular']['feed_throughput_mbps']}` MB/s "
                     f"(含 JSON 收尾端到端 `{pair['regular']['end_to_end_throughput_mbps']}`), "
                     f"p95 `{regular_latency.get('p95_ns', regular_latency.get('p95'))}` ns, "
                     f"max `{regular_latency.get('max_ns', regular_latency.get('max'))}` ns")
        lines.append("")

    external = report.get("external_calls")
    if external:
        hf = external["high_frequency"]
        tail = hf["tail"]
        lines.append("## 外部高频调用与顺序隔离")
        lines.append("")
        lines.append(f"- ctypes 外部进程调用数: `{hf['calls']}`；p95 `{hf['latency_ns']['p95']}` ns；"
                     f"p99 `{hf['latency_ns']['p99']}` ns；max `{hf['latency_ns']['max']}` ns")
        lines.append(f"- 尾时延窗口: 首窗 p95 `{tail['first_window_p95_ns']}` ns，"
                     f"末窗 p95 `{tail['last_window_p95_ns']}` ns，"
                     f"斜率 `{tail['p95_window_slope_ns_per_window']}`，"
                     f"比值 `{tail['last_to_first_p95_ratio']}`")
        cross = external["crosstalk"]
        lines.append(f"- A/B 顺序交换检查: 独立调用 `{cross['standalone_checks']}` 次、"
                     f"顺序调用 `{cross['sequence_checks']}` 次，差异 `{cross['mismatch_count']}`")
        lines.append("")

    thread = report.get("thread_stress")
    if thread:
        lines.append("## POSIX 线程驱动")
        lines.append("")
        lines.append(f"- 线程数 `{thread['threads']}`；成功调用 `{thread['successful_calls']}`；"
                     f"p95 `{thread['latency_ns']['p95']}` ns；max `{thread['latency_ns']['max']}` ns；"
                     f"输出哈希一致 `{thread['all_output_hashes_equal']}`")
        lines.append("")

    lines.append("## 内存")
    lines.append("")
    lines.append("| 规模 | 常规块峰值 RSS KiB |")
    lines.append("| --- | ---: |")
    for scale in SCALES:
        metrics_path = reports_dir / "metrics" / f"{scale}.regular.json"
        if metrics_path.exists():
            metrics = load_json(metrics_path)
            lines.append(f"| {scale} | {metrics['memory_kb']['peak_rss']} |")
    memory_gate = gates["memory_growth"]
    lines.append("")
    lines.append(f"- 最小→最大增长: `{memory_gate.get('growth_kb', 'n/a')}` KiB "
                 f"(门槛 65536 KiB)")
    lines.append(f"- 最大规模所有配置最高峰值: `{gates['memory_peak'].get('max_peak_kb', 'n/a')}` KiB "
                 f"(门槛 262144 KiB)")
    lines.append("")
    lines.append("## 重放方式")
    lines.append("")
    lines.append("```bash")
    lines.append("bash scripts/run_replay.sh")
    lines.append("# 或仅重新汇总已有产物：python3 tools/verify.py")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "generated")
    parser.add_argument("--reports", type=Path, default=ROOT / "reports")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "replay_report.json")
    parser.add_argument("--markdown", type=Path, default=ROOT / "reports" / "REPORT.md")
    args = parser.parse_args()

    cases, errors = gather_cases(args.root, args.reports)
    if errors:
        print("Missing artifacts:", file=__import__("sys").stderr)
        for error in errors:
            print(" -", error, file=__import__("sys").stderr)

    dataset_manifest_path = args.root / "datasets" / "manifest.json"
    seed = 20261209
    if dataset_manifest_path.exists():
        seed = load_json(dataset_manifest_path).get("seed", seed)

    consistency_cases = [case for case in cases if case["scheme"] in REQUIRED_SCHEMES]
    consistency_pass = bool(consistency_cases) and all(case["pass"] for case in consistency_cases)
    all_cases_pass = bool(cases) and all(case["pass"] for case in cases)

    pair_path = args.reports / "throughput_pair.json"
    pair = load_json(pair_path) if pair_path.exists() else None
    byte_mbps = pair["byte"].get("feed_throughput_mbps",
                                 pair["byte"].get("throughput_mbps")) if pair else None
    regular_mbps = pair["regular"].get("feed_throughput_mbps",
                                       pair["regular"].get("throughput_mbps")) if pair else None
    throughput_byte_pass = byte_mbps is not None and byte_mbps >= 30.0
    throughput_regular_pass = regular_mbps is not None and regular_mbps >= 150.0

    external_path = args.reports / "external_calls.json"
    external = load_json(external_path) if external_path.exists() else None
    external_pass = bool(external and external.get("pass"))

    thread_path = args.reports / "thread_stress.json"
    thread = load_json(thread_path) if thread_path.exists() else None
    thread_pass = bool(thread and thread.get("pass"))

    peak_values = []
    max_scale_peaks = []
    for case in cases:
        metrics = case.get("metrics")
        if metrics:
            peak = metrics["memory_kb"]["peak_rss"]
            peak_values.append(peak)
            if case["scale"] == "max":
                max_scale_peaks.append(peak)
    min_regular = None
    max_regular = None
    for scale, target in [("min", "min_regular"), ("max", "max_regular")]:
        path = args.reports / "metrics" / f"{scale}.regular.json"
        if path.exists():
            value = load_json(path)["memory_kb"]["peak_rss"]
            if scale == "min":
                min_regular = value
            else:
                max_regular = value
    growth_kb = None if min_regular is None or max_regular is None else max_regular - min_regular
    memory_peak_pass = bool(max_scale_peaks) and max(max_scale_peaks) <= 262144 and all(
        value <= 262144 for value in peak_values)
    memory_growth_pass = growth_kb is not None and growth_kb <= 65536

    environment = {}
    env_path = args.reports / "environment.json"
    if env_path.exists():
        environment = load_json(env_path)

    gates = {
        "consistency": {
            "pass": consistency_pass and all_cases_pass,
            "detail": f"{len(consistency_cases)} required cases; all schemes={all_cases_pass}",
        },
        "throughput_byte": {
            "pass": throughput_byte_pass,
            "detail": f"{byte_mbps} MB/s >= 30 MB/s" if byte_mbps is not None else "missing pair",
            "value_mbps": byte_mbps,
            "threshold_mbps": 30,
        },
        "throughput_regular": {
            "pass": throughput_regular_pass,
            "detail": f"{regular_mbps} MB/s >= 150 MB/s" if regular_mbps is not None else "missing pair",
            "value_mbps": regular_mbps,
            "threshold_mbps": 150,
        },
        "latency_external": {
            "pass": external_pass,
            "detail": (f"calls={external['high_frequency']['calls']}, "
                       f"p95={external['high_frequency']['latency_ns']['p95']}ns, "
                       f"max={external['high_frequency']['latency_ns']['max']}ns"
                       if external else "missing external report"),
        },
        "latency_thread": {
            "pass": thread_pass,
            "detail": (f"calls={thread['successful_calls']}, "
                       f"p95={thread['latency_ns']['p95']}ns, "
                       f"max={thread['latency_ns']['max']}ns"
                       if thread else "missing thread report"),
        },
        "crosstalk": {
            "pass": bool(external and external["crosstalk"]["pass"]),
            "detail": (f"mismatches={external['crosstalk']['mismatch_count']}"
                       if external else "missing external report"),
        },
        "memory_peak": {
            "pass": memory_peak_pass,
            "detail": f"max_config_peak={max(peak_values) if peak_values else None} KiB <= 262144 KiB",
            "max_peak_kb": max(peak_values) if peak_values else None,
        },
        "memory_growth": {
            "pass": memory_growth_pass,
            "detail": f"min_regular={min_regular} KiB, max_regular={max_regular} KiB, growth={growth_kb} KiB <= 65536 KiB",
            "min_peak_kb": min_regular,
            "max_peak_kb": max_regular,
            "growth_kb": growth_kb,
        },
    }

    report = {
        "schema": "fk-replay-report/1",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seed": seed,
        "environment": environment,
        "gates": gates,
        "pass": all(gate["pass"] for gate in gates.values()) and not errors,
        "cases": cases,
        "throughput_pair": pair,
        "external_calls": external,
        "thread_stress": thread,
        "errors": errors,
        "replay_command": "bash scripts/run_replay.sh",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    args.markdown.write_text(build_markdown(report, args.reports), encoding="utf-8")
    consistency_report = {
        "schema": "fk-consistency-report/1",
        "seed": seed,
        "pass": consistency_pass and all_cases_pass and not errors,
        "required_schemes": REQUIRED_SCHEMES,
        "all_schemes": ALL_SCHEMES,
        "scales": SCALES,
        "errors": errors,
        "cases": [
            {
                "scale": case["scale"],
                "scheme": case["scheme"],
                "pass": case["pass"],
                "matching": case["matching"],
                "first_diff": case["first_diff"],
                "attribution": case["attribution"],
                "facility_comparison": case["facility_comparison"],
                "counts": case["counts"],
                "duplicate_count_alignment": case["duplicate_count_alignment"],
                "generator_ground_truth": case["generator_ground_truth"],
                "plan_audit": case["plan"],
            }
            for case in cases
        ],
    }
    (args.reports / "consistency_report.json").write_text(
        json.dumps(consistency_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"verify: cases={len(cases)} consistency={consistency_pass} "
          f"byte={byte_mbps} regular={regular_mbps} "
          f"memory_growth={growth_kb} pass={report['pass']}")
    if errors:
        print("errors:", errors)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
