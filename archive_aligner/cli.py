"""Command-line interface for generation, analysis, evaluation and snapshots."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from .analysis import analyze_performance, load_snapshot
from .config import load_score_config, resolve_analysis_params
from .evaluation import evaluate_analysis
from .generator import generate_performance
from .util import file_sha256, object_sha256, read_json, write_json


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "demo_score.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "artifacts" / "demo"


def _path(value: str | None, default: Path) -> Path:
    return Path(value).expanduser().resolve() if value else default


def _run_generate(args: argparse.Namespace) -> dict[str, Any]:
    config = _path(args.config, DEFAULT_CONFIG)
    output = _path(args.out, DEFAULT_OUTPUT / "generated")
    manifest = generate_performance(config, output)
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2))
    return manifest


def _run_analyze(args: argparse.Namespace) -> dict[str, Any]:
    score = _path(args.score, DEFAULT_OUTPUT / "generated/score.json")
    audio = _path(args.audio, DEFAULT_OUTPUT / "generated/performance.wav")
    output = _path(args.out, DEFAULT_OUTPUT / "analysis")
    snapshot_dir = _path(args.snapshot_dir, DEFAULT_OUTPUT / "snapshots")
    config = Path(args.config).expanduser().resolve() if args.config else None
    analysis = analyze_performance(
        score,
        audio,
        output,
        snapshot_dir,
        config_path=config,
        label=args.label,
    )
    print(
        json.dumps(
            {
                "analysis": str(output / "analysis.json"),
                "snapshot_id": analysis["snapshot_id"],
                "summary": analysis["summary"],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )
    return analysis


def _run_evaluate(args: argparse.Namespace) -> dict[str, Any]:
    truth = _path(args.truth, DEFAULT_OUTPUT / "generated/truth.json")
    analysis = _path(args.analysis, DEFAULT_OUTPUT / "analysis/analysis.json")
    output = _path(args.out, DEFAULT_OUTPUT / "evaluation")
    evaluation = evaluate_analysis(truth, analysis, output)
    print(
        json.dumps(
            {
                "evaluation": str(output / "evaluation.json"),
                "overall": evaluation["overall"],
                "passes_acceptance": evaluation["passes_acceptance"],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )
    return evaluation


def _reset_directory(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _run_demo(args: argparse.Namespace) -> dict[str, Any]:
    config = _path(args.config, DEFAULT_CONFIG)
    output = _path(args.out, DEFAULT_OUTPUT)
    generated_dir = output / "generated"
    analysis_dir = output / "analysis"
    evaluation_dir = output / "evaluation"
    snapshot_dir = output / "snapshots"
    for directory in (
        generated_dir,
        analysis_dir,
        evaluation_dir,
        snapshot_dir,
    ):
        _reset_directory(directory)
    manifest = generate_performance(config, generated_dir)
    analysis = analyze_performance(
        generated_dir / "score.json",
        generated_dir / "performance.wav",
        analysis_dir,
        snapshot_dir,
        config_path=config,
        label=f"{output.name}-synthetic-performance",
    )
    evaluation = evaluate_analysis(
        generated_dir / "truth.json",
        analysis_dir / "analysis.json",
        evaluation_dir,
    )
    summary = {
        "analysis": {
            "snapshot_id": analysis["snapshot_id"],
            "summary": analysis["summary"],
        },
        "demo": {
            "analysis_dir": _display_path(analysis_dir),
            "config": _display_path(config),
            "evaluation_dir": _display_path(evaluation_dir),
            "generated_dir": _display_path(generated_dir),
            "output_dir": _display_path(output),
            "snapshot_dir": _display_path(snapshot_dir),
        },
        "evaluation": evaluation,
        "generation": manifest,
    }
    write_json(output / "demo_summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))
    return summary


def _run_verify(args: argparse.Namespace) -> dict[str, Any]:
    config_path = _path(args.config, DEFAULT_CONFIG)
    output = _path(args.out, PROJECT_ROOT / "artifacts" / "verification")
    for directory in (
        output / "generate_a",
        output / "generate_b",
        output / "analysis_a",
        output / "analysis_b",
        output / "analysis_changed_params",
        output / "evaluation",
        output / "snapshots",
    ):
        _reset_directory(directory)

    generate_a = generate_performance(config_path, output / "generate_a")
    generate_b = generate_performance(config_path, output / "generate_b")
    generation_hashes = {}
    for filename in (
        "performance.wav",
        "score.json",
        "truth.json",
        "generation_manifest.json",
    ):
        hash_a = file_sha256(output / "generate_a" / filename)
        hash_b = file_sha256(output / "generate_b" / filename)
        generation_hashes[filename] = {
            "a": hash_a,
            "b": hash_b,
            "identical": hash_a == hash_b,
        }

    analysis_a = analyze_performance(
        output / "generate_a/score.json",
        output / "generate_a/performance.wav",
        output / "analysis_a",
        output / "snapshots",
        config_path=config_path,
        label="verification-a",
    )
    analysis_b = analyze_performance(
        output / "generate_b/score.json",
        output / "generate_b/performance.wav",
        output / "analysis_b",
        output / "snapshots",
        config_path=config_path,
        label="verification-a",
    )
    analysis_identical = (
        file_sha256(output / "analysis_a/analysis.json")
        == file_sha256(output / "analysis_b/analysis.json")
    )

    config = load_score_config(config_path)
    changed_params = resolve_analysis_params(config["analysis"])
    changed_params["detection"]["threshold_mad_multiplier"] = 1.35
    changed_analysis = analyze_performance(
        output / "generate_a/score.json",
        output / "generate_a/performance.wav",
        output / "analysis_changed_params",
        output / "snapshots",
        config_path=config_path,
        label="verification-a",
        analysis_params=changed_params,
    )
    parameter_snapshot_isolated = (
        changed_analysis["snapshot_id"] != analysis_a["snapshot_id"]
    )
    evaluation = evaluate_analysis(
        output / "generate_a/truth.json",
        output / "analysis_a/analysis.json",
        output / "evaluation",
    )
    same_snapshot_id = analysis_a["snapshot_id"] == analysis_b["snapshot_id"]
    passes = bool(
        all(item["identical"] for item in generation_hashes.values())
        and analysis_identical
        and same_snapshot_id
        and parameter_snapshot_isolated
        and evaluation["passes_acceptance"]
    )
    verification = {
        "analysis_json_identical": bool(analysis_identical),
        "changed_params_snapshot_id": changed_analysis["snapshot_id"],
        "evaluation": {
            "overall": evaluation["overall"],
            "passes_acceptance": evaluation["passes_acceptance"],
        },
        "generation_hashes": generation_hashes,
        "parameter_snapshot_isolated": bool(parameter_snapshot_isolated),
        "passes": passes,
        "same_snapshot_id": bool(same_snapshot_id),
        "schema_version": "verification/1.0",
        "snapshot_id": analysis_a["snapshot_id"],
    }
    write_json(output / "verification.json", verification)
    print(json.dumps(verification, ensure_ascii=False, sort_keys=True, indent=2))
    return verification


def _snapshot_files(directory: Path) -> list[Path]:
    if not directory.exists():
        return []
    return sorted(
        [
            path
            for path in directory.glob("*.json")
            if path.is_file()
        ],
        key=lambda path: path.name,
    )


def _run_snapshots(args: argparse.Namespace) -> dict[str, Any]:
    directory = _path(args.dir, DEFAULT_OUTPUT / "snapshots")
    if args.snapshot_action == "list":
        rows = []
        for path in _snapshot_files(directory):
            snapshot = load_snapshot(path)
            rows.append(
                {
                    "audio_sha256": snapshot["identity"]["audio_sha256"],
                    "beat_count": len(snapshot["beats"]),
                    "event_count": len(snapshot["events"]),
                    "label": snapshot["recording"]["label"],
                    "measure_count": len(snapshot["measures"]),
                    "snapshot_id": snapshot["snapshot_id"],
                }
            )
        result = {"snapshots": rows}
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
        return result
    if args.snapshot_action == "show":
        if not args.id:
            raise ValueError("snapshots show requires --id")
        snapshot = load_snapshot(directory / f"{args.id}.json")
        print(json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2))
        return snapshot
    if args.snapshot_action == "compare":
        ids = [value.strip() for value in (args.ids or "").split(",") if value.strip()]
        if len(ids) < 2:
            files = _snapshot_files(directory)
            if len(files) < 2:
                raise ValueError("compare needs at least two snapshots")
            ids = [path.stem for path in files[-2:]]
        snapshots = [
            load_snapshot(directory / f"{snapshot_id}.json") for snapshot_id in ids
        ]
        comparison = {
            "recordings": [
                {
                    "alignment_summary": copy.deepcopy(
                        snapshot["alignment_summary"]
                    ),
                    "audio_sha256": snapshot["identity"]["audio_sha256"],
                    "beat_count": len(snapshot["beats"]),
                    "event_count": len(snapshot["events"]),
                    "label": snapshot["recording"]["label"],
                    "measure_count": len(snapshot["measures"]),
                    "params_sha256": snapshot["identity"]["params_sha256"],
                    "snapshot_id": snapshot["snapshot_id"],
                }
                for snapshot in snapshots
            ],
            "same_audio": len(
                {snapshot["identity"]["audio_sha256"] for snapshot in snapshots}
            )
            == 1,
            "same_params": len(
                {snapshot["identity"]["params_sha256"] for snapshot in snapshots}
            )
            == 1,
        }
        if args.out:
            write_json(Path(args.out).expanduser().resolve(), comparison)
        print(json.dumps(comparison, ensure_ascii=False, sort_keys=True, indent=2))
        return comparison
    raise ValueError(f"unknown snapshots action: {args.snapshot_action}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive-aligner",
        description="Offline score-markup to performance alignment toolkit.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="render deterministic PCM and truth")
    generate.add_argument("--config", help="score/performance configuration JSON")
    generate.add_argument("--out", help="output directory")
    generate.set_defaults(handler=_run_generate)

    analyze = subparsers.add_parser("analyze", help="detect, track, map and align")
    analyze.add_argument("--score", help="score-markup JSON")
    analyze.add_argument("--audio", help="performance WAV")
    analyze.add_argument("--out", help="analysis directory")
    analyze.add_argument("--snapshot-dir", help="snapshot directory")
    analyze.add_argument("--config", help="configuration providing analysis parameters")
    analyze.add_argument("--label", help="human-readable recording label")
    analyze.set_defaults(handler=_run_analyze)

    evaluate = subparsers.add_parser("evaluate", help="compare analysis with embedded truth")
    evaluate.add_argument("--truth", help="truth JSON")
    evaluate.add_argument("--analysis", help="analysis.json")
    evaluate.add_argument("--out", help="evaluation directory")
    evaluate.set_defaults(handler=_run_evaluate)

    demo = subparsers.add_parser("demo", help="run the complete deterministic demo")
    demo.add_argument("--config", help="score/performance configuration JSON")
    demo.add_argument("--out", help="demo output directory")
    demo.set_defaults(handler=_run_demo)

    verify = subparsers.add_parser("verify", help="check determinism and snapshot isolation")
    verify.add_argument("--config", help="score/performance configuration JSON")
    verify.add_argument("--out", help="verification output directory")
    verify.set_defaults(handler=_run_verify)

    snapshots = subparsers.add_parser("snapshots", help="list, show or compare snapshots")
    snapshots.add_argument("snapshot_action", choices=["list", "show", "compare"])
    snapshots.add_argument("--dir", help="snapshot directory")
    snapshots.add_argument("--id", help="snapshot id for show")
    snapshots.add_argument("--ids", help="comma-separated snapshot IDs for compare")
    snapshots.add_argument("--out", help="optional comparison JSON path")
    snapshots.set_defaults(handler=_run_snapshots)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0

