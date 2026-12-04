"""Command line entry point for the offline plankton kernel."""

from __future__ import annotations

import argparse
import json
import os

from .generator import SCENARIOS, generate_sequence
from .pipeline import run_pipeline
from .validation import validate_against_ground_truth


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def cmd_generate(args) -> None:
    cfg = load_config(args.config)
    meta = generate_sequence(args.out_dir, args.scenario, args.seed, cfg, args.frames)
    print(f"generated {args.scenario} sequence: {args.out_dir} ({len(meta['frames'])} frames, "
          f"{len(meta['individuals'])} individuals)")


def cmd_run(args) -> None:
    cfg = load_config(args.config)
    report = run_pipeline(args.sequence_dir, cfg, args.report)
    validation = validate_against_ground_truth(args.sequence_dir, report)
    if args.validation:
        with open(args.validation, "w", encoding="utf-8") as fh:
            json.dump(validation, fh, indent=2)
    print(json.dumps(_console_summary(report, validation), indent=2, ensure_ascii=False))


def cmd_all(args) -> None:
    cfg = load_config(args.config)
    os.makedirs(args.work_dir, exist_ok=True)
    summaries = []
    for index, scenario in enumerate(SCENARIOS):
        seq_dir = os.path.join(args.work_dir, f"seq_{scenario}")
        generate_sequence(seq_dir, scenario, args.seed + index, cfg, args.frames)
        report_path = os.path.join(args.work_dir, f"report_{scenario}.json")
        validation_path = os.path.join(args.work_dir, f"validation_{scenario}.json")
        report = run_pipeline(seq_dir, cfg, report_path)
        validation = validate_against_ground_truth(seq_dir, report)
        with open(validation_path, "w", encoding="utf-8") as fh:
            json.dump(validation, fh, indent=2)
        summaries.append(_console_summary(report, validation))
    print(json.dumps(summaries, indent=2, ensure_ascii=False))


def _console_summary(report: dict, validation: dict) -> dict:
    return {
        "sequence": report["sequence"],
        "scenario": report["scenario"],
        "individual_count_reconstructed": report["individual_count"],
        "individual_count_truth": validation["count_truth"],
        "count_missed": validation["count_missed"],
        "false_detections": validation["false_detections"],
        "mean_position_error_mm": validation["position_error_mm"]["mean"],
        "mean_body_length_abs_error_mm": validation["body_length_error_mm"]["mean_abs"],
        "overlap_events": len(report["overlap_events"]),
        "scale_conflict": report["scale"]["conflict"],
        "applied_scale_source": report["scale"]["applied_source"],
        "low_quality_flag": report["quality_summary"]["low_quality_flag"],
        "degradation_categories": report["degradation"]["category_counts"],
        "attribution_counts": report["triangulation_cross_check"]["attribution_counts"],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline plankton reconstruction kernel")
    parser.add_argument("--config", default="configs/pipeline_config.json")
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="generate a synthetic microscope sequence")
    gen.add_argument("--scenario", choices=SCENARIOS, default="nominal")
    gen.add_argument("--seed", type=int, default=20261204)
    gen.add_argument("--frames", type=int, default=5)
    gen.add_argument("--out-dir", required=True)
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser("run", help="run the full pipeline on a sequence directory")
    run.add_argument("--sequence-dir", required=True)
    run.add_argument("--report", required=True)
    run.add_argument("--validation", default=None)
    run.set_defaults(func=cmd_run)

    all_cmd = sub.add_parser("all", help="generate + run + validate every scenario")
    all_cmd.add_argument("--work-dir", default="runs")
    all_cmd.add_argument("--seed", type=int, default=20261204)
    all_cmd.add_argument("--frames", type=int, default=5)
    all_cmd.set_defaults(func=cmd_all)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
