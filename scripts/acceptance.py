#!/usr/bin/env python3
"""End-to-end acceptance checks for the Puppet Archive delivery."""

from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import statistics
import subprocess
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def log(message: str) -> None:
    print(f"[acceptance] {message}", flush=True)


def run(cmd: list[str], *, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=check)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def decode_cli(exe: Path, archive: Path, output: Path, *, field_mode: str = "full",
               summary: Path | None = None, rejections: Path | None = None,
               extra: list[str] | None = None,
               measure_rss: bool = False) -> tuple[float, int | None, str]:
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(exe), "decode", str(archive), "--output", str(output),
           "--field-mode", field_mode]
    if summary is not None:
        summary.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--summary", str(summary)]
    if rejections is not None:
        rejections.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--rejections", str(rejections)]
    if extra:
        cmd += extra

    time_output: Path | None = None
    if measure_rss and shutil.which("/usr/bin/time"):
        time_output = output.with_suffix(output.suffix + ".time")
        cmd = ["/usr/bin/time", "-v", "-o", str(time_output)] + cmd

    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    elapsed = time.perf_counter() - started
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({proc.returncode}): {' '.join(cmd)}\n{proc.stderr}")

    rss_kb: int | None = None
    if time_output is not None and time_output.exists():
        for line in time_output.read_text(errors="replace").splitlines():
            if "Maximum resident set size (kbytes):" in line:
                rss_kb = int(line.split(":", 1)[1].strip())
                break
    return elapsed, rss_kb, proc.stderr


def decode_events(path: Path) -> tuple[dict[int, dict[str, Any]], list[dict[str, Any]]]:
    members: dict[int, dict[str, Any]] = {}
    archive_errors: list[dict[str, Any]] = []
    for event in load_jsonl(path):
        if event.get("type") == "archive_error":
            archive_errors.append(event)
        else:
            members[int(event["ordinal"])] = event
    return members, archive_errors


def extract_semantics(member: dict[str, Any]) -> dict[str, Any]:
    actual: dict[str, Any] = {}
    for field in member.get("fields", []):
        name = field.get("name")
        if name == "cue_name":
            actual["cue_name"] = field.get("value")
        elif name == "string_lengths_mm":
            actual["string_lengths_mm"] = list(field.get("value", []))
        elif name == "cue_offsets_ms":
            actual["cue_offsets_ms"] = list(field.get("value", []))
        elif name == "calibration_wave":
            actual["calibration_length"] = field.get("length")
            actual["calibration_crc32"] = field.get("crc32")
            if "value_hex" in field:
                actual["calibration_hex"] = field["value_hex"]
        elif name == "joints":
            joints = []
            for joint in field.get("value", []):
                parameters = {item.get("name"): item.get("value", []) for item in joint.get("parameters", [])}
                joints.append({
                    "name": joint.get("name"),
                    "angle_deci_deg": parameters.get("angle_deci_deg", [None])[0],
                    "tension_percent": parameters.get("tension_percent", [None])[0],
                    "phase_deci_deg": parameters.get("phase_deci_deg", [None])[0],
                })
            actual["joints"] = joints
    return actual


