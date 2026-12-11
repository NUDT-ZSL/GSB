#!/usr/bin/env python3
"""End-to-end acceptance for the control-network stream ingestor."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any


MODES = ["whole", "byte", "name", "utf8", "attribute", "entity", "burst"]
PROBE_MODES = ["byte", "name", "attribute", "entity", "burst"]


def run(command: list[str], cwd: Path, log_path: Path) -> subprocess.CompletedProcess:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "wb") as log:
        result = subprocess.run(
            command,
            cwd=cwd,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(command)}; "
            f"see {log_path}"
        )
    return result


def add_check(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    detail: str,
    actual: Any = None,
    expected: Any = None,
) -> None:
    entry = {
        "name": name,
        "passed": bool(passed),
        "detail": detail,
    }
    if actual is not None:
        entry["actual"] = actual
    if expected is not None:
        entry["expected"] = expected
    checks.append(entry)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def size_mib(path: Path) -> float:
    return path.stat().st_size / (1024.0 * 1024.0)


def compact_audit(audit: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "input_bytes",
        "documents",
        "accepted_documents",
        "rejected_documents",
        "elements",
        "points",
        "edges",
        "zero_point_documents",
        "single_marker_documents",
        "leaf_only_documents",
        "rejection_cascade_errors",
        "dangling_edges",
        "point_edge_mismatches",
        "deferred_points_at_eof",
        "elapsed_ms",
        "throughput_mib_s",
        "peak_rss_kib",
    ]
    compact = {key: audit.get(key) for key in keys}
    compact["pending"] = audit.get("pending", {})
    return compact


def ensure_corpus(
    binary: Path,
    root: Path,
    path: Path,
    manifest: Path,
    scale: int,
    work: Path,
) -> None:
    if path.exists() and manifest.exists():
        return
    run(
        [
            str(binary),
            "generate",
            "--out",
            str(path),
            "--manifest",
            str(manifest),
            "--scale",
            str(scale),
            "--seed",
            "20261211",
        ],
        root,
        work / "logs" / f"generate-{scale}.log",
    )


def oracle(binary_root: Path, corpus: Path, out_dir: Path, log: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    run(
        [
            sys.executable,
            str(binary_root / "tools" / "reference_oracle.py"),
            "--input",
            str(corpus),
            "--markers",
            str(out_dir / "markers.jsonl"),
            "--documents",
            str(out_dir / "documents.jsonl"),
            "--points",
            str(out_dir / "points.jsonl"),
            "--edges",
            str(out_dir / "edges.jsonl"),
            "--rejections",
            str(out_dir / "rejections.jsonl"),
            "--summary",
            str(out_dir / "summary.json"),
        ],
        binary_root,
        log,
    )
    return load_json(out_dir / "summary.json")


def parse_mode(
    binary: Path,
    root: Path,
    corpus: Path,
    mode: str,
    out_dir: Path,
    work: Path,
    pending_trace: bool = False,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    command = [
        str(binary),
        "parse",
        "--input",
        str(corpus),
        "--arrival",
        mode,
        "--markers",
        str(out_dir / "markers.jsonl"),
        "--documents",
        str(out_dir / "documents.jsonl"),
        "--points",
        str(out_dir / "points.jsonl"),
        "--edges",
        str(out_dir / "edges.jsonl"),
        "--lookup",
        str(out_dir / "lookup.tsv"),
        "--rejected",
        str(out_dir / "rejections.jsonl"),
        "--audit",
        str(out_dir / "audit.json"),
        "--pending-trace",
        str(out_dir / "pending-trace.jsonl"),
        "--quiet",
    ]
    if not pending_trace:
        command = [
            item
            for index, item in enumerate(command)
            if not (
                item == "--pending-trace"
                or (index > 0 and command[index - 1] == "--pending-trace")
            )
        ]
    run(command, root, work / "logs" / f"parse-{out_dir.name}.log")
    return load_json(out_dir / "audit.json")


def compare(
    root: Path,
    expected_dir: Path,
    actual_dir: Path,
    report_path: Path,
    log_path: Path,
) -> dict[str, Any]:
    run(
        [
            sys.executable,
            str(root / "tools" / "compare_ledger.py"),
            "--expected-markers",
            str(expected_dir / "markers.jsonl"),
            "--actual-markers",
            str(actual_dir / "markers.jsonl"),
            "--expected-documents",
            str(expected_dir / "documents.jsonl"),
            "--actual-documents",
            str(actual_dir / "documents.jsonl"),
            "--expected-points",
            str(expected_dir / "points.jsonl"),
            "--actual-points",
            str(actual_dir / "points.jsonl"),
            "--expected-edges",
            str(expected_dir / "edges.jsonl"),
            "--actual-edges",
            str(actual_dir / "edges.jsonl"),
            "--report",
            str(report_path),
        ],
        root,
        log_path,
    )
    return load_json(report_path)


def cleanup_mode(actual_dir: Path) -> None:
    for name in ["markers.jsonl", "points.jsonl", "edges.jsonl", "documents.jsonl"]:
        path = actual_dir / name
        if path.exists():
            path.unlink()


def pending_probe(binary: Path, root: Path, work: Path) -> list[dict[str, Any]]:
    probe = work / "pending-probe.xml"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<a:controlNetwork xmlns:a=\"urn:gsb:control:network\" "
        "xmlns=\"\" 站=\"沪宁&amp;探针\">"
        "<a:控制点 code=\"P-1\" 点号=\"P-1\"/>"
        "<a:连边 from=\"P-1\" to=\"P-1\" observation=\"1\"/>"
        "</a:controlNetwork>\n"
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<b:controlNetwork xmlns:b=\"urn:gsb:control:network\">"
        "<b:controlPoint code=\"P-2\" 点号=\"P-2\">"
        "</b:controlNetwork>\n"
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<c:controlNetwork xmlns:c=\"urn:gsb:control:network\" "
        "xmlns=\"\" 站=\"续接站\"><c:controlPoint code=\"P-3\" "
        "点号=\"P-3\"/></c:controlNetwork>\n"
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<d:controlNetwork xmlns:d=\"urn:gsb:control:network\">"
        "<d:controlPoint code=\"P-4\" 点号=\"P-4",
        encoding="utf-8",
    )
    reports: list[dict[str, Any]] = []
    for mode in PROBE_MODES:
        out_dir = work / "pending" / mode
        audit = parse_mode(
            binary, root, probe, mode, out_dir, work, pending_trace=True
        )
        trace_path = out_dir / "pending-trace.jsonl"
        snapshots = []
        with open(trace_path, "r", encoding="utf-8") as handle:
            for line in handle:
                value = json.loads(line)
                if "boundary" in value:
                    snapshots.append(value)
        previous: set[str] = set()
        opened: set[str] = set()
        resolved = 0
        duplicate = 0
        lost = 0
        for snapshot in snapshots:
            current = {fragment["id"] for fragment in snapshot["active"]}
            if len(current) != len(snapshot["active"]):
                duplicate += 1
            for fragment_id in current - previous:
                if fragment_id in opened:
                    duplicate += 1
                opened.add(fragment_id)
            for fragment_id in previous - current:
                if fragment_id not in opened:
                    lost += 1
                else:
                    resolved += 1
                    opened.remove(fragment_id)
            previous = current
        unresolved = len(previous)
        pending = audit["pending"]
        checks = {
            "mode": mode,
            "trace_snapshots": len(snapshots),
            "opened": len(opened) + resolved,
            "resolved": resolved,
            "unresolved": unresolved,
            "duplicate": duplicate,
            "lost": lost,
            "audit_opened": pending["opened"],
            "audit_resolved": pending["resolved"],
            "audit_unresolved": pending["unresolved"],
            "unresolved_ranges": pending["unresolved_at_eof"],
            "passed": (
                len(opened) + resolved == pending["opened"]
                and resolved == pending["resolved"]
                and unresolved == pending["unresolved"]
                and unresolved > 0
                and duplicate == 0
                and lost == 0
                and pending["duplicate_finalizations"] == 0
                and pending["lost"] == 0
                and all(
                    fragment["range"][0] <= fragment["range"][1]
                    for fragment in pending["unresolved_at_eof"]
                )
            ),
        }
        reports.append(checks)
    return reports


def bench(binary: Path, root: Path, corpus: Path, repeat: int, path: Path, log: Path) -> dict[str, Any]:
    run(
        [
            str(binary),
            "bench",
            "--input",
            str(corpus),
            "--arrival",
            "burst",
            "--repeat",
            str(repeat),
            "--out",
            str(path),
        ],
        root,
        log,
    )
    return load_json(path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--binary", default="build/controlnet")
    parser.add_argument("--baseline", default="artifacts/corpus/baseline.xml")
    parser.add_argument("--triple", default="artifacts/corpus/triple.xml")
    parser.add_argument("--work", default="artifacts/acceptance")
    parser.add_argument("--skip-generate", action="store_true")
    parser.add_argument("--skip-bench", action="store_true")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    binary = (root / args.binary).resolve()
    baseline = (root / args.baseline).resolve()
    triple = (root / args.triple).resolve()
    work = (root / args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    if not args.skip_generate:
        ensure_corpus(
            binary,
            root,
            baseline,
            baseline.with_suffix(".manifest.json"),
            1,
            work,
        )
        ensure_corpus(
            binary,
            root,
            triple,
            triple.with_suffix(".manifest.json"),
            3,
            work,
        )

    baseline_manifest = load_json(baseline.with_suffix(".manifest.json"))
    triple_manifest = load_json(triple.with_suffix(".manifest.json"))
    add_check(
        checks,
        "baseline corpus >= 16 MiB and >= 800 documents",
        baseline_manifest["bytes"] >= 16 * 1024 * 1024
        and baseline_manifest["documents"] >= 800,
        f"{baseline_manifest['bytes']} bytes, "
        f"{baseline_manifest['documents']} documents",
        baseline_manifest["bytes"],
        16 * 1024 * 1024,
    )
    base_doc_ratio = triple_manifest["documents"] / baseline_manifest["documents"]
    base_byte_ratio = triple_manifest["bytes"] / baseline_manifest["bytes"]
    add_check(
        checks,
        "triple corpus is about 3x bytes and documents",
        2.5 <= base_doc_ratio <= 4.0 and 2.5 <= base_byte_ratio <= 4.0,
        f"documents={base_doc_ratio:.3f}x bytes={base_byte_ratio:.3f}x",
        {"documents": base_doc_ratio, "bytes": base_byte_ratio},
        [2.5, 4.0],
    )

    baseline_ref_dir = work / "reference" / "baseline"
    triple_ref_dir = work / "reference" / "triple"
    baseline_ref = oracle(
        root,
        baseline,
        baseline_ref_dir,
        work / "logs" / "oracle-baseline.log",
    )
    triple_ref = oracle(
        root,
        triple,
        triple_ref_dir,
        work / "logs" / "oracle-triple.log",
    )

    mode_reports: dict[str, Any] = {"baseline": {}, "triple": {}}
    for tier, corpus, ref_dir in [
        ("baseline", baseline, baseline_ref_dir),
        ("triple", triple, triple_ref_dir),
    ]:
        for mode in MODES:
            actual_dir = work / "actual" / tier / mode
            audit = parse_mode(binary, root, corpus, mode, actual_dir, work)
            report = compare(
                root,
                ref_dir,
                actual_dir,
                work / "comparisons" / f"{tier}-{mode}.json",
                work / "logs" / f"compare-{tier}-{mode}.log",
            )
            mode_reports[tier][mode] = {
                "comparison": report,
                "audit": compact_audit(audit),
            }
            pending = audit["pending"]
            add_check(
                checks,
                f"{tier}/{mode}: all marker identities and ranges match oracle",
                report["passed"],
                f"markers={report['markers']['compared_markers']} "
                f"identity_mismatches="
                f"{report['markers']['identity_count_mismatches']}",
                report["markers"]["field_mismatches"],
                0,
            )
            add_check(
                checks,
                f"{tier}/{mode}: malformed document isolation",
                report["documents"]["document_field_mismatches"] == 0
                and report["documents"]["rejection_scope_errors"] == 0
                and report["documents"]["continuation_errors"] == 0,
                f"rejected={report['documents']['rejected_documents']}",
                report["documents"],
                {"field_mismatches": 0, "scope_errors": 0, "continuation_errors": 0},
            )
            add_check(
                checks,
                f"{tier}/{mode}: pending fragments opened once and closed once",
                pending["opened"] == pending["resolved"] + pending["unresolved"]
                and pending["duplicate_finalizations"] == 0
                and pending["lost"] == 0,
                f"opened={pending['opened']} resolved={pending['resolved']} "
                f"unresolved={pending['unresolved']}",
                pending,
                {"duplicate_finalizations": 0, "lost": 0},
            )
            sizes = {
                "points_lookup_retention_mib": size_mib(actual_dir / "points.jsonl")
                + size_mib(actual_dir / "lookup.tsv")
            }
            add_check(
                checks,
                f"{tier}/{mode}: point lookup retention <= 256 MiB",
                sizes["points_lookup_retention_mib"] <= 256.0,
                f"{sizes['points_lookup_retention_mib']:.2f} MiB",
                sizes["points_lookup_retention_mib"],
                256.0,
            )
            cleanup_mode(actual_dir)

    baseline_burst = mode_reports["baseline"]["burst"]["audit"]
    tri_burst = mode_reports["triple"]["burst"]["audit"]
    for tier, audit in [("baseline", baseline_burst), ("triple", tri_burst)]:
        add_check(
            checks,
            f"{tier}: zero-point, single-marker and leaf-only classes explicit",
            audit["zero_point_documents"] > 0
            and audit["single_marker_documents"] > 0
            and audit["leaf_only_documents"] > 0,
            f"zero={audit['zero_point_documents']} "
            f"single={audit['single_marker_documents']} "
            f"leaf={audit['leaf_only_documents']}",
            {
                "zero_point_documents": audit["zero_point_documents"],
                "single_marker_documents": audit["single_marker_documents"],
                "leaf_only_documents": audit["leaf_only_documents"],
            },
            "all > 0",
        )
        add_check(
            checks,
            f"{tier}: control-point/edge endpoint ownership",
            audit["point_edge_mismatches"] == 0,
            f"dangling_edges={audit['dangling_edges']} "
            f"point_edge_mismatches={audit['point_edge_mismatches']}",
            audit["point_edge_mismatches"],
            0,
        )

    baseline_prefix = mode_reports["baseline"]["burst"]["comparison"]["markers"][
        "prefix_bindings"
    ]
    add_check(
        checks,
        "namespace aliases merge by URI and same prefix rebinding stays distinct",
        baseline_prefix.get("cn") == ["urn:gsb:control:network"]
        and baseline_prefix.get("n") == ["urn:gsb:control:network"]
        and "urn:gsb:control:network:legacy" in baseline_prefix.get("x", [])
        and "urn:gsb:control:network" in baseline_prefix.get("x", [])
        and baseline_prefix.get("") == ["", "urn:gsb:control:network"],
        json.dumps(baseline_prefix, ensure_ascii=False),
        baseline_prefix,
        "alias/rebind/default-cancel matrix",
    )

    probe_reports = pending_probe(binary, root, work)
    for report in probe_reports:
        add_check(
            checks,
            f"pending trace {report['mode']}: snapshots and audit correspond",
            report["passed"],
            f"opened={report['opened']} resolved={report['resolved']} "
            f"unresolved={report['unresolved']}",
            report,
            "one-to-one",
        )

    if not args.skip_bench:
        base_bench = bench(
            binary,
            root,
            baseline,
            5,
            work / "bench-baseline.json",
            work / "logs" / "bench-baseline.log",
        )
        triple_bench = bench(
            binary,
            root,
            triple,
            3,
            work / "bench-triple.json",
            work / "logs" / "bench-triple.log",
        )
        base_speed = base_bench["throughput_mib_s"]
        base_p99 = base_bench["document_p99_ms"]
        triple_speed = triple_bench["throughput_mib_s"]
        triple_p99 = triple_bench["document_p99_ms"]
        base_rss_mib = base_bench["peak_rss_kib"] / 1024.0
        triple_rss_mib = triple_bench["peak_rss_kib"] / 1024.0
        speed_ratio = triple_speed / base_speed if base_speed else 0.0
        rss_ratio = triple_rss_mib / base_rss_mib if base_rss_mib else 0.0

        combo_one = base_speed >= 30.0 and base_p99 <= 12.0
        combo_two = base_speed >= 55.0 and base_p99 <= 45.0
        add_check(
            checks,
            "baseline: legal throughput/p99 combination",
            combo_one or combo_two,
            f"{base_speed:.2f} MiB/s p99={base_p99:.3f} ms",
            {"throughput_mib_s": base_speed, "p99_ms": base_p99},
            ">=30 & <=12 or >=55 & <=45",
        )
        add_check(
            checks,
            "baseline: peak RSS <= 320 MiB",
            base_rss_mib <= 320.0,
            f"{base_rss_mib:.2f} MiB",
            base_rss_mib,
            320.0,
        )
        add_check(
            checks,
            "triple: throughput >= 0.65x baseline",
            speed_ratio >= 0.65,
            f"{triple_speed:.2f} MiB/s = {speed_ratio:.3f}x",
            speed_ratio,
            0.65,
        )
        add_check(
            checks,
            "triple: peak RSS <= 1.6x baseline",
            rss_ratio <= 1.6,
            f"{triple_rss_mib:.2f} MiB = {rss_ratio:.3f}x",
            rss_ratio,
            1.6,
        )
        conditional_ok = not (1.3 <= rss_ratio <= 1.6) or speed_ratio >= 0.75
        add_check(
            checks,
            "triple: 1.3x-1.6x RSS band keeps >=0.75x throughput",
            conditional_ok,
            f"rss_ratio={rss_ratio:.3f} speed_ratio={speed_ratio:.3f}",
            {"rss_ratio": rss_ratio, "speed_ratio": speed_ratio},
            "conditional",
        )
        add_check(
            checks,
            "triple: document p99 remains <= 12 ms",
            triple_p99 <= 12.0,
            f"{triple_p99:.3f} ms",
            triple_p99,
            12.0,
        )
        metrics = {
            "baseline": base_bench,
            "triple": triple_bench,
            "speed_ratio": speed_ratio,
            "rss_ratio": rss_ratio,
        }
    else:
        metrics = {}

    passed = all(check["passed"] for check in checks)
    report = {
        "schema": "controlnet-acceptance-v1",
        "passed": passed,
        "corpora": {
            "baseline": baseline_manifest,
            "triple": triple_manifest,
            "baseline_reference": baseline_ref,
            "triple_reference": triple_ref,
        },
        "checks": checks,
        "metrics": metrics,
        "mode_reports": mode_reports,
        "pending_probe": probe_reports,
    }
    report_path = work / "acceptance_report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary_path = work / "summary.txt"
    summary_lines = []
    for check in checks:
        summary_lines.append(
            f"[{'PASS' if check['passed'] else 'FAIL'}] {check['name']} - "
            f"{check['detail']}"
        )
    summary_lines.append(
        "ACCEPTANCE PASS" if passed else "ACCEPTANCE FAIL"
    )
    summary_path.write_text("\n".join(summary_lines) + "\n", encoding="utf-8")
    print("\n".join(summary_lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
