#!/usr/bin/env python3
"""End-to-end acceptance verifier for the bird-ringing XML merger."""

from __future__ import annotations

import json
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import reference_oracle  # noqa: E402
from compare_records import compare_records, load_jsonl  # noqa: E402

BRM = ROOT / "build" / "brm"
CORPUS = ROOT / "artifacts" / "corpus"
REPORT = ROOT / "artifacts" / "acceptance"
LOGS = REPORT / "logs"
WORK = ROOT / "work" / "acceptance"

MIB = 1024 * 1024
THROUGHPUT_LIMIT = 6 * MIB
P99_LIMIT_MS = 8.0
RSS_LIMIT_KIB = 192 * 1024
RSS_GROWTH_LIMIT = 1.5
FOUR_MODES = ["byte", "tag-mid", "utf8", "burst"]


checks: list[dict[str, Any]] = []


def check(name: str, ok: bool, details: Any = None) -> bool:
    item = {"name": name, "ok": bool(ok), "details": details}
    checks.append(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    if details is not None and not ok:
        print(json.dumps(details, ensure_ascii=False, indent=2)[:4000])
    return bool(ok)


def run_command(command: list[Path | str], log_name: str,
                timeout: int | None = 900) -> str:
    LOGS.mkdir(parents=True, exist_ok=True)
    printable = " ".join(str(part) for part in command)
    print(f"+ {printable}")
    started = time.monotonic()
    result = subprocess.run(
        [str(part) for part in command],
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )
    elapsed = time.monotonic() - started
    log_path = LOGS / f"{log_name}.log"
    log_path.write_text(
        f"$ {printable}\nreturncode={result.returncode}\nelapsed={elapsed:.3f}s\n\n"
        f"{result.stdout}",
        encoding="utf-8",
    )
    if result.returncode != 0:
        tail = "\n".join(result.stdout.splitlines()[-80:])
        raise RuntimeError(f"command failed ({result.returncode}): {printable}\n{tail}")
    return result.stdout


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            handle.write("\n")


def run_parse(mode: str, input_name: str, tag: str,
              extra: list[str] | None = None,
              pending_trace: Path | None = None) -> Path:
    output = WORK / f"{tag}.jsonl"
    summary = WORK / f"{tag}.summary.json"
    command: list[Path | str] = [
        BRM, "parse", "--input", CORPUS / input_name, "--out", output,
        "--mode", mode, "--summary", summary,
    ]
    if extra:
        command.extend(extra)
    if pending_trace is not None:
        command.extend(["--pending-trace", pending_trace])
    run_command(command, tag.replace("/", "_"))
    return output


def compare_to_reference(reference_name: str, actual_path: Path, tag: str,
                         ignore_fields: set[str] | None = None) -> dict[str, Any]:
    reference = load_jsonl(WORK / f"reference-{reference_name}.jsonl")
    actual = load_jsonl(actual_path)
    summary, mismatches = compare_records(reference, actual, ignore_fields)
    summary["tag"] = tag
    (REPORT / f"comparison-{tag}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    with (REPORT / f"mismatches-{tag}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for mismatch in mismatches:
            handle.write(json.dumps(mismatch, ensure_ascii=False, separators=(",", ":")) + "\n")
    check(f"zero-difference:{tag}", summary["zero_difference"], summary)
    return summary


def build_corpora() -> None:
    CORPUS.mkdir(parents=True, exist_ok=True)
    run_command([BRM, "generate", "--profile", "edge",
                 "--out", CORPUS / "edge-valid.xml",
                 "--manifest", CORPUS / "edge.manifest.json"], "generate-edge")
    run_command([BRM, "generate", "--profile", "faults",
                 "--out", CORPUS / "faults.xml",
                 "--manifest", CORPUS / "faults.manifest.json"], "generate-faults")
    run_command([BRM, "generate", "--profile", "base",
                 "--out", CORPUS / "bird-ringing-base.xml",
                 "--manifest", CORPUS / "bird-ringing-base.manifest.json"], "generate-base")
    run_command([BRM, "generate", "--profile", "triple",
                 "--out", CORPUS / "bird-ringing-triple.xml",
                 "--manifest", CORPUS / "bird-ringing-triple.manifest.json"], "generate-triple")


def build_references() -> dict[str, int]:
    counts: dict[str, int] = {}
    for name, input_name in [
        ("edge-valid", "edge-valid.xml"),
        ("bird-ringing-base", "bird-ringing-base.xml"),
        ("bird-ringing-triple", "bird-ringing-triple.xml"),
    ]:
        started = time.monotonic()
        records = reference_oracle.parse_file(CORPUS / input_name)
        write_jsonl(WORK / f"reference-{name}.jsonl", records)
        counts[name] = len(records)
        print(f"Oracle {name}: {len(records)} records in {time.monotonic() - started:.2f}s")
    return counts


def verify_valid_modes(reference_counts: dict[str, int]) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}

    for mode, tag in [("whole", "base-whole"), *[(mode, f"base-{mode}") for mode in FOUR_MODES]]:
        actual = run_parse(mode, "bird-ringing-base.xml", tag)
        comparisons[tag] = compare_to_reference("bird-ringing-base", actual, tag)

    repeat_path = run_parse("burst", "bird-ringing-base.xml", "base-burst-repeat")
    repeat_summary, repeat_mismatches = compare_records(
        load_jsonl(WORK / "base-burst.jsonl"), load_jsonl(repeat_path)
    )
    comparisons["base-burst-repeat"] = repeat_summary
    check("repeat-processing-determinism", repeat_summary["zero_difference"], repeat_summary)

    for mode, tag in [("whole", "edge-whole"), *[(mode, f"edge-{mode}") for mode in FOUR_MODES]]:
        actual = run_parse(mode, "edge-valid.xml", tag)
        comparisons[tag] = compare_to_reference("edge-valid", actual, tag)

    pending_trace = WORK / "edge-probe.pending.jsonl"
    probe_actual = run_parse("probe", "edge-valid.xml", "edge-probe",
                             pending_trace=pending_trace)
    comparisons["edge-probe"] = compare_to_reference(
        "edge-valid", probe_actual, "edge-probe", {"resolved_pending_ids"}
    )
    pending_report = verify_pending_trace(pending_trace, probe_actual)

    triple_burst = run_parse("burst", "bird-ringing-triple.xml", "triple-burst")
    comparisons["triple-burst"] = compare_to_reference(
        "bird-ringing-triple", triple_burst, "triple-burst"
    )
    triple_byte = run_parse("byte", "bird-ringing-triple.xml", "triple-byte")
    comparisons["triple-byte"] = compare_to_reference(
        "bird-ringing-triple", triple_byte, "triple-byte"
    )

    check("base-record-count>=2000", reference_counts["bird-ringing-base"] >= 2000,
          {"records": reference_counts["bird-ringing-base"]})
    base_bytes = (CORPUS / "bird-ringing-base.xml").stat().st_size
    check("base-bytes>=8MiB", base_bytes >= 8 * MIB, {"bytes": base_bytes})
    return {"comparisons": comparisons, "pending": pending_report}


def verify_pending_trace(trace_path: Path, result_path: Path) -> dict[str, Any]:
    snapshots = 0
    entries = 0
    issued: dict[str, dict[str, Any]] = {}
    description_issued: dict[str, dict[str, Any]] = {}
    for line in trace_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") != "pending_snapshot":
            continue
        snapshots += 1
        for fragment in event.get("pending", []):
            entries += 1
            issued[fragment["id"]] = fragment
            if re.search(r"/description\[\d+\]$", fragment.get("path", "")):
                description_issued[fragment["id"]] = fragment

    records = load_jsonl(result_path)
    resolved: set[str] = set()
    for record in records:
        resolved.update(record.get("resolved_pending_ids", []))

    missing = sorted(set(issued) - resolved)
    description_missing = sorted(set(description_issued) - resolved)
    unexpected = sorted(resolved - set(issued))
    report = {
        "snapshots": snapshots,
        "pending_entries": entries,
        "unique_pending_ids": len(issued),
        "description_pending_ids": len(description_issued),
        "resolved_pending_ids": len(resolved),
        "missing_ids": missing,
        "description_missing_ids": description_missing,
        "unexpected_resolved_ids": unexpected,
    }
    check("pending-fragment-one-to-one",
          entries > 0 and len(description_issued) > 0
          and not description_missing and not unexpected, report)
    (REPORT / "pending-correspondence.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def extract_legal_only_reference(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    fault_text = (CORPUS / "faults.xml").read_text(encoding="utf-8")
    blocks: list[str] = []
    for record_id in manifest["legal_ids"]:
        marker = f'<record id="{record_id}"'
        start = fault_text.index(marker)
        end_marker = "</record>"
        end = fault_text.index(end_marker, start) + len(end_marker)
        blocks.append(fault_text[start:end])
    legal_path = WORK / "faults-legal-only.xml"
    legal_path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<bird-ringing-faults-legal>\n" + "\n".join(blocks) +
        "\n</bird-ringing-faults-legal>\n",
        encoding="utf-8",
    )
    records = reference_oracle.parse_file(legal_path)
    write_jsonl(WORK / "reference-faults-legal.jsonl", records)
    return records


def verify_faults() -> dict[str, Any]:
    manifest = json.loads((CORPUS / "faults.manifest.json").read_text(encoding="utf-8"))
    legal_reference = extract_legal_only_reference(manifest)
    legal_by_id = {record["record_id"]: record for record in legal_reference}

    whole_path = run_parse("whole", "faults.xml", "faults-whole",
                           extra=["--recover-malformed"])
    whole_records = load_jsonl(whole_path)
    mode_summaries: dict[str, Any] = {}

    for mode in FOUR_MODES:
        path = run_parse(mode, "faults.xml", f"faults-{mode}",
                         extra=["--recover-malformed"])
        actual = load_jsonl(path)
        summary, mismatches = compare_records(whole_records, actual)
        mode_summaries[mode] = summary
        (REPORT / f"comparison-faults-{mode}.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        with (REPORT / f"mismatches-faults-{mode}.jsonl").open(
                "w", encoding="utf-8", newline="\n") as handle:
            for mismatch in mismatches:
                handle.write(json.dumps(mismatch, ensure_ascii=False) + "\n")
        check(f"faults-{mode}-split-invariant", summary["zero_difference"], summary)

        by_id = {record["record_id"]: record for record in actual}
        expected_checks = []
        for expected_fault in manifest["faults"]:
            fault_id = expected_fault["id"]
            matches = [record for record in actual if record.get("record_id") == fault_id]
            ok = (
                len(matches) == 1
                and matches[0].get("status") == expected_fault["status"]
                and matches[0].get("reason_code") == expected_fault["reason_code"]
            )
            expected_checks.append({"id": fault_id, "ok": ok,
                                    "actual": None if not matches else {
                                        "status": matches[0].get("status"),
                                        "reason_code": matches[0].get("reason_code"),
                                    }})
            check(f"fault-verdict:{mode}:{fault_id}", ok, expected_fault)

        for legal_id in manifest["legal_ids"]:
            actual_legal = by_id.get(legal_id)
            expected_legal = legal_by_id[legal_id]
            ok = (
                actual_legal is not None
                and actual_legal.get("status") == "READY"
                and actual_legal.get("merged_text") == expected_legal["merged_text"]
                and actual_legal.get("source_sequence") == expected_legal["source_sequence"]
            )
            check(f"legal-isolation:{mode}:{legal_id}", ok, {
                "expected_text": expected_legal["merged_text"],
                "actual_text": None if actual_legal is None else actual_legal.get("merged_text"),
            })

    whole_by_id = {record["record_id"]: record for record in whole_records}
    legal_text_ok = all(
        whole_by_id[legal_id]["merged_text"] == legal_by_id[legal_id]["merged_text"]
        and whole_by_id[legal_id]["status"] == "READY"
        for legal_id in manifest["legal_ids"]
    )
    check("fault-whole-legal-text-matches-independent-oracle", legal_text_ok)
    return {"manifest": manifest, "mode_summaries": mode_summaries}


def verify_location_probe() -> dict[str, Any]:
    reference = load_jsonl(WORK / "reference-edge-valid.jsonl")
    actual_path = WORK / "edge-whole.jsonl"
    if not actual_path.exists():
        actual_path = run_parse("whole", "edge-valid.xml", "edge-whole-location")
    actual = load_jsonl(actual_path)
    mutated = json.loads(json.dumps(actual, ensure_ascii=False))
    target = next(record for record in mutated if record["record_id"] == "EDGE-001")
    expected_text = next(record for record in reference
                         if record["record_id"] == "EDGE-001")["merged_text"]
    target["merged_text"] = expected_text + "【差异探针】"
    mutated_path = WORK / "location-mutated.jsonl"
    write_jsonl(mutated_path, mutated)
    summary, mismatches = compare_records(reference, mutated)
    text_mismatches = [item for item in mismatches if item["field"] == "merged_text"]
    first = text_mismatches[0] if text_mismatches else None
    expected_offset = len(expected_text.encode("utf-8"))
    ok = (
        summary["differing_record_count"] == 1
        and first is not None
        and first["record_id"] == "EDGE-001"
        and first["first_diff_byte"] == expected_offset
    )
    report = {"summary": summary, "expected_first_diff_byte": expected_offset,
              "first_text_mismatch": first}
    (REPORT / "location-probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    check("record-id-and-first-byte-location", ok, report)
    return report


def verify_performance() -> dict[str, Any]:
    base_path = REPORT / "bench-base.json"
    triple_path = REPORT / "bench-triple.json"
    run_command([BRM, "bench", "--input", CORPUS / "bird-ringing-base.xml",
                 "--mode", "burst", "--repeat", "5", "--out", base_path], "bench-base")
    run_command([BRM, "bench", "--input", CORPUS / "bird-ringing-triple.xml",
                 "--mode", "burst", "--repeat", "3", "--out", triple_path], "bench-triple")
    base = json.loads(base_path.read_text(encoding="utf-8"))
    triple = json.loads(triple_path.read_text(encoding="utf-8"))

    base_throughputs = [pass_["throughput_bytes_per_second"] for pass_ in base["passes"]]
    base_p99 = [pass_["p99_finalize_ms"] for pass_ in base["passes"]]
    triple_throughputs = [pass_["throughput_bytes_per_second"] for pass_ in triple["passes"]]
    triple_p99 = [pass_["p99_finalize_ms"] for pass_ in triple["passes"]]
    rss_ratio = triple["peak_rss_kb"] / base["peak_rss_kb"]

    checks = {
        "base-throughput>=6MiB/s": min(base_throughputs) >= THROUGHPUT_LIMIT,
        "base-p99<=8ms": max(base_p99) <= P99_LIMIT_MS,
        "base-rss<=192MiB": base["peak_rss_kb"] <= RSS_LIMIT_KIB,
        "triple-throughput>=6MiB/s": min(triple_throughputs) >= THROUGHPUT_LIMIT,
        "triple-p99<=8ms": max(triple_p99) <= P99_LIMIT_MS,
        "triple-rss-growth<=1.5x": rss_ratio <= RSS_GROWTH_LIMIT,
        "triple-rss<=192MiB": triple["peak_rss_kb"] <= RSS_LIMIT_KIB,
        "base-records>=2000": sum(pass_["records"] for pass_ in base["passes"]) >= 5 * 2000,
    }
    for name, ok in checks.items():
        check(name, ok, {
            "base_throughput_mib_s": [round(value / MIB, 2) for value in base_throughputs],
            "triple_throughput_mib_s": [round(value / MIB, 2) for value in triple_throughputs],
            "base_p99_ms": base_p99,
            "triple_p99_ms": triple_p99,
            "base_peak_rss_mib": base["peak_rss_mib"],
            "triple_peak_rss_mib": triple["peak_rss_mib"],
            "rss_ratio": rss_ratio,
        })
    return {"base": base, "triple": triple, "rss_ratio": rss_ratio, "checks": checks}


def write_final_report(extra: dict[str, Any]) -> dict[str, Any]:
    failed = [item for item in checks if not item["ok"]]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "root": str(ROOT),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "passed": not failed,
        "total_checks": len(checks),
        "failed_checks": len(failed),
        "failures": failed,
        "checks": checks,
        **extra,
    }
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / "acceptance_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "Bird Ringing XML Merge Acceptance",
        f"result: {'ACCEPTANCE PASS' if report['passed'] else 'ACCEPTANCE FAIL'}",
        f"checks: {len(checks) - len(failed)}/{len(checks)} passed",
    ]
    perf = extra.get("performance", {})
    if perf.get("base"):
        base = perf["base"]
        triple = perf["triple"]
        lines.extend([
            f"base throughput: {min(p['throughput_bytes_per_second'] for p in base['passes']) / MIB:.2f} MiB/s min",
            f"base p99 finalize: {max(p['p99_finalize_ms'] for p in base['passes']):.4f} ms max",
            f"base peak RSS: {base['peak_rss_mib']:.2f} MiB",
            f"triple throughput: {min(p['throughput_bytes_per_second'] for p in triple['passes']) / MIB:.2f} MiB/s min",
            f"triple p99 finalize: {max(p['p99_finalize_ms'] for p in triple['passes']):.4f} ms max",
            f"triple peak RSS: {triple['peak_rss_mib']:.2f} MiB; ratio {perf['rss_ratio']:.3f}x",
        ])
    (REPORT / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return report


def main() -> int:
    if not BRM.exists():
        print(f"missing {BRM}; run scripts/run_acceptance.sh or cmake --build build",
              file=sys.stderr)
        return 2
    WORK.mkdir(parents=True, exist_ok=True)
    REPORT.mkdir(parents=True, exist_ok=True)

    build_corpora()
    reference_counts = build_references()
    valid = verify_valid_modes(reference_counts)
    faults = verify_faults()
    location = verify_location_probe()
    performance = verify_performance()
    report = write_final_report({
        "reference_counts": reference_counts,
        "valid": {key: {"zero_difference": value.get("zero_difference"),
                        "mismatch_count": value.get("mismatch_count"),
                        "differing_record_count": value.get("differing_record_count")}
                  for key, value in valid["comparisons"].items()},
        "pending": valid["pending"],
        "fault_modes": {mode: summary for mode, summary in faults["mode_summaries"].items()},
        "location_probe": {"ok": location["summary"]["zero_difference"] is False},
        "performance": performance,
    })
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