def compare_location(expected: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    actual_location = actual.get("location", {})
    for key, expected_value in expected.items():
        if expected_value is None:
            continue
        actual_value = actual_location.get(key)
        if actual_value != expected_value:
            problems.append(f"location.{key}: expected {expected_value!r}, got {actual_value!r}")
    return problems


def compare_member(truth: dict[str, Any], actual: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    ordinal = truth["ordinal"]
    expected_verdict = truth["expected_verdict"]
    if actual.get("verdict") != expected_verdict:
        problems.append(
            f"ordinal {ordinal} verdict: expected {expected_verdict}, got {actual.get('verdict')} "
            f"({actual.get('error_code')} {actual.get('reason')})")
        return problems

    if expected_verdict in {"ok", "ok_overlap"}:
        expected_semantics = truth.get("expected") or {}
        actual_semantics = extract_semantics(actual)
        for key, expected_value in expected_semantics.items():
            if key == "calibration_hex" and "calibration_hex" not in actual_semantics:
                continue
            if actual_semantics.get(key) != expected_value:
                if key == "calibration_hex":
                    problems.append(f"ordinal {ordinal} calibration_hex mismatch")
                else:
                    problems.append(
                        f"ordinal {ordinal} field {key}: expected {expected_value!r}, "
                        f"got {actual_semantics.get(key)!r}")

        actual_top_blocks = [block for block in actual.get("blocks", []) if block.get("depth", 0) == 0]
        for expected_block in truth.get("blocks", []):
            matches = [block for block in actual_top_blocks
                       if block.get("block_index") == expected_block["block_index"]]
            if len(matches) != 1:
                problems.append(f"ordinal {ordinal} block {expected_block['block_index']} count {len(matches)}")
                continue
            block = matches[0]
            for key in ("offset", "payload_length", "declared_decoded_length"):
                if key in expected_block and block.get(key) != expected_block[key]:
                    problems.append(
                        f"ordinal {ordinal} block {expected_block['block_index']} {key}: "
                        f"expected {expected_block[key]}, got {block.get(key)}")
            if expected_verdict == "ok" and block.get("actual_decoded_length") != expected_block.get(
                    "declared_decoded_length"):
                problems.append(f"ordinal {ordinal} block {expected_block['block_index']} decoded length mismatch")
            expected_updates = len(expected_block.get("dictionary_updates", []))
            if expected_updates and block.get("update_count") != expected_updates:
                problems.append(
                    f"ordinal {ordinal} block {expected_block['block_index']} update_count: "
                    f"expected {expected_updates}, got {block.get('update_count')}")
            expected_references = expected_block.get("references")
            if expected_references is not None and block.get("references") != expected_references:
                problems.append(
                    f"ordinal {ordinal} block {expected_block['block_index']} dictionary references mismatch: "
                    f"expected {len(expected_references)} refs, got {len(block.get('references', []))}")

    if truth.get("cycles"):
        if actual.get("cycles") != truth["cycles"]:
            problems.append(f"ordinal {ordinal} cycle list mismatch")
            if len(actual.get("cycles", [])) != len(truth["cycles"]):
                problems.append(
                    f"ordinal {ordinal} cycle count expected {len(truth['cycles'])}, "
                    f"got {len(actual.get('cycles', []))}")

    if truth.get("overlaps"):
        if actual.get("overlaps") != truth["overlaps"]:
            problems.append(f"ordinal {ordinal} overlap list mismatch")

    expected_error = truth.get("expected_error")
    if expected_error:
        if actual.get("error_code") != expected_error["code"]:
            problems.append(
                f"ordinal {ordinal} error code: expected {expected_error['code']}, "
                f"got {actual.get('error_code')}")
        if "location" in expected_error:
            problems.extend(f"ordinal {ordinal} {item}"
                            for item in compare_location(expected_error["location"], actual))
    return problems


def compare_truth_file(truth_path: Path, decoded_path: Path) -> dict[str, Any]:
    truth_rows = load_jsonl(truth_path)
    members, archive_errors = decode_events(decoded_path)
    problems: list[str] = []
    for truth in truth_rows:
        actual = members.get(int(truth["ordinal"]))
        if actual is None:
            problems.append(f"missing decoded member ordinal {truth['ordinal']} ({truth.get('member_id')})")
            continue
        problems.extend(compare_member(truth, actual))
    missing_ordinals = sorted(set(members) - {int(row["ordinal"]) for row in truth_rows})
    if missing_ordinals:
        problems.append(f"decoded ordinals absent from truth: {missing_ordinals[:20]}")
    return {
        "truth_members": len(truth_rows),
        "decoded_members": len(members),
        "archive_errors": archive_errors,
        "mismatch_count": len(problems),
        "mismatches": problems[:50],
        "passed": not problems,
    }


def canonical_member(event: dict[str, Any]) -> str:
    canonical = deepcopy(event)
    for key in ("decode_time_ms", "decode_time_ns", "member_start_archive_offset"):
        canonical.pop(key, None)
    if isinstance(canonical.get("location"), dict):
        canonical["location"].pop("archive_offset", None)
    return json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def check_batching(exe: Path, cases_archive: Path, work_dir: Path) -> dict[str, Any]:
    whole_path = work_dir / "whole_cases.jsonl"
    whole_summary = work_dir / "whole_cases_summary.json"
    decode_cli(exe, cases_archive, whole_path, field_mode="full", summary=whole_summary)
    whole_members, _ = decode_events(whole_path)
    whole_canonical = {ordinal: canonical_member(event) for ordinal, event in whole_members.items()}

    results: dict[str, Any] = {"batch_sizes": {}, "passed": True, "problems": []}
    for batch_size in (1, 3, 7):
        batch_root = work_dir / f"batches_{batch_size}"
        if batch_root.exists():
            shutil.rmtree(batch_root)
        run([str(exe), "split", str(cases_archive), str(batch_root), "--batch-size", str(batch_size)])
        batch_files = sorted(batch_root.glob("batch_*.paf"))
        aggregated: dict[int, dict[str, Any]] = {}
        batch_info = []
        for batch_file in batch_files:
            decoded = batch_root / "decoded" / (batch_file.stem + ".jsonl")
            summary = batch_root / "summaries" / (batch_file.stem + ".json")
            decode_cli(exe, batch_file, decoded, field_mode="full", summary=summary)
            members, archive_errors = decode_events(decoded)
            if archive_errors:
                results["problems"].append(f"batch {batch_file.name} produced archive error {archive_errors}")
            batch_info.append({"file": batch_file.name, "members": len(members)})
            for ordinal, event in members.items():
                if ordinal in aggregated:
                    results["problems"].append(f"duplicate ordinal {ordinal} in batch size {batch_size}")
                aggregated[ordinal] = event

        if set(aggregated) != set(whole_members):
            results["problems"].append(
                f"batch size {batch_size} ordinal set mismatch: missing="
                f"{sorted(set(whole_members) - set(aggregated))} extra="
                f"{sorted(set(aggregated) - set(whole_members))}")
        for ordinal, whole_canon in whole_canonical.items():
            if ordinal in aggregated and canonical_member(aggregated[ordinal]) != whole_canon:
                results["problems"].append(
                    f"batch size {batch_size} ordinal {ordinal} canonical record differs")
        results["batch_sizes"][str(batch_size)] = {"files": batch_info, "member_total": len(aggregated)}

    results["passed"] = not results["problems"]
    return results


def check_mutations(exe: Path, corpus: Path, work_dir: Path) -> dict[str, Any]:
    manifest_path = corpus / "mutation_truth.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutation_dir = work_dir / "mutations"
    mutation_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    distinct_codes: set[str] = set()
    problems: list[str] = []

    for case in manifest["cases"]:
        archive = corpus / case["file"]
        output = mutation_dir / (Path(case["file"]).stem + ".jsonl")
        decode_cli(exe, archive, output, field_mode="full")
        members, archive_errors = decode_events(output)
        expected_code = case["expected_code"]
        actual_code: str | None = None
        actual_location: dict[str, Any] = {}
        if case["scope"] == "archive":
            if not archive_errors:
                problems.append(f"{case['file']}: expected archive error {expected_code}, got none")
            else:
                event = archive_errors[0]
                actual_code = event.get("error_code")
                actual_location = event.get("location", {})
        else:
            ordinal = int(case["ordinal"])
            event = members.get(ordinal)
            if event is None:
                if len(members) == 1:
                    event = next(iter(members.values()))
                else:
                    problems.append(f"{case['file']}: missing member ordinal {ordinal}")
                    continue
            actual_code = event.get("error_code")
            actual_location = event.get("location", {})
            if not event.get("repro_hex"):
                problems.append(f"{case['file']}: missing minimal repro fragment")

        distinct_codes.add(expected_code)
        if actual_code != expected_code:
            problems.append(f"{case['file']}: code expected {expected_code}, got {actual_code}")
        for key, expected_value in case.get("location", {}).items():
            if expected_value is None:
                continue
            actual_value = actual_location.get(key)
            if actual_value != expected_value:
                problems.append(
                    f"{case['file']}: location.{key} expected {expected_value!r}, got {actual_value!r}")
        rows.append({"file": case["file"], "expected": expected_code, "actual": actual_code,
                     "passed": actual_code == expected_code})

    required = {
        "E_CHECKSUM_MISMATCH", "E_VARINT_TRUNCATED", "E_LENGTH_MISMATCH",
        "E_BAD_ARCHIVE_MAGIC", "E_END_MARKER_MISSING", "E_FIELD_TRUNCATED",
        "E_BAD_MEMBER_MAGIC",
    }
    missing_codes = required - distinct_codes
    if missing_codes:
        problems.append(f"missing required mutation classes: {sorted(missing_codes)}")
    return {"cases": rows, "distinct_codes": sorted(distinct_codes),
            "mismatch_count": len(problems), "problems": problems, "passed": not problems}


def check_cases(exe: Path, corpus: Path, work_dir: Path) -> dict[str, Any]:
    archive = corpus / "cases.paf"
    truth = corpus / "cases_truth.jsonl"
    output = work_dir / "cases_decoded.jsonl"
    summary = work_dir / "cases_summary.json"
    rejections = work_dir / "cases_rejections.jsonl"
    elapsed, rss_kb, _ = decode_cli(exe, archive, output, field_mode="full",
                                    summary=summary, rejections=rejections, measure_rss=True)
    comparison = compare_truth_file(truth, output)
    members, _ = decode_events(output)
    truth_rows = load_jsonl(truth)
    cycle_misses = []
    overlap_false_cycles = []
    cycle_max_ns = 0
    budget_problems = []
    for truth_row in truth_rows:
        actual = members.get(int(truth_row["ordinal"]), {})
        if truth_row.get("cycles"):
            cycle_max_ns = max(cycle_max_ns, int(actual.get("decode_time_ns", 0)))
            if actual.get("error_code") != "E_DICTIONARY_CYCLE" or not actual.get("cycles"):
                cycle_misses.append(truth_row["ordinal"])
        if truth_row["kind"] == "overlap_safe" and actual.get("error_code") == "E_DICTIONARY_CYCLE":
            overlap_false_cycles.append(truth_row["ordinal"])
        if truth_row.get("expected_verdict") == "ok" or truth_row.get("expected_verdict") == "ok_overlap":
            declared = int(actual.get("declared_uncompressed_size", 0))
            expansion = int(actual.get("expansion_bytes", 0))
            if expansion > declared * 105 // 100:
                budget_problems.append(
                    f"ordinal {truth_row['ordinal']}: expansion {expansion} > budget {declared * 105 // 100}")
    rejection_lines = load_jsonl(rejections) if rejections.exists() else []
    return {
        "comparison": comparison,
        "elapsed_seconds": elapsed,
        "peak_rss_kb": rss_kb,
        "cycle_misses": cycle_misses,
        "overlap_false_cycles": overlap_false_cycles,
        "cycle_max_decode_ms": cycle_max_ns / 1_000_000,
        "budget_problems": budget_problems,
        "rejection_records": len(rejection_lines),
        "passed": comparison["passed"] and not cycle_misses and not overlap_false_cycles
                  and not budget_problems and cycle_max_ns <= 2_000_000_000,
    }


def check_large(exe: Path, corpus: Path, work_dir: Path) -> dict[str, Any] | None:
    mixed = corpus / "mixed_200mb.paf"
    normal = corpus / "normal_200mb.paf"
    truth = corpus / "mixed_truth.jsonl"
    manifest_path = corpus / "corpus_manifest.json"
    if not mixed.exists() or not normal.exists() or not truth.exists():
        return None
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    mixed_digest = work_dir / "mixed_digest.jsonl"
    normal_digest = work_dir / "normal_digest.jsonl"
    mixed_summary = work_dir / "mixed_summary.json"
    normal_summary = work_dir / "normal_summary.json"

    mixed_times = []
    normal_times = []
    mixed_rss = None
    normal_rss = None
    for iteration in range(3):
        elapsed, rss, _ = decode_cli(exe, mixed, mixed_digest, field_mode="digest",
                                     summary=mixed_summary if iteration == 0 else None,
                                     measure_rss=(iteration == 0))
        mixed_times.append(elapsed)
        if rss is not None:
            mixed_rss = rss
        elapsed, rss, _ = decode_cli(exe, normal, normal_digest, field_mode="digest",
                                     summary=normal_summary if iteration == 0 else None,
                                     measure_rss=(iteration == 0))
        normal_times.append(elapsed)
        if rss is not None:
            normal_rss = rss

    mixed_full = work_dir / "mixed_full.jsonl"
    full_elapsed, full_rss, _ = decode_cli(exe, mixed, mixed_full, field_mode="full",
                                           summary=work_dir / "mixed_full_summary.json",
                                           measure_rss=True)
    field_comparison = compare_truth_file(truth, mixed_full)
    members, _ = decode_events(mixed_full)

    cycle_max_ns = 0
    budget_violations = []
    cycle_count = 0
    overlap_count = 0
    rejected_count = 0
    for event in members.values():
        if event.get("cycles"):
            cycle_count += 1
            cycle_max_ns = max(cycle_max_ns, int(event.get("decode_time_ns", 0)))
        if event.get("overlaps"):
            overlap_count += 1
        if event.get("error_code"):
            rejected_count += 1
        if not event.get("error_code"):
            declared = int(event.get("declared_uncompressed_size", 0))
            expansion = int(event.get("expansion_bytes", 0))
            if expansion > declared * 105 // 100:
                budget_violations.append(event["ordinal"])

    deep_batch = corpus / "deep_batch.paf"
    deep_rss = None
    deep_elapsed = None
    if deep_batch.exists():
        deep_output = work_dir / "deep_batch.jsonl"
        deep_elapsed, deep_rss, _ = decode_cli(exe, deep_batch, deep_output,
                                               field_mode="none", measure_rss=True)

    mixed_median = statistics.median(mixed_times)
    normal_median = statistics.median(normal_times)
    time_ratio = mixed_median / normal_median if normal_median else 0.0
    max_rss_kb = max(rss for rss in (mixed_rss, normal_rss, full_rss, deep_rss) if rss)
    size_ok = mixed.stat().st_size >= 200_000_000 and normal.stat().st_size >= 200_000_000
    malformed_ratio = float(manifest.get("malformed_ratio", 0.0))
    passed = (field_comparison["passed"] and time_ratio <= 1.8 and size_ok
              and max_rss_kb <= 256 * 1024 and cycle_max_ns <= 2_000_000_000
              and not budget_violations and 0.12 <= malformed_ratio <= 0.18)
    return {
        "manifest": manifest,
        "mixed_bytes": mixed.stat().st_size,
        "normal_bytes": normal.stat().st_size,
        "size_ok_200mb": size_ok,
        "malformed_ratio": malformed_ratio,
        "mixed_times_seconds": mixed_times,
        "normal_times_seconds": normal_times,
        "mixed_median_seconds": mixed_median,
        "normal_median_seconds": normal_median,
        "time_ratio": time_ratio,
        "time_ratio_ok": time_ratio <= 1.8,
        "peak_rss_kb": max_rss_kb,
        "peak_rss_mib": max_rss_kb / 1024 if max_rss_kb else None,
        "memory_ok_256mib": max_rss_kb <= 256 * 1024,
        "full_field_comparison": field_comparison,
        "cycle_members": cycle_count,
        "overlap_members": overlap_count,
        "rejected_members": rejected_count,
        "cycle_max_decode_ms": cycle_max_ns / 1_000_000,
        "budget_violations": budget_violations[:20],
        "deep_batch": {"exists": deep_batch.exists(), "elapsed_seconds": deep_elapsed,
                       "peak_rss_kb": deep_rss},
        "passed": passed,
    }


def write_markdown_report(report: dict[str, Any], path: Path) -> None:
    lines = ["# Puppet Archive 验收报告", ""]
    lines.append(f"总体结论：{'PASS' if report['overall_pass'] else 'FAIL'}")
    lines.append("")
    cases = report["checks"]["cases"]
    lines.append("## 小型全类别语料")
    lines.append(f"- 字段/真值比对：{cases['comparison']['truth_members']} 成员，"
                 f"差异 {cases['comparison']['mismatch_count']}")
    lines.append(f"- 循环漏判：{len(cases['cycle_misses'])}；重叠误判循环：{len(cases['overlap_false_cycles'])}")
    lines.append(f"- 循环最大成员解码：{cases['cycle_max_decode_ms']:.3f} ms")
    lines.append(f"- 预算违规：{len(cases['budget_problems'])}；拒绝记录回读：{cases['rejection_records']} 条")
    lines.append(f"- 进程峰值 RSS：{cases['peak_rss_kb'] / 1024:.1f} MiB")
    mutations = report["checks"]["mutations"]
    lines.append(f"- 变异分类：{len(mutations['cases'])} 个用例，错误码 "
                 f"{', '.join(mutations['distinct_codes'])}")
    batching = report["checks"]["batching"]
    lines.append(f"- 切分一致性：{'PASS' if batching['passed'] else 'FAIL'}，批次 "
                 f"{', '.join(batching['batch_sizes'])}")
    large = report["checks"].get("large")
    if large:
        lines.append("")
        lines.append("## 200MB 混合归档")
        lines.append(f"- 混合归档：{large['mixed_bytes'] / 1e6:.1f} MB；全正常对照："
                     f"{large['normal_bytes'] / 1e6:.1f} MB；畸形比例：{large['malformed_ratio']:.3f}")
        lines.append(f"- 全量字段比对差异：{large['full_field_comparison']['mismatch_count']}")
        lines.append(f"- 中位耗时：混合 {large['mixed_median_seconds']:.3f}s / 正常 "
                     f"{large['normal_median_seconds']:.3f}s；比值 {large['time_ratio']:.3f} "
                     f"(<=1.8)")
        lines.append(f"- 峰值 RSS：{large['peak_rss_mib']:.1f} MiB (<=256 MiB)")
        lines.append(f"- 循环成员 {large['cycle_members']}，重叠安全 {large['overlap_members']}，"
                     f"拒绝 {large['rejected_members']}")
        if large.get("deep_batch", {}).get("exists"):
            deep = large["deep_batch"]
            lines.append(f"- 深层嵌套批次：{deep['elapsed_seconds']:.3f}s，"
                         f"RSS {deep['peak_rss_kb'] / 1024:.1f} MiB")
    if not report["overall_pass"]:
        lines.append("")
        lines.append("## 问题")
        for name, check in report["checks"].items():
            if isinstance(check, dict) and check.get("problems"):
                lines.append(f"### {name}")
                lines.extend(f"- {problem}" for problem in check["problems"][:30])
            if isinstance(check, dict) and isinstance(check.get("comparison"), dict) and not check["comparison"]["passed"]:
                lines.append(f"### {name} field mismatches")
                lines.extend(f"- {problem}" for problem in check["comparison"]["mismatches"][:30])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", default="build")
    parser.add_argument("--corpus", default="corpus")
    parser.add_argument("--work-dir", default="build/acceptance")
    parser.add_argument("--report", default="reports/acceptance_report.json")
    parser.add_argument("--skip-large", action="store_true")
    args = parser.parse_args()

    exe = ROOT / args.build_dir / "puppet_cli"
    corpus = ROOT / args.corpus
    work_dir = ROOT / args.work_dir
    report_path = ROOT / args.report
    work_dir.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    if not exe.exists():
        raise SystemExit(f"missing {exe}; run cmake --build {args.build_dir}")

    log("checking curated corpus and exact field truth")
    cases = check_cases(exe, corpus, work_dir)
    log(f"cases passed={cases['passed']} mismatches={cases['comparison']['mismatch_count']}")

    log("checking distinguished mutation classes")
    mutations = check_mutations(exe, corpus, work_dir)
    log(f"mutations passed={mutations['passed']} codes={len(mutations['distinct_codes'])}")

    log("checking whole-vs-split canonical consistency")
    batching = check_batching(exe, corpus / "cases.paf", work_dir)
    log(f"batching passed={batching['passed']}")

    large = None if args.skip_large else check_large(exe, corpus, work_dir)
    if large:
        log(f"large passed={large['passed']} ratio={large['time_ratio']:.3f} "
            f"rss={large['peak_rss_mib']:.1f}MiB field_mismatches="
            f"{large['full_field_comparison']['mismatch_count']}")

    overall = bool(cases["passed"] and mutations["passed"] and batching["passed"]
                   and (large is None or large["passed"]))
    report = {
        "overall_pass": overall,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "checks": {"cases": cases, "mutations": mutations, "batching": batching, "large": large},
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    markdown_path = report_path.with_suffix(".md")
    write_markdown_report(report, markdown_path)
    log(f"wrote {report_path} and {markdown_path}")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
