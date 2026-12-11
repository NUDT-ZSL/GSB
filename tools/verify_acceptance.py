#!/usr/bin/env python3
"""End-to-end acceptance checks for the NightWatch archive rewriter."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from nwlib import parse_line, parse_spec, trim

MAX_RSS_KIB = 192 * 1024


class Acceptance:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.metrics: dict[str, Any] = {}

    def check(self, name: str, passed: bool, detail: Any) -> None:
        self.checks.append({"name": name, "passed": bool(passed), "detail": detail})

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.checks)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(command: list[str], timeout: int = 360) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        env=os.environ.copy(),
    )
    return {
        "command": command,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def process(
    binary: Path,
    spec: Path,
    source: Path,
    archive: Path,
    summary: Path,
    chunk: int,
    engine: str = "fast",
) -> dict[str, Any]:
    archive.parent.mkdir(parents=True, exist_ok=True)
    summary.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(binary),
        "process",
        "--spec",
        str(spec),
        "--input",
        str(source),
        "--output",
        str(archive),
        "--summary-out",
        str(summary),
        "--chunk-size",
        str(chunk),
        "--engine",
        engine,
        "--quiet",
    ]
    return run(command)


def oracle(
    tools: Path, spec: Path, source: Path, archive: Path, summary: Path
) -> dict[str, Any]:
    archive.parent.mkdir(parents=True, exist_ok=True)
    summary.parent.mkdir(parents=True, exist_ok=True)
    return run(
        [
            sys.executable,
            str(tools / "oracle.py"),
            "--spec",
            str(spec),
            "--input",
            str(source),
            "--expected-out",
            str(archive),
            "--summary-out",
            str(summary),
        ]
    )


def reconcile(
    binary: Path,
    spec: Path,
    expected: Path,
    actual: Path,
    diff: Path,
    summary: Path,
    chunk: int,
) -> dict[str, Any]:
    return run(
        [
            str(binary),
            "reconcile",
            "--spec",
            str(spec),
            "--expected",
            str(expected),
            "--actual",
            str(actual),
            "--diff-out",
            str(diff),
            "--summary-out",
            str(summary),
            "--chunk-size",
            str(chunk),
            "--quiet",
        ]
    )


def validate_rows(path: Path, spec: Any) -> tuple[bool, str, int]:
    lines = 0
    with path.open("rb") as source:
        for physical in source:
            lines += 1
            line = physical[:-1] if physical.endswith(b"\n") else physical
            if len(line) != spec.line_width:
                return False, f"line {lines}: width {len(line)}", lines
            try:
                parse_line(line, spec)
            except Exception as error:  # noqa: BLE001 - report exact parser failure
                return False, f"line {lines}: {error}", lines
    return True, "ok", lines


def compare_summary(actual_path: Path, expected_path: Path) -> tuple[bool, str]:
    actual = json.loads(actual_path.read_text(encoding="utf-8"))
    expected = json.loads(expected_path.read_text(encoding="utf-8"))
    for key in ("versions", "batch", "format", "coverage"):
        if actual.get(key) != expected.get(key):
            return False, f"summary key {key} differs"
    return True, "versions/batch/format/coverage match oracle"


def mutate_archive(
    source: Path, destination: Path, spec: Any, anomalies: int = 37
) -> list[dict[str, Any]]:
    lines = source.read_text(encoding="utf-8").splitlines(keepends=True)
    expected_changes: list[dict[str, Any]] = []
    for index in range(anomalies):
        line_index = (index * 17 + 3) % max(1, len(lines))
        field = spec.fields[index % len(spec.fields)]
        raw = lines[line_index]
        ending = "\n" if raw.endswith("\n") else ""
        body = raw[:-1] if ending else raw
        old_cell = body[field.offset : field.offset + field.width]
        if field.kind == "uint":
            old_value = int(trim(old_cell))
            replacement = str((old_value + 1) % 10**field.width)
        elif field.kind == "int":
            replacement = str(int(trim(old_cell)) + 1)
        else:
            options = [
                "-9.999999999e+300",
                "-0.000000000e+00",
                "1.2345678901e+300",
                "-1.234567890e-300",
            ]
            replacement = options[index % len(options)]
        if len(replacement) > field.width:
            raise AssertionError("mutation overflows field")
        new_cell = replacement.rjust(field.width)
        if new_cell == old_cell:
            new_cell = ("0" * field.width) if field.kind == "uint" else new_cell
        body = (
            body[: field.offset] + new_cell + body[field.offset + field.width :]
        )
        lines[line_index] = body + ending
        expected_changes.append(
            {
                "line": line_index + 1,
                "field": field.name,
                "expected": old_cell,
                "actual": new_cell,
            }
        )
    destination.write_text("".join(lines), encoding="utf-8")
    expected_changes.sort(
        key=lambda item: (item["line"], spec.field(item["field"]).start)
    )
    return expected_changes


def verify_diffs(
    diff_path: Path, actual_path: Path, spec: Any, changes: list[dict[str, Any]]
) -> tuple[bool, str]:
    actual_lines = actual_path.read_text(encoding="utf-8").splitlines()
    records = [
        json.loads(line)
        for line in diff_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    if len(records) != len(changes):
        return False, f"expected {len(changes)} diff records, got {len(records)}"
    max_record_bytes = 0
    for record, change in zip(records, changes):
        max_record_bytes = max(max_record_bytes, len(json.dumps(record)))
        if record["line"] != change["line"] or record["field"] != change["field"]:
            return False, "diff location mismatch"
        field = spec.field(record["field"])
        actual_cell = actual_lines[record["line"] - 1][
            field.offset : field.offset + field.width
        ]
        if record["actual"] != actual_cell:
            return False, "diff actual text does not correspond to archive"
        if record["expected"] != change["expected"]:
            return False, "diff expected text mismatch"
    return True, f"{len(records)} records, max {max_record_bytes} JSON bytes"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--build", default="build")
    parser.add_argument("--corpus", default="artifacts/corpus")
    parser.add_argument("--out", default="artifacts/runs")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    build = (root / args.build).resolve()
    corpus = (root / args.corpus).resolve()
    out = (root / args.out).resolve()
    tools = root / "tools"
    binary = build / "nightarchive"
    bench_binary = build / "nightarchive_bench"
    base_spec_path = root / "config/nightwatch.fwspec"
    out.mkdir(parents=True, exist_ok=True)
    auto_spec_path = out / "nightwatch-auto.fwspec"
    base_spec_text = base_spec_path.read_text(encoding="utf-8")
    auto_spec_path.write_text(
        base_spec_text.replace(
            "field=target_brightness|27|18|decimal|preserve|right",
            "field=target_brightness|27|18|decimal|auto|right",
        ).replace(
            "field=sky_background|45|18|decimal|preserve|right",
            "field=sky_background|45|18|decimal|scientific|right",
        ),
        encoding="utf-8",
    )

    spec = parse_spec(base_spec_path)
    auto_spec = parse_spec(auto_spec_path)
    acceptance = Acceptance()
    acceptance.check(
        "binaries_present", binary.is_file() and bench_binary.is_file(), "build outputs"
    )

    cases = [
        ("regular", base_spec_path, spec, corpus / "regular.txt", 4093),
        ("extreme", base_spec_path, spec, corpus / "extreme.txt", 8191),
        ("edge", base_spec_path, spec, corpus / "edge.txt", 1),
        ("auto_extreme", auto_spec_path, auto_spec, corpus / "extreme.txt", 16381),
    ]
    case_metrics: dict[str, Any] = {}
    for name, spec_path, active_spec, source, chunk in cases:
        case_dir = out / "cases" / name
        case_dir.mkdir(parents=True, exist_ok=True)
        actual_archive = case_dir / "actual.archive"
        actual_summary = case_dir / "actual.summary.json"
        expected_archive = case_dir / "expected.archive"
        expected_summary = case_dir / "expected.summary.json"
        diff_file = case_dir / "diff.jsonl"
        diff_summary = case_dir / "diff.summary.json"

        proc = process(
            binary, spec_path, source, actual_archive, actual_summary, chunk
        )
        expected = oracle(
            tools, spec_path, source, expected_archive, expected_summary
        )
        acceptance.check(
            f"{name}_process",
            proc["returncode"] == 0,
            proc["stderr"].strip() or "ok",
        )
        acceptance.check(
            f"{name}_oracle", expected["returncode"] == 0,
            expected["stderr"].strip() or "ok"
        )
        same_bytes = (
            actual_archive.is_file()
            and expected_archive.is_file()
            and actual_archive.read_bytes() == expected_archive.read_bytes()
        )
        acceptance.check(
            f"{name}_byte_roundtrip", same_bytes, "per-field archive bytes"
        )
        recon = reconcile(
            binary,
            spec_path,
            expected_archive,
            actual_archive,
            diff_file,
            diff_summary,
            chunk,
        )
        zero_diff = (
            recon["returncode"] == 0
            and diff_file.is_file()
            and diff_file.stat().st_size == 0
        )
        acceptance.check(
            f"{name}_reconcile_zero", zero_diff, "no field differences"
        )
        summary_ok, summary_detail = compare_summary(
            actual_summary, expected_summary
        )
        acceptance.check(
            f"{name}_summary_matches_oracle", summary_ok, summary_detail
        )
        rows_ok, rows_detail, rows = validate_rows(actual_archive, active_spec)
        acceptance.check(
            f"{name}_columns_and_reader", rows_ok, rows_detail
        )
        actual_data = json.loads(actual_summary.read_text(encoding="utf-8"))
        versions = actual_data["versions"]
        version_ok = (
            versions["platform_version"] == active_spec.platform_version
            and versions["format_spec_id"] == active_spec.spec_id
            and versions["format_spec_sha256"] == active_spec.sha256
            and versions["layout_sha256"] == active_spec.layout_sha256
            and versions["input_sha256"] == sha256(source)
            and versions["output_sha256"] == sha256(actual_archive)
        )
        acceptance.check(
            f"{name}_version_annotation", version_ok, "batch/spec fingerprints"
        )
        case_metrics[name] = {
            "lines": rows,
            "archive_bytes": actual_archive.stat().st_size,
            "peak_rss_kib": actual_data["metrics"]["peak_rss_kib"],
        }
    acceptance.metrics["cases"] = case_metrics

    # Negative annotation test: a malformed batch must not leave a version
    # annotation claiming that the batch was processed.
    negative_dir = out / "negative"
    shutil.rmtree(negative_dir, ignore_errors=True)
    negative_dir.mkdir(parents=True, exist_ok=True)
    bad_input = negative_dir / "bad.txt"
    bad_input.write_text("short line\n", encoding="utf-8")
    bad_archive = negative_dir / "bad.archive"
    bad_summary = negative_dir / "bad.summary.json"
    bad_result = process(
        binary, base_spec_path, bad_input, bad_archive, bad_summary, 7
    )
    annotation_absent = (
        bad_result["returncode"] != 0
        and not bad_archive.exists()
        and not bad_summary.exists()
    )
    acceptance.check(
        "failed_batch_has_no_annotation",
        annotation_absent,
        "nonzero exit and no installed archive/summary",
    )

    # Chunking and diff determinism.  The corpus is generated once and the
    # actual file is mutated independently of the C++ implementation.
    deterministic_source = corpus / "chunk-source.txt"
    deterministic_dir = out / "determinism"
    deterministic_dir.mkdir(parents=True, exist_ok=True)
    expected_archive = deterministic_dir / "expected.archive"
    expected_summary = deterministic_dir / "expected.summary.json"
    first = process(
        binary,
        base_spec_path,
        deterministic_source,
        expected_archive,
        expected_summary,
        7,
    )
    chunk_outputs: list[bytes] = []
    for chunk in (7, 4093, 1 << 20):
        archive = deterministic_dir / f"chunk-{chunk}.archive"
        summary = deterministic_dir / f"chunk-{chunk}.summary.json"
        result = process(
            binary, base_spec_path, deterministic_source, archive, summary, chunk
        )
        acceptance.check(
            f"chunk_{chunk}_process",
            result["returncode"] == 0,
            result["stderr"].strip() or "ok",
        )
        if archive.is_file():
            chunk_outputs.append(archive.read_bytes())
    acceptance.check(
        "chunked_archive_bytes_identical",
        first["returncode"] == 0
        and len(chunk_outputs) == 3
        and all(output == chunk_outputs[0] for output in chunk_outputs),
        "7 / 4093 / 1048576 byte chunking",
    )

    mutated_archive = deterministic_dir / "mutated.archive"
    changes = mutate_archive(expected_archive, mutated_archive, spec, 37)
    diff_bytes: list[bytes] = []
    for chunk in (3, 4096):
        diff_file = deterministic_dir / f"mutated-{chunk}.diff.jsonl"
        diff_summary = deterministic_dir / f"mutated-{chunk}.summary.json"
        result = reconcile(
            binary,
            base_spec_path,
            expected_archive,
            mutated_archive,
            diff_file,
            diff_summary,
            chunk,
        )
        acceptance.check(
            f"diff_chunk_{chunk}_runs",
            result["returncode"] == 3,
            result["stderr"].strip() or "differences detected",
        )
        if diff_file.is_file():
            diff_bytes.append(diff_file.read_bytes())
    acceptance.check(
        "diff_list_bytes_identical",
        len(diff_bytes) == 2 and diff_bytes[0] == diff_bytes[1],
        "different reconcile chunking",
    )
    if diff_bytes:
        diff_ok, diff_detail = verify_diffs(
            deterministic_dir / "mutated-3.diff.jsonl",
            mutated_archive,
            spec,
            changes,
        )
        acceptance.check("diff_localization_complete", diff_ok, diff_detail)
    else:
        acceptance.check("diff_localization_complete", False, "no diff output")

    # Performance is measured against the independently implemented reference
    # per-field roundtrip path on identical input and order.
    bench_reports: dict[str, Any] = {}
    for name, source in (
        ("regular", corpus / "regular.txt"),
        ("extreme", corpus / "extreme.txt"),
    ):
        bench_out = out / f"bench-{name}.json"
        bench = run(
            [
                str(bench_binary),
                "--spec",
                str(base_spec_path),
                "--input",
                str(source),
                "--warmup",
                "2048",
                "--repeats",
                "5",
                "--chunk-size",
                "65536",
                "--out",
                str(bench_out),
            ]
        )
        acceptance.check(
            f"bench_{name}_runs", bench["returncode"] == 0,
            bench["stderr"].strip() or "ok"
        )
        if bench_out.is_file():
            bench_reports[name] = json.loads(bench_out.read_text(encoding="utf-8"))
        else:
            bench_reports[name] = {}
    acceptance.metrics["bench"] = bench_reports
    for name in ("regular", "extreme"):
        report = bench_reports[name]
        median = report.get("median", {})
        all_match = bool(report.get("runs")) and all(
            item.get("output_match") for item in report.get("runs", [])
        )
        limits_ok = (
            median.get("throughput_ratio", 0) >= 12.0
            and median.get("p95_ratio", 0) >= 5.0
            and median.get("batch_p95_ratio", 0) >= 5.0
            and median.get("batch_max_ratio", 0) >= 5.0
            and all_match
            and report.get("peak_rss_kib", MAX_RSS_KIB + 1) <= MAX_RSS_KIB
        )
        acceptance.check(
            f"bench_{name}_joint_limits",
            limits_ok,
            {
                "throughput_ratio": median.get("throughput_ratio"),
                "p95_ratio": median.get("p95_ratio"),
                "wall_max_ratio_observed": median.get("max_ratio"),
                "cpu_p95_ratio": median.get("cpu_p95_ratio"),
                "cpu_max_ratio": median.get("cpu_max_ratio"),
                "batch_p95_ratio": median.get("batch_p95_ratio"),
                "batch_max_ratio": median.get("batch_max_ratio"),
                "output_match": all_match,
                "peak_rss_kib": report.get("peak_rss_kib"),
            },
        )
    regular_p95 = (
        bench_reports.get("regular", {}).get("median", {}).get("fast_p95_ns", 0)
    )
    extreme_p95 = (
        bench_reports.get("extreme", {}).get("median", {}).get("fast_p95_ns", 0)
    )
    if regular_p95 > 0:
        growth = extreme_p95 / regular_p95
        acceptance.check(
            "extreme_p95_within_50_percent",
            growth <= 1.5,
            {"regular_p95_ns": regular_p95, "extreme_p95_ns": extreme_p95,
             "growth": growth},
        )
    else:
        acceptance.check(
            "extreme_p95_within_50_percent", False, "missing regular p95"
        )

    # Peak-RSS scaling is measured in separate processes so VmHWM is not
    # inherited from a larger preceding run.
    memory_metrics: dict[str, Any] = {}
    for name in ("scale1", "scale4x"):
        archive = out / "memory" / f"{name}.archive"
        summary = out / "memory" / f"{name}.summary.json"
        result = process(
            binary, base_spec_path, corpus / f"{name}.txt", archive, summary,
            1 << 20
        )
        acceptance.check(
            f"memory_{name}_process",
            result["returncode"] == 0,
            result["stderr"].strip() or "ok",
        )
        if summary.is_file():
            data = json.loads(summary.read_text(encoding="utf-8"))
            memory_metrics[name] = {
                "lines": data["batch"]["line_count"],
                "views": len(data["coverage"]["views"]),
                "peak_rss_kib": data["metrics"]["peak_rss_kib"],
                "elapsed_ns": data["metrics"]["elapsed_ns"],
            }
    acceptance.metrics["memory"] = memory_metrics
    scale1 = memory_metrics.get("scale1", {})
    scale4 = memory_metrics.get("scale4x", {})
    memory_ok = (
        scale1.get("peak_rss_kib", MAX_RSS_KIB + 1) <= MAX_RSS_KIB
        and scale4.get("peak_rss_kib", MAX_RSS_KIB + 1) <= MAX_RSS_KIB
        and scale1.get("lines", 0) > 0
        and scale4.get("lines", 0) == 4 * scale1.get("lines", -1)
        and scale4.get("peak_rss_kib", 10**9)
        <= 1.3 * scale1.get("peak_rss_kib", 1)
    )
    acceptance.check(
        "four_x_memory_and_line_scaling",
        memory_ok,
        {
            "scale1": scale1,
            "scale4x": scale4,
            "limit_kib": MAX_RSS_KIB,
            "growth_limit": 1.3,
        },
    )

    # The extreme corpus must actually carry the high negative-zero/exponent
    # regime that the acceptance claim is about.
    target_field = spec.field("target_brightness")
    total = negative_zero = exponent = 0
    with (corpus / "extreme.txt").open("rb") as source:
        for line in source:
            text = line.decode("utf-8").rstrip("\r\n")
            cell = text[target_field.offset : target_field.offset + target_field.width]
            value = trim(cell)
            total += 1
            negative_zero += value.startswith("-0")
            exponent += "e" in value.lower()
    coverage_ok = total > 0 and negative_zero / total >= 0.25 and exponent / total >= 0.60
    acceptance.check(
        "extreme_mix_is_high",
        coverage_ok,
        {"lines": total, "negative_zero_rate": negative_zero / max(1, total),
         "exponent_rate": exponent / max(1, total)},
    )

    report = {
        "schema": "nightwatch-acceptance-report/v1",
        "passed": acceptance.passed,
        "check_count": len(acceptance.checks),
        "failed_count": sum(not item["passed"] for item in acceptance.checks),
        "checks": acceptance.checks,
        "metrics": acceptance.metrics,
    }
    report_path = out / "acceptance-report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    summary_lines = [
        f"checks={len(acceptance.checks)} passed={acceptance.passed} "
        f"failed={report['failed_count']}",
    ]
    for item in acceptance.checks:
        if not item["passed"]:
            summary_lines.append(f"FAIL {item['name']}: {item['detail']}")
    (out / "acceptance-summary.txt").write_text(
        "\n".join(summary_lines) + "\n", encoding="utf-8"
    )
    print("\n".join(summary_lines))
    if not acceptance.passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
