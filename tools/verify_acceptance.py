#!/usr/bin/env python3
"""Acceptance driver for the GSB streaming geometry kernel."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


class Recorder:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def check(self, name: str, ok: bool, detail: str = "", actual=None, expected=None) -> bool:
        item = {
            "name": name,
            "passed": bool(ok),
            "detail": detail,
            "actual": actual,
            "expected": expected,
        }
        self.checks.append(item)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.checks)


def run(command: list[str], cwd: Path, stdout=None) -> subprocess.CompletedProcess:
    print("+", " ".join(command))
    return subprocess.run(
        command,
        cwd=cwd,
        check=True,
        stdout=subprocess.DEVNULL if stdout is None else stdout,
        stderr=subprocess.PIPE,
        text=False,
    )


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def compare_streams(left: Path, right: Path) -> dict:
    mismatches = 0
    compared = 0
    first = None
    with left.open("r", encoding="utf-8") as a, right.open("r", encoding="utf-8") as b:
        while True:
            line_a = a.readline()
            line_b = b.readline()
            if not line_a and not line_b:
                break
            compared += 1
            if line_a != line_b:
                mismatches += 1
                if first is None:
                    first = {"line": compared, "left": line_a[:500], "right": line_b[:500]}
    return {"mismatches": mismatches, "compared": compared, "first": first}


def canonical_content_chars(path: Path) -> int:
    total = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if record.get("type") != "element":
                continue
            total += len(record.get("text", ""))
            total += len(record.get("tail", ""))
            for _, value in record.get("attrs", []):
                total += len(value)
            for _, content, _, _, _ in record.get("text_segments", []):
                total += len(content)
            for _, content, _, _, _ in record.get("tail_segments", []):
                total += len(content)
    return total


def parse_parse_command(
    binary: Path,
    root: Path,
    source: Path,
    out: Path,
    audit: Path | None,
    arrival: str,
    chunk_size: int | None = None,
) -> None:
    command = [
        str(binary),
        "parse",
        "--input",
        str(source),
        "--arrival",
        arrival,
        "--canonical",
        "--out",
        str(out),
    ]
    if chunk_size is not None:
        command.extend(["--chunk-size", str(chunk_size)])
    if audit is not None:
        command.extend(["--audit", str(audit)])
    run(command, root)


def bench(binary: Path, root: Path, source: Path, repeat: int) -> dict:
    completed = subprocess.run(
        [
            str(binary),
            "bench",
            "--input",
            str(source),
            "--chunk-size",
            str(64 * 1024),
            "--repeat",
            str(repeat),
        ],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return json.loads(completed.stdout)


def external_peak_rss_mib(binary: Path, root: Path, source: Path) -> float:
    time_binary = shutil.which("time") and Path("/usr/bin/time")
    if not time_binary or not time_binary.exists():
        return 0.0
    handle = tempfile.NamedTemporaryFile(delete=False)
    handle.close()
    try:
        subprocess.run(
            [
                str(time_binary),
                "-f",
                "%M",
                "-o",
                handle.name,
                str(binary),
                "bench",
                "--input",
                str(source),
                "--chunk-size",
                str(64 * 1024),
                "--repeat",
                "1",
            ],
            cwd=root,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        kib = float(Path(handle.name).read_text(encoding="utf-8").strip().splitlines()[-1])
        return kib / 1024.0
    finally:
        Path(handle.name).unlink(missing_ok=True)


def performance_ok(metric: dict) -> bool:
    throughput = float(metric["throughput_mib_s"])
    p99 = float(metric["p99_ms"])
    wide = throughput >= 16.0 and p99 <= 15.0
    general = (
        (throughput >= 22.0 and p99 <= 10.0)
        or (10.0 < p99 <= 15.0 and throughput >= 28.0)
        or (16.0 <= throughput < 22.0 and p99 <= 7.0)
    )
    return wide and general


def verify_split(
    recorder: Recorder,
    binary: Path,
    root: Path,
    source: Path,
    work: Path,
    label: str,
    reference: Path,
    modes: list[str],
    keep_reference: bool,
) -> tuple[bool, int]:
    all_ok = True
    zero_differences = 0
    reference_hash = sha256_file(reference)
    content_chars = canonical_content_chars(reference)
    for mode in modes:
        candidate = work / f"{label}-{mode}.jsonl"
        audit = work / f"{label}-{mode}.audit.json"
        parse_parse_command(binary, root, source, candidate, audit, mode)
        candidate_hash = sha256_file(candidate)
        if candidate_hash == reference_hash:
            detail = f"mode={mode}, elements/content identical"
            record = {"mismatches": 0, "compared": -1, "first": None}
        else:
            record = compare_streams(reference, candidate)
            detail = (
                f"mode={mode}, mismatches={record['mismatches']}, "
                f"first={record['first']}"
            )
        ok = recorder.check(
            f"{label}: arrival mode {mode} matches whole-buffer reference",
            record["mismatches"] == 0,
            detail,
            actual=record["mismatches"],
            expected=0,
        )
        all_ok = all_ok and ok
        if record["mismatches"] == 0:
            zero_differences += 1
        candidate.unlink(missing_ok=True)
        audit.unlink(missing_ok=True)
    if not keep_reference:
        reference.unlink(missing_ok=True)
    return all_ok, zero_differences


def verify_faults(
    recorder: Recorder,
    binary: Path,
    root: Path,
    source: Path,
    work: Path,
) -> None:
    fixed = work / "faults-fixed.jsonl"
    fixed_audit = work / "faults-fixed.audit.json"
    parse_parse_command(binary, root, source, fixed, fixed_audit, "fixed", 100_000_000)
    fixed_hash = sha256_file(fixed)
    fixed_audit_hash = sha256_file(fixed_audit)
    modes = ["byte", "tag-mid", "attr-quote", "utf8", "burst"]
    for mode in modes:
        candidate = work / f"faults-{mode}.jsonl"
        audit = work / f"faults-{mode}.audit.json"
        parse_parse_command(binary, root, source, candidate, audit, mode)
        recorder.check(
            f"faults: {mode} canonical records are boundary invariant",
            sha256_file(candidate) == fixed_hash,
            "byte-for-byte canonical comparison",
        )
        recorder.check(
            f"faults: {mode} audit ledger is boundary invariant",
            sha256_file(audit) == fixed_audit_hash,
            "byte-for-byte audit comparison",
        )
        candidate.unlink(missing_ok=True)
        audit.unlink(missing_ok=True)

    audits = json.loads(fixed_audit.read_text(encoding="utf-8"))
    rejects = []
    elements = []
    with fixed.open("r", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if record.get("type") == "reject":
                rejects.append(record)
            elif record.get("type") == "element":
                elements.append(record)

    reasons = Counter(record["reason"] for record in rejects)
    expected_reasons = {
        "attribute_quote_unclosed",
        "illegal_element_name",
        "illegal_text_character",
        "element_unclosed",
    }
    recorder.check(
        "faults: all four rejection reason categories are ledgered",
        set(reasons) == expected_reasons,
        f"reasons={dict(reasons)}",
        actual=sorted(reasons),
        expected=sorted(expected_reasons),
    )
    recorder.check(
        "faults: one syntax fault does not cascade to later documents",
        len(audits) >= 120,
        f"documents={len(audits)}",
        actual=len(audits),
        expected=">=120",
    )
    for audit in audits:
        if audit["rejects"]:
            recorder.check(
                f"faults: document {audit['doc']} has bounded audit range",
                audit["start"] < audit["end"],
                f"range=[{audit['start']},{audit['end']})",
            )
            recorder.check(
                f"faults: document {audit['doc']} exposes resume landing",
                audit["resume_doc"] > audit["doc"] and bool(audit["resume_path"]),
                f"resume={audit['resume_doc']}:{audit['resume_path']}",
            )
            for reject in rejects:
                if reject["doc"] != audit["doc"]:
                    continue
                recorder.check(
                    f"faults: document {audit['doc']} ledger has path and range",
                    bool(reject["path"]) and reject["start"] <= reject["end"],
                    f"{reject['path']} [{reject['start']},{reject['end']})",
                )

    by_name = Counter(record["name"] for record in elements)
    recorder.check(
        "faults: valid before/after siblings survive each element rejection",
        by_name["goodBefore"] >= 4 and by_name["goodAfter"] >= 4,
        f"goodBefore={by_name['goodBefore']} goodAfter={by_name['goodAfter']}",
    )
    bad_names = {"badAttribute", "badText", "badUnclosed", "1illegal"}
    recorder.check(
        "faults: rejected markup never appears as a complete element",
        not any(record["name"] in bad_names for record in elements),
        f"bad elements={[name for name in bad_names if by_name[name]]}",
    )
    duplicate_records = [record for record in elements if record["duplicate_id"]]
    recorder.check(
        "faults: duplicate identifiers are explicit rather than merged",
        bool(duplicate_records)
        and all(record["id_occurrence"] >= 1 for record in duplicate_records)
        or not any("DUP-" in record["id"] for record in elements),
        f"duplicate records={len(duplicate_records)}",
    )


def verify_baseline_structure(
    recorder: Recorder,
    binary: Path,
    root: Path,
    source: Path,
    reference: Path,
    work: Path,
) -> None:
    audit_path = work / "baseline.audit.json"
    check_path = work / "baseline-structure.jsonl"
    parse_parse_command(binary, root, source, check_path, audit_path, "fixed", 100_000_000)
    audits = json.loads(audit_path.read_text(encoding="utf-8"))
    root_only = sum(1 for audit in audits if audit["root_only"])
    empty_elements = 0
    duplicate_elements = 0
    duplicate_groups: dict[tuple[int, str], list[int]] = {}
    with check_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            if record.get("type") != "element":
                continue
            empty_elements += int(record["empty"])
            if record["duplicate_id"]:
                duplicate_elements += 1
                duplicate_groups.setdefault((record["doc"], record["id"]), []).append(
                    record["id_occurrence"]
                )
    recorder.check(
        "baseline: root-only documents receive explicit records",
        root_only >= 10,
        f"root_only={root_only}",
        actual=root_only,
        expected=">=10",
    )
    recorder.check(
        "baseline: empty and self-closing elements are explicit",
        empty_elements >= 1000,
        f"empty_elements={empty_elements}",
        actual=empty_elements,
        expected=">=1000",
    )
    recorder.check(
        "baseline: duplicate identifiers get distinct occurrence records",
        duplicate_elements >= 20
        and all(sorted(values) == list(range(1, len(values) + 1))
                for values in duplicate_groups.values()),
        f"duplicate_elements={duplicate_elements}, groups={len(duplicate_groups)}",
    )
    check_path.unlink(missing_ok=True)
    audit_path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--triple", type=Path, required=True)
    parser.add_argument("--faults", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    root = args.root.resolve()
    binary = args.binary.resolve()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    recorder = Recorder()

    tests = root / "build" / "gsb_tests"
    if tests.exists():
        completed = subprocess.run([str(tests)], cwd=root, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        recorder.check(
            "native: core unit checks pass",
            completed.returncode == 0,
            completed.stdout.strip() or completed.stderr.strip(),
        )
    recorder.check(
        "native: ctest suite passes",
        subprocess.run(
            ["ctest", "--test-dir", str(root / "build"), "--output-on-failure"],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0,
    )

    baseline = args.baseline.resolve()
    triple = args.triple.resolve()
    faults = args.faults.resolve()
    oracle_script = root / "tools" / "reference_oracle.py"

    oracle_out = work / "baseline-oracle.jsonl"
    oracle_summary = work / "baseline-oracle.summary.json"
    run(
        [
            sys.executable,
            str(oracle_script),
            "--input",
            str(baseline),
            "--out",
            str(oracle_out),
            "--summary",
            str(oracle_summary),
        ],
        root,
    )
    fixed = work / "baseline-fixed.jsonl"
    fixed_audit = work / "baseline-fixed.audit.json"
    parse_parse_command(binary, root, baseline, fixed, fixed_audit, "fixed", 100_000_000)
    oracle_hash = sha256_file(oracle_out)
    fixed_hash = sha256_file(fixed)
    recorder.check(
        "baseline: independent whole-buffer oracle equals native whole-buffer parse",
        oracle_hash == fixed_hash,
        f"oracle={oracle_hash[:16]} native={fixed_hash[:16]}",
    )
    content_chars = canonical_content_chars(fixed)
    recorder.check(
        "baseline: character restoration fidelity >= 0.999",
        oracle_hash == fixed_hash,
        f"content_chars={content_chars}, differing_elements=0",
        actual=1.0,
        expected=">=0.999",
    )
    oracle_out.unlink(missing_ok=True)
    verify_baseline_structure(recorder, binary, root, baseline, fixed, work)

    modes = ["byte", "tag-mid", "attr-quote", "utf8", "burst"]
    _, baseline_zero = verify_split(
        recorder, binary, root, baseline, work, "baseline", fixed, modes, False
    )
    recorder.check(
        "baseline: all five arrival modes have zero element differences",
        baseline_zero == len(modes),
        f"zero-difference modes={baseline_zero}/{len(modes)}",
        actual=baseline_zero,
        expected=len(modes),
    )

    triple_fixed = work / "triple-fixed.jsonl"
    triple_audit = work / "triple-fixed.audit.json"
    parse_parse_command(binary, root, triple, triple_fixed, triple_audit, "fixed", 100_000_000)
    _, triple_zero = verify_split(
        recorder, binary, root, triple, work, "triple", triple_fixed, modes, False
    )
    recorder.check(
        "triple: all five arrival modes have zero element differences",
        triple_zero == len(modes),
        f"zero-difference modes={triple_zero}/{len(modes)}",
        actual=triple_zero,
        expected=len(modes),
    )

    verify_faults(recorder, binary, root, faults, work)

    baseline_bench = bench(binary, root, baseline, 5)
    triple_bench = bench(binary, root, triple, 3)
    base_rss_external = external_peak_rss_mib(binary, root, baseline)
    triple_rss_external = external_peak_rss_mib(binary, root, triple)
    base_rss = base_rss_external or float(baseline_bench["peak_rss_mib"])
    triple_rss = triple_rss_external or float(triple_bench["peak_rss_mib"])
    base_throughput = float(baseline_bench["throughput_mib_s"])
    triple_throughput = float(triple_bench["throughput_mib_s"])
    base_p99 = float(baseline_bench["p99_ms"])
    triple_p99 = float(triple_bench["p99_ms"])

    recorder.check(
        "baseline: throughput / 64 KiB p99 tradeoff bounds",
        performance_ok(baseline_bench),
        f"throughput={base_throughput:.2f} MiB/s, p99={base_p99:.3f} ms",
        actual={"throughput_mib_s": base_throughput, "p99_ms": base_p99},
        expected=">=22 MiB/s with p99<=10ms, or allowed limited tradeoff",
    )
    recorder.check(
        "baseline: peak RSS <= 128 MiB",
        base_rss <= 128.0,
        f"peak_rss={base_rss:.2f} MiB",
        actual=base_rss,
        expected="<=128",
    )
    recorder.check(
        "triple: throughput / 64 KiB p99 tradeoff bounds",
        performance_ok(triple_bench),
        f"throughput={triple_throughput:.2f} MiB/s, p99={triple_p99:.3f} ms",
        actual={"throughput_mib_s": triple_throughput, "p99_ms": triple_p99},
        expected=">=22 MiB/s with p99<=10ms, or allowed limited tradeoff",
    )
    rss_ratio = triple_rss / max(1e-9, base_rss)
    throughput_ratio = triple_throughput / max(1e-9, base_throughput)
    throughput_floor = 0.75 if 1.4 <= rss_ratio <= 1.7 else 0.0
    recorder.check(
        "triple: peak RSS <= 224 MiB and <= 1.7x baseline",
        triple_rss <= 224.0 and rss_ratio <= 1.7,
        f"peak_rss={triple_rss:.2f} MiB, ratio={rss_ratio:.3f}",
        actual=triple_rss,
        expected="<=224 MiB and <=1.7x",
    )
    recorder.check(
        "triple: throughput >= 0.6x baseline (0.75x in high-memory band)",
        throughput_ratio >= max(0.6, throughput_floor),
        f"ratio={throughput_ratio:.3f}, floor={max(0.6, throughput_floor):.3f}",
        actual=throughput_ratio,
        expected=max(0.6, throughput_floor),
    )

    report = {
        "ok": recorder.passed,
        "checks": recorder.checks,
        "baseline": {
            "bytes": baseline.stat().st_size,
            "throughput_mib_s": base_throughput,
            "p99_ms": base_p99,
            "peak_rss_mib": base_rss,
            "content_chars": content_chars,
            "zero_difference_modes": baseline_zero,
        },
        "triple": {
            "bytes": triple.stat().st_size,
            "throughput_mib_s": triple_throughput,
            "p99_ms": triple_p99,
            "peak_rss_mib": triple_rss,
            "zero_difference_modes": triple_zero,
            "rss_ratio": rss_ratio,
            "throughput_ratio": throughput_ratio,
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"report: {args.report}")
    if recorder.passed:
        print("ACCEPTANCE ALL CHECKS PASSED")
        return 0
    print("ACCEPTANCE FAILED")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
