#!/usr/bin/env python3
"""End-to-end acceptance gate using the independent Python oracle."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from collections import Counter
from pathlib import Path
from typing import Any, Iterator

import oracle


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def run_ingest(binary: Path, input_path: Path, prefix: Path) -> dict[str, Any]:
    prefix.parent.mkdir(parents=True, exist_ok=True)
    for suffix in (
        ".wxa",
        ".wxi",
        ".wxf",
        ".offsets.jsonl",
        ".dispositions.jsonl",
        ".revisions.jsonl",
        ".summary.json",
    ):
        path = Path(str(prefix) + suffix)
        if path.exists():
            path.unlink()
    began = time.monotonic()
    completed = subprocess.run(
        [
            str(binary),
            "ingest",
            "--input",
            str(input_path),
            "--output",
            str(prefix),
            "--no-fsync",
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    wall_ns = int((time.monotonic() - began) * 1e9)
    if completed.returncode != 0:
        raise RuntimeError(
            f"ingest failed for {input_path}: {completed.stderr.strip()}"
        )
    summary_path = Path(str(prefix) + ".summary.json")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["measured_wall_ns"] = wall_ns
    return summary


def expected_stream(
    input_path: Path, replay: list[oracle.ExpectedArrival] | None = None
) -> Iterator[oracle.ExpectedArrival]:
    offset = 0
    frame_ordinal = 0
    for sequence, source in enumerate(iter_jsonl(input_path)):
        item = oracle.expect_one(source, sequence)
        if item.decision == oracle.DECISION_ARCHIVED:
            item.offset = offset
            item.length = oracle.FRAME_HEADER_SIZE + len(item.body)
            item.frame_ordinal = frame_ordinal
            item.payload_crc32 = oracle.zlib.crc32(item.body) & 0xFFFFFFFF
            offset += item.length
            frame_ordinal += 1
        if replay is not None:
            replay.append(item)
        yield item


def summarize_expected(input_path: Path) -> dict[str, int]:
    counts = Counter()
    categories = Counter()
    for source in iter_jsonl(input_path):
        item = oracle.expect_one(source, 0)
        counts[item.decision] += 1
        counts[f"reason:{item.reason}"] += 1
        categories[str(source.get("category", "regular"))] += 1
    counts["categories"] = len(categories)
    return dict(counts)


def compare_summary(
    summary: dict[str, Any], expected_counts: dict[str, int]
) -> list[str]:
    errors: list[str] = []
    expected_archived = expected_counts.get(oracle.DECISION_ARCHIVED, 0)
    expected_pending = expected_counts.get(oracle.DECISION_PENDING, 0)
    expected_rejected = expected_counts.get(oracle.DECISION_REJECTED, 0)
    expected_total = expected_archived + expected_pending + expected_rejected
    comparisons = [
        ("arrivals", expected_total),
        ("archived", expected_archived),
        ("pending_continuation", expected_pending),
        ("rejected_uncodable", expected_rejected),
    ]
    for name, expected in comparisons:
        if summary.get(name) != expected:
            errors.append(f"summary {name}={summary.get(name)} expected {expected}")
    return errors


def compare_revision_report(
    revisions_path: Path,
    expected: list[oracle.ExpectedArrival],
) -> list[str]:
    errors: list[str] = []
    actual: dict[str, dict[str, Any]] = {}
    for group in iter_jsonl(revisions_path):
        message_id = group.get("message_id")
        if message_id in actual:
            errors.append(f"duplicate revision group {message_id}")
        actual[str(message_id)] = group
    expected_groups = oracle.revision_choices(expected)
    if set(actual) != set(expected_groups):
        errors.append(
            f"revision group set differs: actual-only={sorted(set(actual)-set(expected_groups))[:4]} "
            f"expected-only={sorted(set(expected_groups)-set(actual))[:4]}"
        )
    for message_id, choice in expected_groups.items():
        group = actual.get(message_id)
        if group is None:
            continue
        scalar_checks = [
            ("accepted_arrival_seq", choice.accepted.sequence),
            ("accepted_revision", choice.accepted_revision),
            ("accepted_revision_class", choice.accepted_class),
            ("revision_presence", choice.revision_presence),
            ("first_arrival_seq", choice.first_arrival_seq),
            ("arrival_count", len(choice.ownership)),
        ]
        for key, expected_value in scalar_checks:
            if group.get(key) != expected_value:
                errors.append(
                    f"{message_id}: {key}={group.get(key)} expected {expected_value}"
                )
        arrivals = {
            int(item[0]): item for item in group.get("arrivals", [])
        }
        if set(arrivals) != set(choice.ownership):
            errors.append(f"{message_id}: revision arrival set differs")
            continue
        for sequence, ownership in choice.ownership.items():
            actual_item = arrivals[sequence]
            actual_ownership = (
                oracle.OWNERSHIP_CODES[actual_item[2]]
                if 0 <= int(actual_item[2]) < len(oracle.OWNERSHIP_CODES)
                else f"code:{actual_item[2]}"
            )
            if actual_ownership != ownership:
                errors.append(
                    f"{message_id}/{sequence}: ownership "
                    f"{actual_ownership} != {ownership}"
                )
            expected_effect = 1 if sequence == choice.accepted.sequence else 0
            if int(actual_item[3]) != expected_effect:
                errors.append(
                    f"{message_id}/{sequence}: readback effect mismatch"
                )
    return errors


def random_read_checks(
    binary: Path,
    prefix: Path,
    expected: list[oracle.ExpectedArrival],
    limit: int,
) -> list[str]:
    errors: list[str] = []
    archived = [item for item in expected if item.decision == oracle.DECISION_ARCHIVED]
    if not archived:
        return errors
    if len(archived) <= limit:
        selection = archived
    else:
        indexes = {
            0,
            len(archived) - 1,
            len(archived) // 2,
            limit // 2,
            len(archived) - 2,
        }
        step = max(1, len(archived) // max(1, limit // 2))
        indexes.update(range(0, len(archived), step))
        selection = [archived[i] for i in sorted(indexes)[:limit]]
    for item in selection:
        completed = subprocess.run(
            [
                str(binary),
                "read",
                "--archive",
                str(prefix) + ".wxa",
                "--arrival-index",
                str(prefix) + ".wxi",
                "--arrival",
                str(item.sequence),
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            errors.append(
                f"read seq {item.sequence} failed: {completed.stderr.strip()}"
            )
            continue
        result = json.loads(completed.stdout)
        if result["body"] != item.body.decode("utf-8"):
            errors.append(f"read seq {item.sequence}: body differs")
        if result["offset"] != item.offset or result["length"] != item.length:
            errors.append(f"read seq {item.sequence}: interval differs")
        parsed = item.parsed
        assert parsed is not None
        expected_fields = {
            "time_ddhhmm": parsed.values.get("time_ddhhmm"),
            "wind_direction_deg": parsed.values.get("wind_direction_deg"),
            "wind_speed_x10": parsed.values.get("wind_speed_x10"),
            "wind_gust_x10": parsed.values.get("wind_gust_x10"),
            "visibility_scaled": parsed.values.get("visibility_scaled"),
            "qnh_scaled": parsed.values.get("qnh_scaled"),
        }
        if result["fields"] != expected_fields:
            errors.append(f"read seq {item.sequence}: fields differ")
    return errors


def export_offsets_check(
    binary: Path, prefix: Path, expected: list[oracle.ExpectedArrival]
) -> list[str]:
    errors: list[str] = []
    export_path = Path(str(prefix) + ".offsets.jsonl")
    if export_path.exists():
        export_path.unlink()
    before = Path(str(prefix) + ".wxa").read_bytes()
    completed = subprocess.run(
        [
            str(binary),
            "export-offsets",
            "--arrival-index",
            str(prefix) + ".wxi",
            "--output",
            str(export_path),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode != 0:
        return [f"export-offsets failed: {completed.stderr.strip()}"]
    if Path(str(prefix) + ".wxa").read_bytes() != before:
        errors.append("export-offsets rewrote the archive")
    actual = list(iter_jsonl(export_path))
    wanted = [
        {
            "f": item.frame_ordinal,
            "a": item.sequence,
            "o": item.offset,
            "l": item.length,
        }
        for item in expected
        if item.decision == oracle.DECISION_ARCHIVED
    ]
    if actual != wanted:
        errors.append(
            f"exported offset table differs: {len(actual)} vs {len(wanted)} rows"
        )
    return errors


def verify_set(
    binary: Path,
    name: str,
    input_path: Path,
    prefix: Path,
    *,
    verify_revisions: bool,
    read_limit: int,
) -> tuple[dict[str, Any], list[str], dict[str, int]]:
    errors: list[str] = []
    summary = run_ingest(binary, input_path, prefix)
    counts = summarize_expected(input_path)
    errors.extend(compare_summary(summary, counts))

    replay: list[oracle.ExpectedArrival] | None = [] if verify_revisions else None
    stream = expected_stream(input_path, replay)
    stream_errors = oracle.verify_hex_archive(
        Path(str(prefix) + ".wxa"),
        Path(str(prefix) + ".wxi"),
        Path(str(prefix) + ".wxf"),
        stream,
    )
    errors.extend(stream_errors)

    if replay is not None:
        errors.extend(
            compare_revision_report(Path(str(prefix) + ".revisions.jsonl"), replay)
        )
        errors.extend(
            random_read_checks(binary, prefix, replay, read_limit)
        )
        expected_groups = len(oracle.revision_choices(replay))
        if summary.get("distinct_messages") != expected_groups:
            errors.append(
                f"distinct_messages={summary.get('distinct_messages')} "
                f"expected {expected_groups}"
            )
    return summary, errors, counts


def median_summary(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    ordered = sorted(summaries, key=lambda item: item["elapsed_ns"])
    return ordered[len(ordered) // 2]


def benchmark_rounds(
    binary: Path,
    base_input: Path,
    triple_input: Path,
    run_root: Path,
    rounds: int,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    base_rounds: list[dict[str, Any]] = []
    triple_rounds: list[dict[str, Any]] = []
    raw_rounds: list[dict[str, Any]] = []
    for round_index in range(rounds):
        base = run_ingest(binary, base_input, run_root / "bench_base")
        triple = run_ingest(binary, triple_input, run_root / "bench_triple")
        base_rounds.append(base)
        triple_rounds.append(triple)
        raw_rounds.append(
            {
                "round": round_index,
                "base_elapsed_ns": base["elapsed_ns"],
                "triple_elapsed_ns": triple["elapsed_ns"],
                "base_max_append_ns": base["max_append_ns"],
                "triple_max_append_ns": triple["max_append_ns"],
                "base_peak_rss_kib": base["peak_rss_kib"],
                "triple_peak_rss_kib": triple["peak_rss_kib"],
            }
        )
    return median_summary(base_rounds), median_summary(triple_rounds), raw_rounds


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--skip-large", action="store_true")
    parser.add_argument("--bench-rounds", type=int, default=3)
    args = parser.parse_args()

    root = args.root.resolve()
    binary = (args.binary or root / "build" / "wxarchive").resolve()
    corpus = (args.corpus or root / "artifacts" / "corpus").resolve()
    report_path = (
        args.report or root / "artifacts" / "runs" / "acceptance-report.json"
    ).resolve()
    run_root = root / "artifacts" / "runs"
    run_root.mkdir(parents=True, exist_ok=True)
    if not binary.exists():
        raise SystemExit(f"missing binary: {binary}")

    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    metrics: dict[str, Any] = {}

    edge_input = corpus / "edge" / "arrivals.jsonl"
    if edge_input.exists():
        edge_summary, edge_errors, edge_counts = verify_set(
            binary,
            "edge",
            edge_input,
            run_root / "edge",
            verify_revisions=True,
            read_limit=64,
        )
        checks.append(
            {
                "name": "edge_fields_offsets_revisions",
                "passed": not edge_errors,
                "details": edge_errors[:40],
            }
        )
        errors.extend(edge_errors)
        if replay := [
            oracle.expect_one(source, sequence)
            for sequence, source in enumerate(iter_jsonl(edge_input))
        ]:
            offset = 0
            frame_ordinal = 0
            for item in replay:
                if item.decision == oracle.DECISION_ARCHIVED:
                    item.offset = offset
                    item.length = oracle.FRAME_HEADER_SIZE + len(item.body)
                    item.frame_ordinal = frame_ordinal
                    offset += item.length
                    frame_ordinal += 1
            offset_errors = export_offsets_check(
                binary, run_root / "edge", replay
            )
            checks.append(
                {
                    "name": "offset_export_without_archive_rewrite",
                    "passed": not offset_errors,
                    "details": offset_errors,
                }
            )
            errors.extend(offset_errors)
        metrics["edge"] = edge_summary
        metrics["edge_categories"] = edge_counts

    base_summary = triple_summary = None
    base_input = triple_input = None
    if not args.skip_large and not args.quick:
        base_input = corpus / "scale_base" / "arrivals.jsonl"
        triple_input = corpus / "scale_triple" / "arrivals.jsonl"
        if base_input.exists():
            base_summary, base_errors = verify_set(
                binary,
                "scale_base",
                base_input,
                run_root / "scale_base",
                verify_revisions=False,
                read_limit=20,
            )[:2]
            checks.append(
                {
                    "name": "scale_base_fields_offsets",
                    "passed": not base_errors,
                    "details": base_errors[:40],
                }
            )
            errors.extend(base_errors)
            metrics["scale_base_verified"] = base_summary
        if triple_input.exists():
            triple_summary, triple_errors = verify_set(
                binary,
                "scale_triple",
                triple_input,
                run_root / "scale_triple",
                verify_revisions=False,
                read_limit=20,
            )[:2]
            checks.append(
                {
                    "name": "scale_triple_fields_offsets",
                    "passed": not triple_errors,
                    "details": triple_errors[:40],
                }
            )
            errors.extend(triple_errors)
            metrics["scale_triple_verified"] = triple_summary

    if (base_input is not None and base_input.exists() and
            triple_input is not None and triple_input.exists()):
        if args.bench_rounds < 1:
            raise SystemExit("--bench-rounds must be at least 1")
        base_summary, triple_summary, raw_rounds = benchmark_rounds(
            binary,
            base_input,
            triple_input,
            run_root,
            args.bench_rounds,
        )
        metrics["scale_base"] = base_summary
        metrics["scale_triple"] = triple_summary
        metrics["performance_rounds"] = raw_rounds
        metrics["benchmark_selection"] = (
            f"median_elapsed_of_{args.bench_rounds}_fresh_process_rounds"
        )

    if base_summary is not None:
        performance_errors: list[str] = []
        if base_summary["completed_per_second"] < 45:
            performance_errors.append("base throughput below 45 arrivals/s")
        if base_summary["max_append_ns"] > 2_000_000:
            performance_errors.append("base max append latency above 2 ms")
        if base_summary["peak_rss_kib"] > 256 * 1024:
            performance_errors.append("base peak RSS above 256 MiB")
        if triple_summary is not None:
            if triple_summary["completed_per_second"] < 45:
                performance_errors.append("triple throughput below 45 arrivals/s")
            if triple_summary["max_append_ns"] > 2_000_000:
                performance_errors.append("triple max append latency above 2 ms")
            if triple_summary["peak_rss_kib"] > 256 * 1024:
                performance_errors.append("triple peak RSS above 256 MiB")
            time_ratio = triple_summary["elapsed_ns"] / max(
                1, base_summary["elapsed_ns"]
            )
            rss_ratio = triple_summary["peak_rss_kib"] / max(
                1, base_summary["peak_rss_kib"]
            )
            if time_ratio > 3.2:
                performance_errors.append(
                    f"triple elapsed ratio {time_ratio:.3f} above 3.2"
                )
            if rss_ratio > 2.2:
                performance_errors.append(
                    f"triple RSS ratio {rss_ratio:.3f} above 2.2"
                )
            metrics["time_ratio"] = time_ratio
            metrics["rss_ratio"] = rss_ratio
        checks.append(
            {
                "name": "throughput_latency_memory_scaling",
                "passed": not performance_errors,
                "details": performance_errors,
            }
        )
        errors.extend(performance_errors)

    report = {
        "schema": "wx-acceptance-report/v1",
        "root": str(root),
        "binary": str(binary),
        "corpus": str(corpus),
        "passed": not errors,
        "error_count": len(errors),
        "errors": errors[:200],
        "checks": checks,
        "metrics": metrics,
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
