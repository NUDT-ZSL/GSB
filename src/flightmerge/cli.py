"""Command line interface for generation, training, and acceptance checks."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import report
from .canonical import canonicalize_transactions
from .io import atomic_write_json, load_transactions
from .observability import (
    DEFAULT_CAPACITY,
    PeakRSSMonitor,
    observations_summary,
    read_observations,
    record_observation,
    stage_observation,
)
from .synthetic import (
    GeneratorConfig,
    duplicate_ratio_tag,
    generate_to_npz,
    generate_transactions,
    remix_arrivals,
)
from .training import TrainingResult, run_batch_reference, run_partition_merge
from .types import ALLOWED_PARTITIONS, ALLOWED_WINDOWS, MergeConfig, SegmentTransaction


def _ratio_from_transactions(transactions: list[SegmentTransaction]) -> float:
    unique = len({txn.segment_id for txn in transactions})
    total = len(transactions)
    return (total - unique) / max(total, 1)


def _write_reference_only(path: Path, reference: TrainingResult) -> None:
    atomic_write_json(
        path,
        {
            "mode": reference.mode,
            "batch_fingerprint": reference.batch_fingerprint,
            "config": {
                "seed": int(reference.config.seed),
                "learning_rate": float(reference.config.learning_rate),
                "feature_dim": int(reference.config.feature_dim),
            },
            "counts": {
                "unique_segments": int(reference.batch.unique_segment_count),
                "train_segments": int(reference.train_segment_count),
                "duplicates": int(reference.batch.duplicate_transaction_count),
            },
            "segment_scores": [report.segment_score_dict(output) for output in reference.outputs],
            "parameter_update_summary": report.parameter_summary_dict(reference.parameters),
            "result_digest": report.result_digest(reference),
        },
    )


def _merge_config_from_args(args: argparse.Namespace) -> MergeConfig:
    return MergeConfig(
        window_length=args.window_length,
        partitions=args.partitions,
        seed=args.seed,
        learning_rate=args.learning_rate,
        feature_dim=args.feature_dim,
        max_observation_records=args.observation_records,
    )


def _deterministic_check(
    transactions: list[SegmentTransaction],
    config: MergeConfig,
    reference: TrainingResult,
    first: TrainingResult,
) -> tuple[bool, str, str]:
    second = run_partition_merge(transactions, config)
    first_digest = report.result_digest(first)
    second_digest = report.result_digest(second)
    first_ledger = report.build_ledger_records(first, reference=reference)
    second_ledger = report.build_ledger_records(second, reference=reference)
    return (
        first_digest == second_digest and report.ledger_digest(first_ledger) == report.ledger_digest(second_ledger),
        second_digest,
        report.ledger_digest(second_ledger),
    )


def command_generate(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        segments=args.segments,
        seed=args.seed,
        min_steps=args.min_steps,
        max_steps=args.max_steps,
        min_entries=args.min_entries,
        max_entries=args.max_entries,
        feature_dim=args.feature_dim,
        total_entries_cap=args.entries_cap,
        duplicate_ratio=args.duplicates,
        arrival_mode=args.arrival,
        include_boundaries=not args.no_boundaries,
    )
    output = Path(args.out)
    metadata = generate_to_npz(str(output), config)
    manifest_path = Path(args.manifest) if args.manifest else output.with_suffix(".manifest.json")
    atomic_write_json(manifest_path, metadata)
    print(json.dumps({"telemetry": str(output), "manifest": str(manifest_path), "counts": metadata["counts"]}, ensure_ascii=False))
    return 0


def command_reference(args: argparse.Namespace) -> int:
    transactions = load_transactions(args.input, feature_dim=args.feature_dim)
    config = MergeConfig(
        window_length=args.window_length,
        partitions=args.partitions,
        seed=args.seed,
        learning_rate=args.learning_rate,
        feature_dim=args.feature_dim,
    )
    started = time.perf_counter()
    reference = run_batch_reference(transactions, config)
    wall_ms = (time.perf_counter() - started) * 1000.0
    _write_reference_only(Path(args.out), reference)
    print(
        json.dumps(
            {
                "out": args.out,
                "train_segments": reference.train_segment_count,
                "wall_ms": wall_ms,
                "result_digest": report.result_digest(reference),
            },
            ensure_ascii=False,
        )
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    transactions = load_transactions(args.input, feature_dim=args.feature_dim)
    config = _merge_config_from_args(args)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)

    monitor = PeakRSSMonitor().start()
    ref_started = time.perf_counter()
    reference = run_batch_reference(transactions, config)
    reference_wall_ms = (time.perf_counter() - ref_started) * 1000.0
    merge_started = time.perf_counter()
    merged = run_partition_merge(transactions, config)
    merge_wall_ms = (time.perf_counter() - merge_started) * 1000.0

    deterministic_equal: bool | None = None
    repeat_digest: str | None = None
    repeat_ledger_digest: str | None = None
    if args.repeat_check:
        deterministic_equal, repeat_digest, repeat_ledger_digest = _deterministic_check(
            transactions, config, reference, merged
        )

    comparison = report.compare_results(reference, merged)
    ratio = _ratio_from_transactions(transactions)
    admission = report.build_admission(
        reference=reference,
        merged=merged,
        comparison=comparison,
        reference_wall_ms=reference_wall_ms,
        merge_wall_ms=merge_wall_ms,
        peak_rss_mib=monitor.peak_rss_mib,
        deterministic_repeat_equal=deterministic_equal,
        repeat_digest=repeat_digest,
        duplicate_ratio_tag=duplicate_ratio_tag(ratio),
    )
    if repeat_ledger_digest is not None:
        admission["determinism"]["repeat_ledger_digest"] = repeat_ledger_digest
        admission["determinism"]["first_ledger_digest"] = report.ledger_digest(
            report.build_ledger_records(merged, reference=reference)
        )

    artifacts = report.write_result_bundle(
        output,
        reference=reference,
        merged=merged,
        comparison=comparison,
        admission=admission,
        config=config,
    )
    peak_rss_mib = monitor.stop()
    disk_bytes = sum(
        path.stat().st_size for path in output.glob("*") if path.is_file()
    )
    admission = report.build_admission(
        reference=reference,
        merged=merged,
        comparison=comparison,
        reference_wall_ms=reference_wall_ms,
        merge_wall_ms=merge_wall_ms,
        peak_rss_mib=peak_rss_mib,
        disk_bytes=disk_bytes,
        deterministic_repeat_equal=deterministic_equal,
        repeat_digest=repeat_digest,
        duplicate_ratio_tag=duplicate_ratio_tag(ratio),
    )
    if repeat_ledger_digest is not None:
        admission["determinism"]["repeat_ledger_digest"] = repeat_ledger_digest
        admission["determinism"]["first_ledger_digest"] = report.ledger_digest(
            report.build_ledger_records(merged, reference=reference)
        )
    atomic_write_json(output / "admission.json", admission)
    observation = stage_observation(
        window_length=config.window_length,
        partitions=config.partitions,
        duplicate_ratio_tag=duplicate_ratio_tag(ratio),
        status=admission["status"],
        result_digest=report.result_digest(merged),
        batch_fingerprint=merged.batch_fingerprint,
        reference_ms=reference_wall_ms,
        merge_ms=merge_wall_ms,
        peak_rss_mib=peak_rss_mib,
        disk_bytes=disk_bytes,
        stage_timings_ms=merged.timings_ms,
        actual_train_segments=merged.train_segment_count,
        rejected_segments=admission["counts"]["rejected_segments"],
        wall_time_ratio=merge_wall_ms / max(reference_wall_ms, 1e-9),
    )
    observations = record_observation(
        output / "observations.json",
        observation,
        capacity=args.observation_records,
    )
    atomic_write_json(output / "observations_readback.json", observations_summary(
        output / "observations.json",
        capacity=args.observation_records,
    ))
    print(
        json.dumps(
            {
                "status": admission["status"],
                "out": str(output),
                "artifacts": artifacts,
                "checks": admission["checks"],
                "resource": admission["resource"],
                "counts": admission["counts"],
                "result_digest": report.result_digest(merged),
            },
            ensure_ascii=False,
        )
    )
    return 0 if admission["status"] == "accepted" else 2


def command_verify(args: argparse.Namespace) -> int:
    input_transactions = load_transactions(args.input, feature_dim=args.feature_dim)
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=True)
    observation_path = output / "observations.json"

    unique_transactions = remix_arrivals(
        input_transactions,
        duplicate_ratio=0.0,
        arrival_mode="report",
        seed=args.seed + 101,
    )
    reference_config = MergeConfig(
        window_length=args.windows[0],
        partitions=args.partitions[0],
        seed=args.seed,
        learning_rate=args.learning_rate,
        feature_dim=args.feature_dim,
        max_observation_records=args.observation_records,
    )
    monitor = PeakRSSMonitor().start()
    ref_started = time.perf_counter()
    reference = run_batch_reference(unique_transactions, reference_config)
    reference_wall_ms = (time.perf_counter() - ref_started) * 1000.0

    runs: list[dict[str, Any]] = []
    failure_count = 0
    for ratio in args.ratios:
        variant = remix_arrivals(
            unique_transactions,
            duplicate_ratio=ratio,
            arrival_mode="shuffled",
            seed=args.seed + int(round(ratio * 1000)) + 17,
        )
        actual_ratio = _ratio_from_transactions(variant)
        for window_length in args.windows:
            for partitions in args.partitions:
                config = MergeConfig(
                    window_length=window_length,
                    partitions=partitions,
                    seed=args.seed,
                    learning_rate=args.learning_rate,
                    feature_dim=args.feature_dim,
                    max_observation_records=args.observation_records,
                )
                run_started = time.perf_counter()
                merged = run_partition_merge(variant, config)
                merge_wall_ms = (time.perf_counter() - run_started) * 1000.0
                peak_rss_mib = monitor.peak_rss_mib
                comparison = report.compare_results(reference, merged)
                admission = report.build_admission(
                    reference=reference,
                    merged=merged,
                    comparison=comparison,
                    reference_wall_ms=reference_wall_ms,
                    merge_wall_ms=merge_wall_ms,
                    peak_rss_mib=peak_rss_mib,
                    duplicate_ratio_tag=duplicate_ratio_tag(actual_ratio),
                )
                if admission["status"] != "accepted":
                    failure_count += 1
                run_record = {
                    "window_length": window_length,
                    "partitions": partitions,
                    "duplicate_ratio_tag": duplicate_ratio_tag(actual_ratio),
                    "status": admission["status"],
                    "max_logit_relative_error": comparison["segment_outputs"]["max_logit_relative_error"],
                    "max_probability_relative_error": comparison["segment_outputs"]["max_probability_relative_error"],
                    "max_parameter_relative_error": comparison["parameter_update"]["max_component_relative_error"],
                    "gradient_mismatch_segment_count": comparison["gradient_accounting"]["mismatch_segment_count"],
                    "wall_time_ratio": admission["resource"]["wall_time_ratio"],
                    "peak_rss_mib": admission["resource"]["peak_rss_mib"],
                    "result_digest": report.result_digest(merged),
                    "failed_checks": [name for name, passed in admission["checks"].items() if not passed],
                }
                runs.append(run_record)
                record_observation(
                    observation_path,
                    stage_observation(
                        window_length=window_length,
                        partitions=partitions,
                        duplicate_ratio_tag=duplicate_ratio_tag(actual_ratio),
                        status=admission["status"],
                        result_digest=run_record["result_digest"],
                        batch_fingerprint=merged.batch_fingerprint,
                        reference_ms=reference_wall_ms,
                        merge_ms=merge_wall_ms,
                        peak_rss_mib=peak_rss_mib,
                        stage_timings_ms=merged.timings_ms,
                        actual_train_segments=merged.train_segment_count,
                        rejected_segments=admission["counts"]["rejected_segments"],
                        wall_time_ratio=run_record["wall_time_ratio"],
                    ),
                    capacity=args.observation_records,
                )

    final_peak = monitor.stop()
    max_logit_error = max((run["max_logit_relative_error"] for run in runs), default=0.0)
    max_parameter_error = max((run["max_parameter_relative_error"] for run in runs), default=0.0)
    max_time_ratio = max((run["wall_time_ratio"] for run in runs), default=0.0)
    summary = {
        "status": "accepted" if failure_count == 0 else "rejected",
        "grid": {
            "window_lengths": list(args.windows),
            "partitions": list(args.partitions),
            "duplicate_ratios": list(args.ratios),
            "arrival_mode": "fully_shuffled",
            "unique_transactions_used_for_reference": len(unique_transactions),
        },
        "run_count": len(runs),
        "failure_count": failure_count,
        "max_logit_relative_error": max_logit_error,
        "max_parameter_relative_error": max_parameter_error,
        "max_wall_time_ratio": max_time_ratio,
        "process_peak_rss_mib": final_peak,
        "runs": runs,
        "observations_readback": observations_summary(
            observation_path,
            capacity=args.observation_records,
        ),
    }
    atomic_write_json(output / "verification_summary.json", summary)
    print(
        json.dumps(
            {
                "status": summary["status"],
                "run_count": summary["run_count"],
                "failure_count": summary["failure_count"],
                "max_logit_relative_error": summary["max_logit_relative_error"],
                "max_parameter_relative_error": summary["max_parameter_relative_error"],
                "max_wall_time_ratio": summary["max_wall_time_ratio"],
                "process_peak_rss_mib": summary["process_peak_rss_mib"],
                "out": str(output),
            },
            ensure_ascii=False,
        )
    )
    return 0 if failure_count == 0 else 2


def command_inspect(args: argparse.Namespace) -> int:
    path = Path(args.out)
    admission = report.read_admission(path) if (path / "admission.json").exists() else None
    observations = read_observations(path / "observations.json", capacity=args.observation_records)
    summary = observations_summary(path / "observations.json", capacity=args.observation_records)
    payload = {
        "out": str(path),
        "admission_status": admission.get("status") if admission else None,
        "admission_counts": admission.get("counts") if admission else None,
        "admission_resource": admission.get("resource") if admission else None,
        "observations": summary,
        "retained_observation_records": len(observations.get("records", [])),
        "observation_capacity": args.observation_records,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def _csv_ints(value: str) -> list[int]:
    return [int(part) for part in value.split(",") if part]


def _csv_floats(value: str) -> list[float]:
    return [float(part) for part in value.split(",") if part]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Flight-segment partition merge kernel")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="build deterministic local telemetry")
    generate.add_argument("--out", required=True)
    generate.add_argument("--manifest")
    generate.add_argument("--segments", type=int, default=128)
    generate.add_argument("--seed", type=int, default=20261210)
    generate.add_argument("--min-steps", type=int, default=8)
    generate.add_argument("--max-steps", type=int, default=64)
    generate.add_argument("--min-entries", type=int, default=32)
    generate.add_argument("--max-entries", type=int, default=128)
    generate.add_argument("--feature-dim", type=int, default=4096)
    generate.add_argument("--entries-cap", type=int, default=2_000_000)
    generate.add_argument("--duplicates", type=float, default=0.0)
    generate.add_argument("--arrival", choices=["report", "shuffled"], default="shuffled")
    generate.add_argument("--no-boundaries", action="store_true")
    generate.set_defaults(func=command_generate)

    reference = subparsers.add_parser("reference", help="run all-at-once batch reference")
    reference.add_argument("--input", required=True)
    reference.add_argument("--out", required=True)
    reference.add_argument("--window-length", type=int, choices=ALLOWED_WINDOWS, default=4)
    reference.add_argument("--partitions", type=int, choices=ALLOWED_PARTITIONS, default=4)
    reference.add_argument("--seed", type=int, default=20261210)
    reference.add_argument("--learning-rate", type=float, default=0.10)
    reference.add_argument("--feature-dim", type=int, default=4096)
    reference.set_defaults(func=command_reference)

    run = subparsers.add_parser("run", help="run one partition merge with reference admission")
    run.add_argument("--input", required=True)
    run.add_argument("--out", default="artifacts/current")
    run.add_argument("--window-length", type=int, choices=ALLOWED_WINDOWS, default=4)
    run.add_argument("--partitions", type=int, choices=ALLOWED_PARTITIONS, default=4)
    run.add_argument("--seed", type=int, default=20261210)
    run.add_argument("--learning-rate", type=float, default=0.10)
    run.add_argument("--feature-dim", type=int, default=4096)
    run.add_argument("--observation-records", type=int, default=DEFAULT_CAPACITY)
    run.add_argument("--repeat-check", dest="repeat_check", action="store_true", default=True)
    run.add_argument("--no-repeat-check", dest="repeat_check", action="store_false")
    run.set_defaults(func=command_run)

    verify = subparsers.add_parser("verify", help="run the window/partition/duplicate/arrival grid")
    verify.add_argument("--input", required=True)
    verify.add_argument("--out", default="artifacts/verify")
    verify.add_argument("--windows", type=_csv_ints, default=[2, 4, 8])
    verify.add_argument("--partitions", type=_csv_ints, default=[1, 2, 4, 8])
    verify.add_argument("--ratios", type=_csv_floats, default=[0.0, 0.10, 0.25])
    verify.add_argument("--seed", type=int, default=20261210)
    verify.add_argument("--learning-rate", type=float, default=0.10)
    verify.add_argument("--feature-dim", type=int, default=4096)
    verify.add_argument("--observation-records", type=int, default=DEFAULT_CAPACITY)
    verify.set_defaults(func=command_verify)

    inspect = subparsers.add_parser("inspect", help="read back admission and bounded observations")
    inspect.add_argument("--out", default="artifacts/current")
    inspect.add_argument("--observation-records", type=int, default=DEFAULT_CAPACITY)
    inspect.set_defaults(func=command_inspect)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))

