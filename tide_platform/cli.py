"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .engine import EngineConfig, TideEngine, peak_rss_mib
from .model import TideModel
from .output import write_results
from .parsing import load_observations
from .reconcile import reconcile_result

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "artifacts" / "model_spec.json"
DEFAULT_WEIGHTS = ROOT / "artifacts" / "model_weights.npz"


def _add_model_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--spec", default=str(DEFAULT_SPEC), help="model specification JSON")
    parser.add_argument("--weights", default=str(DEFAULT_WEIGHTS), help="fixed weights NPZ")


def _run(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    model = TideModel(args.spec, args.weights)
    config = EngineConfig(
        microbatch_size=args.microbatch_size,
        window_count=args.windows,
        small_sample_threshold=args.small_sample_threshold,
        whole_chunk_size=args.whole_chunk_size,
        probability_rtol=args.probability_rtol,
        station_share_atol=args.station_share_atol,
        parallel_threshold=args.parallel_threshold,
        parallel_workers=args.parallel_workers,
    )
    engine = TideEngine(model, config)
    observations = load_observations(args.input)
    result = engine.run(observations)
    if args.oracle:
        result.reconciliation = reconcile_result(
            result,
            args.oracle,
            probability_rtol=args.probability_rtol,
            station_share_atol=args.station_share_atol,
        )
        result.summary["reconciliation"] = result.reconciliation

    oracle_ok = (
        result.reconciliation.get("passed", True)
        if args.oracle
        else True
    )
    core_ok = (
        result.audit["coverage_complete_unique"]
        and result.audit["coverage_complete_raw"]
        and result.audit["duplicate_window_assignments"] == 0
        and result.audit["missing_window_assignments"] == 0
        and result.audit["station_record_count_matches"]
        and result.batch_consistency["passed"]
    )
    violation_stations = set(
        result.reconciliation.get("probabilities", {}).get(
            "violation_stations", []
        )
    )
    violation_stations.update(
        item.get("station_id", "")
        for item in result.reconciliation.get("stations", {}).get(
            "violations", []
        )
        if item.get("station_id")
    )
    resample_stations = sorted(
        {
            station.station_id
            for station in result.stations
            if station.empty or station.small_sample
        }
        | {
            item.get("station_id", "")
            for item in result.reconciliation.get("stations", {}).get(
                "violations", []
            )
            if item.get("station_id")
        }
    )
    result.summary["gate"] = {
        "batch_inference_aligned": result.batch_consistency["passed"],
        "window_accounting_complete": core_ok,
        "independent_oracle_reconciled": oracle_ok,
        "ready_for_monthly_warning": bool(core_ok and oracle_ok),
        "stations_requiring_resampling": resample_stations,
        "oracle_probability_violation_stations": sorted(violation_stations),
    }

    write_results(result, args.output)
    total_elapsed = time.perf_counter() - started
    result.summary["inference_elapsed_seconds"] = result.elapsed_seconds
    result.summary["elapsed_seconds"] = total_elapsed
    result.summary["pipeline_elapsed_seconds"] = total_elapsed
    result.summary["peak_rss_mib"] = peak_rss_mib()
    (Path(args.output) / "summary.json").write_text(
        json.dumps(result.summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(
        json.dumps(
            {
                "status_counts": result.status_counts,
                "batch_consistency": result.batch_consistency["passed"],
                "reconciliation": result.reconciliation.get(
                    "passed", result.reconciliation.get("available", False)
                ),
                "elapsed_seconds": total_elapsed,
                "peak_rss_mib": result.summary["peak_rss_mib"],
                "output": str(Path(args.output).resolve()),
            },
            ensure_ascii=False,
        )
    )
    return 0 if core_ok and oracle_ok else 2


def _serve(args: argparse.Namespace) -> int:
    from .web import create_app

    app = create_app(args.result_dir)
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tide_platform.cli",
        description="Tide observation batching and reconciliation platform",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="run one corpus end to end")
    run_parser.add_argument("--input", required=True, help="observation TSV")
    run_parser.add_argument("--output", required=True, help="result directory")
    run_parser.add_argument("--oracle", help="directory with overall_* TSV files")
    _add_model_arguments(run_parser)
    run_parser.add_argument("--microbatch-size", type=int, default=64)
    run_parser.add_argument("--whole-chunk-size", type=int, default=256)
    run_parser.add_argument("--windows", type=int, default=8)
    run_parser.add_argument("--small-sample-threshold", type=int, default=5)
    run_parser.add_argument("--probability-rtol", type=float, default=1e-6)
    run_parser.add_argument("--station-share-atol", type=float, default=1e-3)
    run_parser.add_argument("--parallel-threshold", type=int, default=8000)
    run_parser.add_argument("--parallel-workers", type=int, default=4)

    serve_parser = subparsers.add_parser("serve", help="serve sample/station queries")
    serve_parser.add_argument("--result-dir", default="results")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return _run(args)
    if args.command == "serve":
        return _serve(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
