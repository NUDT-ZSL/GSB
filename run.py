#!/usr/bin/env python3
"""Command-line entry point for the aggregation adjudication kernel."""

from __future__ import annotations

import argparse
import json
import os
import sys

from adjudicator.config import load_aggregation_spec, load_detection_config
from adjudicator.errors import BusinessError
from adjudicator.pipeline import compare_distributions, replay, run_analysis


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DATA_DIR = os.path.join(PROJECT_ROOT, "data")
DEFAULT_STORAGE_DIR = os.path.join(PROJECT_ROOT, "storage")


def _json_print(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _format_run(report: dict) -> str:
    summary = report["summary"]
    consistency = report["consistency"]
    truth = report["truth_verification"]
    lines = [
        f"dataset: {report['dataset_id']}  spec: {report['spec_id']}",
        (
            "summary: "
            f"records={summary['record_count']} groups={summary['group_key_cardinality']} "
            f"mean={summary['mean_records_per_group']} max={summary['max_records_per_group']} "
            f"head_ratio_ppm={summary['head_group_ratio_ppm']} "
            f"key_bytes={summary['group_key_total_bytes']}"
        ),
        (
            f"selected operator: {report['selected_operator']}  "
            f"reason: {report['selected_reason']}"
        ),
        (
            "sort: "
            f"segments={report['sort_aggregation']['sort_segment_count']} "
            f"spill_records={report['sort_aggregation']['spill_records']} "
            f"merge_passes={report['sort_aggregation']['merge_pass_count']}"
        ),
        (
            "hash: "
            f"spill_chains={report['hash_aggregation']['spill_chain_total']} "
            f"segments={report['hash_aggregation']['segment_count']} "
            f"spill_records={report['hash_aggregation']['spill_records']}"
        ),
        (
            f"truth match: sort={truth['sort']['matches_truth']} "
            f"hash={truth['hash']['matches_truth']}  "
            f"two-path consistent={consistency['is_consistent']} "
            f"differences={consistency['difference_total']}"
        ),
        (
            f"estimate-vs-actual: sort_delta="
            f"{report['estimate_vs_actual']['sort']['delta_records']} "
            f"hash_delta={report['estimate_vs_actual']['hash']['delta_records']} "
            f"hash_bias_item={report['estimate_vs_actual']['hash']['summary_item']}"
        ),
        f"storage manifest: {report['storage']['manifest']}",
    ]
    return "\n".join(lines)


def _format_compare(report: dict) -> str:
    switch = report["operator_switch"]
    lines = [
        f"spec: {report['spec_id']}",
        (
            f"operator: {switch['before_selected_operator']} -> "
            f"{switch['after_selected_operator']} "
            f"(switched={switch['switched']})"
        ),
        f"primary trigger: {switch['primary_trigger_summary_item']}",
    ]
    for item in switch["trigger_metrics"]:
        lines.append(
            f"  {item['summary_item']}: {item['before']} -> {item['after']} "
            f"(delta={item['delta']})"
        )
    if switch["unchanged_basis"]:
        lines.append(f"unchanged basis: {switch['unchanged_basis']}")
    measured = report["remeasurement_against_estimate"]
    lines.extend(
        [
            (
                "remeasurement: selected_path_spill estimated="
                f"{measured['estimated_selected_path_spill_records']} "
                f"actual={measured['actual_selected_path_spill_records']} "
                f"delta={measured['delta_records']}"
            ),
            f"deviation summary item: {measured['deviation_summary_item']}",
        ]
    )
    return "\n".join(lines)


def _format_replay(report: dict) -> str:
    manifest = report["manifest"]
    return "\n".join(
        [
            f"spec: {report['spec_id']}",
            f"dataset: {manifest['dataset_id']}",
            f"records: {manifest['record_count']}  groups: {manifest['group_key_cardinality']}",
            f"checksum verification: {report['verified_checksums']}",
            f"artifacts reloaded: {', '.join(sorted(report['artifacts']))}",
        ]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic sort-vs-hash aggregation adjudicator for "
            "multi-channel ultrasonic detection records."
        )
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="execute and persist one run")
    run_parser.add_argument(
        "--detection-config",
        default=os.path.join(DEFAULT_DATA_DIR, "detection_config.json"),
    )
    run_parser.add_argument(
        "--aggregation-spec",
        default=os.path.join(DEFAULT_DATA_DIR, "aggregation_spec.json"),
    )
    run_parser.add_argument("--storage-dir", default=DEFAULT_STORAGE_DIR)
    run_parser.add_argument("--format", choices=("json", "text"), default="json")

    compare_parser = subparsers.add_parser(
        "compare", help="redistribute records, re-estimate and remeasure"
    )
    compare_parser.add_argument(
        "--before-config",
        default=os.path.join(DEFAULT_DATA_DIR, "detection_config.json"),
    )
    compare_parser.add_argument(
        "--after-config",
        default=os.path.join(DEFAULT_DATA_DIR, "detection_config_shift.json"),
    )
    compare_parser.add_argument(
        "--aggregation-spec",
        default=os.path.join(DEFAULT_DATA_DIR, "aggregation_spec.json"),
    )
    compare_parser.add_argument("--format", choices=("json", "text"), default="json")

    replay_parser = subparsers.add_parser(
        "replay", help="reload persisted artifacts by aggregation spec id"
    )
    replay_parser.add_argument("--spec-id", required=True)
    replay_parser.add_argument("--storage-dir", default=DEFAULT_STORAGE_DIR)
    replay_parser.add_argument("--format", choices=("json", "text"), default="json")

    check_parser = subparsers.add_parser(
        "check-config", help="load and validate configuration files"
    )
    check_parser.add_argument(
        "--detection-config",
        default=os.path.join(DEFAULT_DATA_DIR, "detection_config.json"),
    )
    check_parser.add_argument(
        "--aggregation-spec",
        default=os.path.join(DEFAULT_DATA_DIR, "aggregation_spec.json"),
    )
    check_parser.add_argument(
        "--format", choices=("json", "text"), default="json"
    )
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    raw_args = list(argv) if argv is not None else list(sys.argv[1:])
    commands = {"run", "compare", "replay", "check-config"}
    if not raw_args:
        raw_args = ["run"]
    elif raw_args[0] not in commands and raw_args[0] not in {"-h", "--help"}:
        raw_args = ["run", *raw_args]
    args = parser.parse_args(raw_args)

    try:
        if args.command == "run":
            report = run_analysis(
                args.detection_config,
                args.aggregation_spec,
                args.storage_dir,
            )
            if args.format == "text":
                print(_format_run(report))
            else:
                _json_print(report)
            return 0
        if args.command == "compare":
            report = compare_distributions(
                args.before_config,
                args.after_config,
                args.aggregation_spec,
            )
            if args.format == "text":
                print(_format_compare(report))
            else:
                _json_print(report)
            return 0
        if args.command == "replay":
            report = replay(args.storage_dir, args.spec_id)
            if args.format == "text":
                print(_format_replay(report))
            else:
                _json_print(report)
            return 0
        if args.command == "check-config":
            detection = load_detection_config(args.detection_config)
            spec = load_aggregation_spec(args.aggregation_spec)
            if args.format == "text":
                print(
                    f"config valid: dataset={detection.dataset_id} "
                    f"records={detection.record_count} "
                    f"spec={spec.spec_id}"
                )
            else:
                _json_print(
                    {
                        "ok": True,
                        "code": "OK",
                        "detection_config": detection.as_dict(),
                        "aggregation_spec": spec.as_dict(),
                    }
                )
            return 0
    except BusinessError as exc:
        _json_print(exc.as_dict())
        return 2 if exc.code == "E_CONFIG" else 3
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
