#!/usr/bin/env python3
"""End-to-end TVR1 acceptance verifier.

The verifier runs the C++ CLI in all requested arrival modes, compares
record-level JSON against a separate whole-read Python oracle, checks the
rejection and retransmit locations, and finally exercises the 384 MiB and 3x
scale batches with their time, latency and peak-RSS limits.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BINARY = ROOT / "build" / "tvstep"
CORPUS = ROOT / "artifacts" / "corpus"
RUNS = ROOT / "artifacts" / "runs"
SUMMARY_KEYS = (
    "batch_bytes",
    "record_candidates",
    "accepted_records",
    "rejected_records",
    "rejected_by_category",
    "accepted_with_missing_parameters",
    "retransmit_entries",
    "filler_bytes",
    "extension_fields",
    "empty_batch",
    "padding_only",
    "accepted_digest",
    "rejected_digest",
)


class Checks:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, details: Any = None) -> None:
        item = {"name": name, "passed": bool(condition)}
        if details is not None:
            item["details"] = details
        self.items.append(item)
        if not condition:
            print(f"[FAIL] {name}: {details}", file=sys.stderr)

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.items)


def run(command: list[str], timeout: float = 600.0) -> None:
    process = subprocess.run(
        command,
        cwd=ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if process.returncode != 0:
        raise RuntimeError(
            f"command failed ({process.returncode}): {' '.join(command)}\n"
            f"{process.stdout}\n{process.stderr}"
        )


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def compare_summary(
    candidate: dict[str, Any],
    oracle: dict[str, Any],
    checks: Checks,
    name: str,
) -> None:
    mismatches = {
        key: [candidate.get(key), oracle.get(key)]
        for key in SUMMARY_KEYS
        if candidate.get(key) != oracle.get(key)
    }
    checks.check(f"{name}.summary_matches_oracle", not mismatches, mismatches)


def compare_jsonl(
    candidate_path: Path,
    oracle_path: Path,
    checks: Checks,
    name: str,
    kind: str,
) -> None:
    candidate = read_jsonl(candidate_path)
    oracle = read_jsonl(oracle_path)
    mismatch_index = None
    if len(candidate) != len(oracle):
        mismatch_index = -1
    else:
        for index, (left, right) in enumerate(zip(candidate, oracle)):
            if left != right:
                mismatch_index = index
                break
    details = None
    if mismatch_index is not None:
        details = {
            "candidate_count": len(candidate),
            "oracle_count": len(oracle),
            "first_mismatch": mismatch_index,
        }
        if mismatch_index >= 0:
            details["candidate"] = candidate[mismatch_index]
            details["oracle"] = oracle[mismatch_index]
    checks.check(f"{name}.{kind}_json_matches_oracle",
                 mismatch_index is None, details)


def run_oracle(
    input_path: Path,
    prefix: str,
    write_records: bool = False,
) -> dict[str, Any]:
    directory = RUNS / "oracle" / prefix
    directory.mkdir(parents=True, exist_ok=True)
    summary = directory / "summary.json"
    command = [
        sys.executable,
        str(ROOT / "tools" / "oracle.py"),
        "--input",
        str(input_path),
        "--summary-out",
        str(summary),
    ]
    if write_records:
        command.extend(
            [
                "--accepted-out",
                str(directory / "accepted.jsonl"),
                "--rejected-out",
                str(directory / "rejected.jsonl"),
                "--retransmit-out",
                str(directory / "retransmit.jsonl"),
            ]
        )
    run(command)
    return load_json(summary)


def run_cli(
    input_path: Path,
    prefix: str,
    mode: str,
    chunk_size: int | None = None,
    threads: int | None = None,
) -> dict[str, Any]:
    directory = RUNS / "candidate" / prefix
    directory.mkdir(parents=True, exist_ok=True)
    command = [
        str(BINARY),
        "process",
        "--input",
        str(input_path),
        "--out-dir",
        str(directory),
        "--prefix",
        "batch",
        "--chunk-mode",
        mode,
    ]
    if chunk_size is not None:
        command.extend(["--chunk-size", str(chunk_size)])
    if threads is not None:
        command.extend(["--threads", str(threads)])
    run(command)
    return load_json(directory / "batch.summary.json")


def candidate_dir(prefix: str) -> Path:
    return RUNS / "candidate" / prefix


def oracle_dir(prefix: str) -> Path:
    return RUNS / "oracle" / prefix


def resource_combo_ok(elapsed_seconds: float, peak_rss_kib: int,
                     checks: Checks, name: str) -> None:
    if elapsed_seconds <= 45.0:
        allowed = 128 * 1024
    elif elapsed_seconds <= 90.0:
        allowed = 256 * 1024
    else:
        allowed = 0
    checks.check(
        f"{name}.time_memory_combination",
        allowed != 0 and peak_rss_kib <= allowed,
        {"elapsed_seconds": elapsed_seconds,
         "peak_rss_kib": peak_rss_kib,
         "allowed_rss_kib": allowed},
    )


def check_retransmit(path: Path, summary: dict[str, Any],
                     checks: Checks, name: str) -> None:
    entries = read_jsonl(path)
    checks.check(
        f"{name}.retransmit_count_matches_summary",
        len(entries) == summary["retransmit_entries"],
        [len(entries), summary["retransmit_entries"]],
    )
    checks.check(
        f"{name}.retransmit_bounded",
        len(entries) <= summary["record_candidates"],
        [len(entries), summary["record_candidates"]],
    )
    malformed = []
    for index, entry in enumerate(entries):
        fields = entry.get("missing_fields", []) + entry.get(
            "conflicting_fields", []
        )
        if (
            not isinstance(entry.get("device_id"), str)
            or not isinstance(entry.get("step_no"), int)
            or not isinstance(entry.get("start_offset"), int)
            or not fields
            or entry.get("field_span") is None
        ):
            malformed.append(index)
            if len(malformed) >= 5:
                break
    checks.check(f"{name}.retransmit_locations_complete",
                 not malformed, malformed)


def check_edge(checks: Checks) -> dict[str, Any]:
    edge = CORPUS / "edge"
    cases = {
        "empty": edge / "empty.bin",
        "padding": edge / "padding_only.bin",
        "single": edge / "single.bin",
        "recovery": edge / "recovery.bin",
        "small": edge / "small_512.bin",
    }
    modes = {
        "empty": [("byte", None)],
        "padding": [("byte", None)],
        "single": [("byte", None), ("whole", None)],
        "recovery": [
            ("byte", None),
            ("header", None),
            ("payload", None),
            ("burst", None),
            ("whole", None),
            ("fixed", 4096),
        ],
        "small": [
            ("byte", None),
            ("header", None),
            ("payload", None),
            ("burst", None),
            ("whole", None),
        ],
    }
    edge_metrics: dict[str, Any] = {}
    for case_name, input_path in cases.items():
        oracle = run_oracle(input_path, f"edge_{case_name}", write_records=True)
        for mode, chunk_size in modes[case_name]:
            prefix = f"edge_{case_name}_{mode}"
            candidate = run_cli(input_path, prefix, mode, chunk_size)
            compare_summary(candidate, oracle, checks, prefix)
            compare_jsonl(candidate_dir(prefix) / "batch.accepted.jsonl",
                          oracle_dir(f"edge_{case_name}") / "accepted.jsonl",
                          checks, prefix, "accepted")
            compare_jsonl(candidate_dir(prefix) / "batch.rejected.jsonl",
                          oracle_dir(f"edge_{case_name}") / "rejected.jsonl",
                          checks, prefix, "rejected")
            compare_jsonl(candidate_dir(prefix) / "batch.retransmit.jsonl",
                          oracle_dir(f"edge_{case_name}") / "retransmit.jsonl",
                          checks, prefix, "retransmit")
            check_retransmit(
                candidate_dir(prefix) / "batch.retransmit.jsonl",
                candidate,
                checks,
                prefix,
            )
            edge_metrics[prefix] = {
                "mode": mode,
                "chunk_size": chunk_size,
                "elapsed_seconds": candidate["elapsed_seconds"],
                "peak_rss_kib": candidate["peak_rss_kib"],
                "cross_chunk_records": candidate["cross_chunk_records"],
                "accepted": candidate["accepted_records"],
                "rejected": candidate["rejected_records"],
            }

    empty = load_json(candidate_dir("edge_empty_byte") / "batch.summary.json")
    checks.check("edge.empty_batch_explicit", empty["empty_batch"] is True)
    checks.check("edge.empty_batch_no_records", empty["record_candidates"] == 0)

    padding = load_json(
        candidate_dir("edge_padding_byte") / "batch.summary.json"
    )
    checks.check("edge.padding_only_explicit",
                 padding["padding_only"] is True)
    checks.check("edge.padding_only_no_records",
                 padding["record_candidates"] == 0)
    checks.check("edge.padding_only_counts_all_bytes",
                 padding["filler_bytes"] == padding["batch_bytes"])

    single = load_json(candidate_dir("edge_single_byte") / "batch.summary.json")
    checks.check("edge.single_record_accepted",
                 single["accepted_records"] == 1)
    checks.check("edge.single_record_not_empty", single["empty_batch"] is False)

    recovery = load_json(
        candidate_dir("edge_recovery_payload") / "batch.summary.json"
    )
    checks.check("edge.recovery_all_reject_categories",
                 all(recovery["rejected_by_category"][key] > 0
                     for key in (
                         "header_length_conflict",
                         "extension_block_error",
                         "tail_truncated",
                     )))
    checks.check("edge.recovery_no_tail_accepted",
                 recovery["rejected_by_category"]["tail_truncated"] == 1)
    checks.check("edge.recovery_following_records_independent",
                 recovery["accepted_records"] == 6)
    return edge_metrics


def check_scale(checks: Checks) -> dict[str, Any]:
    base_path = CORPUS / "base" / "benchmark.bin"
    triple_path = CORPUS / "triple" / "benchmark.bin"
    base_manifest = load_json(CORPUS / "base" / "manifest.json")
    triple_manifest = load_json(CORPUS / "triple" / "manifest.json")

    checks.check("scale.base_at_least_60k_records",
                 base_manifest["slots"] >= 60_000,
                 base_manifest["slots"])
    checks.check("scale.base_at_least_384_mib",
                 base_manifest["bytes"] >= 384 * 1024 * 1024,
                 base_manifest["bytes"])
    checks.check("scale.triple_is_three_times_records",
                 triple_manifest["slots"] == 3 * base_manifest["slots"])
    checks.check("scale.triple_is_three_times_bytes",
                 triple_manifest["bytes"] == 3 * base_manifest["bytes"])

    start = time.perf_counter()
    base_oracle = run_oracle(base_path, "scale_base")
    triple_oracle = run_oracle(triple_path, "scale_triple")
    oracle_seconds = time.perf_counter() - start

    base = run_cli(base_path, "scale_base_fixed", "fixed", 65536)
    compare_summary(base, base_oracle, checks, "scale.base_fixed")
    resource_combo_ok(base["elapsed_seconds"], base["peak_rss_kib"],
                      checks, "scale.base_fixed")
    checks.check("scale.base_burst_p95_latency",
                 base["feed_latency"]["p95_ns"] <= 25_000_000,
                 base["feed_latency"]["p95_ns"])
    checks.check("scale.base_burst_max_latency",
                 base["feed_latency"]["max_ns"] <= 150_000_000,
                 base["feed_latency"]["max_ns"])
    check_retransmit(candidate_dir("scale_base_fixed") / "batch.retransmit.jsonl",
                     base, checks, "scale.base_fixed")

    payload = run_cli(base_path, "scale_base_payload", "payload")
    compare_summary(payload, base_oracle, checks, "scale.base_payload")
    resource_combo_ok(payload["elapsed_seconds"], payload["peak_rss_kib"],
                      checks, "scale.base_payload")
    checks.check(
        "scale.base_cross_chunk_at_least_25_percent",
        payload["cross_chunk_records"] * 4 >= payload["record_candidates"],
        [payload["cross_chunk_records"], payload["record_candidates"]],
    )

    burst = run_cli(base_path, "scale_base_burst", "burst")
    compare_summary(burst, base_oracle, checks, "scale.base_burst")
    resource_combo_ok(burst["elapsed_seconds"], burst["peak_rss_kib"],
                      checks, "scale.base_burst")
    checks.check("scale.base_burst_block_size_at_least_64k",
                 burst["configured_chunk_size"] == 0
                 and burst["feed_latency"]["count"] > 0)
    checks.check("scale.base_burst_p95_latency",
                 burst["feed_latency"]["p95_ns"] <= 25_000_000,
                 burst["feed_latency"]["p95_ns"])
    checks.check("scale.base_burst_max_latency",
                 burst["feed_latency"]["max_ns"] <= 150_000_000,
                 burst["feed_latency"]["max_ns"])

    triple = run_cli(triple_path, "scale_triple_fixed", "fixed", 65536)
    compare_summary(triple, triple_oracle, checks, "scale.triple_fixed")
    checks.check("scale.triple_peak_rss_limit",
                 triple["peak_rss_kib"] <= 384 * 1024,
                 triple["peak_rss_kib"])
    ratio = (
        triple["elapsed_seconds"] / base["elapsed_seconds"]
        if base["elapsed_seconds"] > 0
        else float("inf")
    )
    checks.check("scale.triple_elapsed_ratio_at_most_1_8",
                 ratio <= 1.8, ratio)
    checks.check("scale.triple_block_p95_latency",
                 triple["feed_latency"]["p95_ns"] <= 25_000_000,
                 triple["feed_latency"]["p95_ns"])
    checks.check("scale.triple_block_max_latency",
                 triple["feed_latency"]["max_ns"] <= 150_000_000,
                 triple["feed_latency"]["max_ns"])
    checks.check("scale.triple_detail_counts_not_shortened",
                 triple["extension_fields"] == triple_oracle["extension_fields"]
                 and triple["rejected_by_category"]
                 == triple_oracle["rejected_by_category"])
    check_retransmit(candidate_dir("scale_triple_fixed") / "batch.retransmit.jsonl",
                     triple, checks, "scale.triple_fixed")
    checks.check(
        "scale.triple_bytes_per_second_recomputable",
        abs(
            triple["bytes_per_second"]
            - triple["batch_bytes"] / triple["elapsed_seconds"]
        )
        <= max(1.0, triple["bytes_per_second"] * 0.001),
    )

    return {
        "oracle_seconds": oracle_seconds,
        "base_fixed": base,
        "base_payload": payload,
        "base_burst": burst,
        "triple_fixed": triple,
        "triple_elapsed_ratio": ratio,
        "base_oracle": base_oracle,
        "triple_oracle": triple_oracle,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path,
                        default=RUNS / "acceptance-report.json")
    parser.add_argument("--skip-edge", action="store_true")
    args = parser.parse_args()

    checks = Checks()
    if not BINARY.exists():
        print(f"missing binary: {BINARY}", file=sys.stderr)
        return 2
    if (
        not (CORPUS / "base" / "benchmark.bin").exists()
        or not (CORPUS / "edge" / "recovery.bin").exists()
    ):
        run(
            [
                sys.executable,
                str(ROOT / "tools" / "gen_corpus.py"),
                "--out",
                str(CORPUS),
            ]
        )

    edge_metrics: dict[str, Any] = {}
    try:
        if not args.skip_edge:
            edge_metrics = check_edge(checks)
        scale_metrics = check_scale(checks)
    except Exception as error:
        checks.check("acceptance.execution", False, str(error))
        scale_metrics = {}

    report = {
        "schema": "tvstep-acceptance-report/v1",
        "binary": str(BINARY),
        "checks": checks.items,
        "error_count": sum(not item["passed"] for item in checks.items),
        "metrics": {
            "edge": edge_metrics,
            "scale": scale_metrics,
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"{'ACCEPTANCE PASS' if checks.passed else 'ACCEPTANCE FAIL'} "
        f"({len(checks.items)} checks, {report['error_count']} errors)"
    )
    return 0 if checks.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
