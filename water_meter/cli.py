"""Command-line interface for generation, analysis, and result lookup."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .config import AnalysisConfig
from .dataset import Dataset
from .generator import generate_dataset
from .pipeline import analyze_dataset, extract_features
from .store import ResultStore


def _add_model_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=2026, help="deterministic seed")
    parser.add_argument(
        "--confidence-mass",
        type=float,
        default=0.90,
        help="probability mass for character credible intervals",
    )
    parser.add_argument(
        "--low-confidence",
        type=float,
        default=0.60,
        help="maximum-probability threshold for low-confidence characters",
    )
    parser.add_argument(
        "--review-threshold",
        type=float,
        default=0.25,
        help="combined anomaly score threshold for the review queue",
    )
    parser.add_argument(
        "--leak-flow-threshold",
        type=float,
        default=0.20,
        help="flow evidence threshold separating leak from meter-fault suspicion",
    )
    parser.add_argument(
        "--reliable-credit-threshold",
        type=float,
        default=0.55,
        help="minimum meter credibility for a leak label",
    )
    parser.add_argument(
        "--fault-credit-threshold",
        type=float,
        default=0.20,
        help="maximum meter credibility for a meter-fault label",
    )
    parser.add_argument(
        "--interval-level",
        type=float,
        default=0.95,
        help="readout and usage prediction interval coverage",
    )
    parser.add_argument(
        "--forecast-horizon",
        type=int,
        default=24,
        help="number of future hourly usage points",
    )
    parser.add_argument(
        "--training-hours",
        type=int,
        default=240,
        help="usage hours used to fit each GP regressor",
    )
    parser.add_argument(
        "--evaluation-hours",
        type=int,
        default=96,
        help="observed usage hours used to compute interval-out ratios",
    )
    parser.add_argument(
        "--gp-max-per-class",
        type=int,
        default=48,
        help="balanced positive/negative cap per binary GP classifier",
    )


def _config_from_args(args: argparse.Namespace) -> AnalysisConfig:
    return AnalysisConfig(
        seed=args.seed,
        confidence_mass=args.confidence_mass,
        low_confidence_threshold=args.low_confidence,
        review_threshold=args.review_threshold,
        leak_flow_threshold=args.leak_flow_threshold,
        reliable_credit_threshold=args.reliable_credit_threshold,
        fault_credit_threshold=args.fault_credit_threshold,
        prediction_interval_level=args.interval_level,
        forecast_horizon=args.forecast_horizon,
        training_hours=args.training_hours,
        evaluation_hours=args.evaluation_hours,
        gp_max_per_class=args.gp_max_per_class,
    )


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _summary_lines(run: Any) -> list[str]:
    report = run.report
    summary = report["summary"]
    evaluation = report.get("evaluation", {})
    lines = [
        f"dataset_id : {run.dataset_id}",
        f"batch_id   : {run.batch_id}",
        f"report     : {run.report_path}",
        f"features   : {run.features_path}",
        (
            "meters     : "
            f"processed={summary['processed_meters']} skipped={summary['skipped_meters']} "
            f"normal={summary['normal']} leak={summary['suspicious_leak']} "
            f"fault={summary['suspected_meter_fault']} review={summary['needs_review']}"
        ),
    ]
    if evaluation.get("available"):
        lines.extend(
            [
                (
                    "character  : "
                    f"accuracy={evaluation['character_accuracy']:.4f} "
                    f"mean_true_prob={evaluation['character_true_class_mean_probability']:.4f}"
                ),
                (
                    "readout CI : "
                    f"coverage={evaluation['reading_interval_coverage']:.4f}"
                ),
                (
                    "anomaly    : "
                    f"leak_recall={evaluation['leak_recall']:.4f} "
                    f"fault_recall={evaluation['fault_recall']:.4f} "
                    f"normal_specificity={evaluation['normal_specificity']:.4f}"
                ),
                (
                    "outside    : "
                    f"leak_mean={evaluation['leak_interval_outside_ratio_mean']:.4f} "
                    f"normal_mean={evaluation['normal_interval_outside_ratio_mean']:.4f}"
                ),
            ]
        )
    comparison = run.comparison
    if comparison.get("status") in {"compared", "identical_rerun", "rerun_changed"}:
        lines.append(
            "compare    : "
            f"{comparison['status']} "
            f"common={comparison['common_meters']} added={len(comparison['added_meters'])} "
            f"score_changes={len(comparison['changed_scores'])} "
            f"rank_changes={len(comparison['ranks_changed'])}"
        )
    else:
        lines.append("compare    : no previous batch")
    if report["errors"]:
        lines.append(
            "errors     : "
            + ", ".join(
                f"{item['meter_id']}={item['error_code']}" for item in report["errors"]
            )
        )
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m water_meter",
        description="Deterministic dial-character and water-usage anomaly analysis.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate the deterministic sample corpus"
    )
    generate_parser.add_argument("--data-dir", default="data")
    generate_parser.add_argument("--seed", type=int, default=2026)
    generate_parser.add_argument("--meters", type=int, default=16)
    generate_parser.add_argument("--hours", type=int, default=336)
    generate_parser.add_argument("--leak-start", type=int, default=250)

    analyze_parser = subparsers.add_parser(
        "analyze", help="analyze an existing generated corpus"
    )
    analyze_parser.add_argument("--data-dir", default="data")
    analyze_parser.add_argument("--results-dir", default="results")
    analyze_parser.add_argument("--json", action="store_true")
    _add_model_options(analyze_parser)

    run_parser = subparsers.add_parser(
        "run", help="generate (or regenerate) a corpus and analyze it"
    )
    run_parser.add_argument("--data-dir", default="data")
    run_parser.add_argument("--results-dir", default="results")
    run_parser.add_argument("--meters", type=int, default=16)
    run_parser.add_argument("--hours", type=int, default=336)
    run_parser.add_argument("--leak-start", type=int, default=250)
    run_parser.add_argument("--json", action="store_true")
    _add_model_options(run_parser)

    features_parser = subparsers.add_parser(
        "features", help="write the normalized HOG feature table"
    )
    features_parser.add_argument("--data-dir", default="data")
    features_parser.add_argument("--output", default=None)
    _add_model_options(features_parser)

    history_parser = subparsers.add_parser(
        "history", help="look up all stored analyses for one meter"
    )
    history_parser.add_argument("--meter-id", required=True)
    history_parser.add_argument("--results-dir", default="results")
    history_parser.add_argument("--json", action="store_true")

    batch_parser = subparsers.add_parser(
        "show-batch", help="show a stored batch summary by batch id"
    )
    batch_parser.add_argument("--batch-id", required=True)
    batch_parser.add_argument("--results-dir", default="results")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        metadata = generate_dataset(
            args.data_dir,
            seed=args.seed,
            meter_count=args.meters,
            n_hours=args.hours,
            leak_start_base=args.leak_start,
        )
        _print_json(metadata)
        return 0

    if args.command == "features":
        output = args.output
        if output is None:
            dataset = Dataset.load(args.data_dir)
            output = str(Path("results") / "features" / f"{dataset.dataset_id}.csv")
        features, rows, saved = extract_features(
            args.data_dir,
            config=_config_from_args(args),
            output_path=output,
        )
        _print_json(
            {
                "rows": int(features.shape[0]),
                "dimensions": int(features.shape[1]),
                "output": str(saved),
            }
        )
        return 0

    if args.command == "analyze":
        run = analyze_dataset(
            args.data_dir,
            results_dir=args.results_dir,
            config=_config_from_args(args),
        )
        if args.json:
            _print_json(
                {
                    "batch_id": run.batch_id,
                    "dataset_id": run.dataset_id,
                    "report_path": str(run.report_path),
                    "report": run.report,
                    "comparison": run.comparison,
                }
            )
        else:
            print("\n".join(_summary_lines(run)))
        return 0

    if args.command == "run":
        metadata = generate_dataset(
            args.data_dir,
            seed=args.seed,
            meter_count=args.meters,
            n_hours=args.hours,
            leak_start_base=args.leak_start,
        )
        run = analyze_dataset(
            args.data_dir,
            results_dir=args.results_dir,
            config=_config_from_args(args),
        )
        if args.json:
            _print_json(
                {
                    "dataset": metadata,
                    "batch_id": run.batch_id,
                    "report_path": str(run.report_path),
                    "report": run.report,
                    "comparison": run.comparison,
                }
            )
        else:
            print("\n".join(_summary_lines(run)))
        return 0

    if args.command == "history":
        history = ResultStore(args.results_dir).history(args.meter_id)
        if args.json:
            _print_json(history)
        else:
            print(f"meter_id   : {history['meter_id']}")
            print(f"error_code : {history['error_code']}")
            for record in history["records"]:
                if not record.get("valid", False):
                    print(
                        f"run={record.get('run_index')} batch={record.get('batch_id')} "
                        f"error={record.get('error_code')} {record.get('message', '')}"
                    )
                    continue
                reading = record["reading"]
                print(
                    f"run={record['run_index']} batch={record['batch_id']} "
                    f"rank={record['review_rank']} status={record['status_label']} "
                    f"reading={reading['mode']} "
                    f"CI=[{reading['interval_lower']},{reading['interval_upper']}] "
                    f"score={record['anomaly_score']:.4f} "
                    f"credibility={record['meter_credibility']:.4f}"
                )
        return 0 if history["error_code"] == "OK" else 2

    if args.command == "show-batch":
        store = ResultStore(args.results_dir)
        path = store.batch_dir(args.batch_id) / "report.json"
        if not path.exists():
            print(f"batch not found: {args.batch_id}")
            return 2
        report = json.loads(path.read_text(encoding="utf-8"))
        comparison = None
        if store.manifest_path.exists():
            for line in store.manifest_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                entry = json.loads(line)
                if entry.get("batch_id") == args.batch_id:
                    comparison = entry.get("comparison")
        _print_json(
            {
                "batch_id": report["batch_id"],
                "dataset_id": report["dataset_id"],
                "summary": report["summary"],
                "evaluation": report["evaluation"],
                "review_queue": report["review_queue"],
                "errors": report["errors"],
                "latest_comparison": comparison,
            }
        )
        return 0

    parser.error("unknown command")
    return 2

