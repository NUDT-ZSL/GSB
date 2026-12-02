"""Command line entry points for generation, processing and the local UI."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .generator import SCENARIOS, generate_batch, regenerate_clean
from .pipeline import process_batch
from .storage import BatchStore, default_database_path


def _print(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = regenerate_clean(
        args.out,
        seed=args.seed,
        scenario=args.scenario,
        frames=args.frames,
        fps=args.fps,
        buoy_id=args.buoy_id,
        batch_id=args.batch_id,
        width=args.width,
        height=args.height,
    )
    _print(
        {
            "batch_id": manifest["batch_id"],
            "buoy_id": manifest["buoy_id"],
            "scenario": manifest["scenario"],
            "frame_count": len(manifest["frames"]),
            "dataset": str(Path(args.out).resolve() / "dataset.json"),
        }
    )
    return 0


def _cmd_process(args: argparse.Namespace) -> int:
    result = process_batch(
        args.dataset,
        output_dir=args.out,
        config_path=args.config,
        db_path=args.db,
        persist=not args.no_persist,
    )
    if result.get("status") == "error":
        _print(result)
        return 2
    persistence = result.get("persistence", {})
    _print(
        {
            "batch_id": result["batch_id"],
            "status": result["status"],
            "frame_count": result["frame_count"],
            "tracked_count": result["tracking"]["tracked_count"],
            "lost_count": result["tracking"]["lost_count"],
            "overall_trend": result["trend_analysis"]["overall"]["label"],
            "overall_trend_zh": result["trend_analysis"]["overall"]["label_zh"],
            "alert_count": result["alerts"]["alert_count"],
            "alert_attribution": result["alerts"]["alert_count_by_attribution"],
            "pose_max_error_deg": result["pose_statistics"]["max_abs_error_deg"],
            "tracking_max_error_px": result["tracking"]["max_feature_error_px"],
            "acceptance": result["acceptance"],
            "result": str(Path(result["artifact_root"]) / "result.json"),
            "persistence": {
                "has_previous": persistence.get("has_previous"),
                "previous_batch_id": persistence.get("previous_batch_id"),
                "overall_previous": persistence.get("overall_previous"),
                "overall_current": persistence.get("overall_current"),
                "trend_changed_count": persistence.get("trend_changed_count"),
                "summary": persistence.get("summary"),
            },
        }
    )
    return 0


def _cmd_init_db(args: argparse.Namespace) -> int:
    path = Path(args.db)
    path.parent.mkdir(parents=True, exist_ok=True)
    with BatchStore(path) as store:
        store.list_batches()
    _print({"database": str(path.resolve()), "status": "ready"})
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.root)
    data_root = root / "data"
    results_root = root / "results"
    db = Path(args.db)
    first_dir = data_root / "demo-b001"
    second_dir = data_root / "demo-b002"
    first = generate_batch(
        first_dir,
        seed=args.seed,
        scenario="mixed",
        frames=args.frames,
        buoy_id=args.buoy_id,
        batch_id="DEMO-B001",
    )
    second = generate_batch(
        second_dir,
        seed=args.seed + 1,
        scenario="oscillating",
        frames=args.frames,
        buoy_id=args.buoy_id,
        batch_id="DEMO-B002",
    )
    result_one = process_batch(
        first_dir,
        output_dir=results_root / first["batch_id"],
        db_path=db,
        persist=True,
    )
    result_two = process_batch(
        second_dir,
        output_dir=results_root / second["batch_id"],
        db_path=db,
        persist=True,
    )
    _print(
        {
            "status": "ok",
            "database": str(db.resolve()),
            "batches": [
                {
                    "batch_id": result_one["batch_id"],
                    "overall_trend": result_one["trend_analysis"]["overall"]["label"],
                    "alerts": result_one["alerts"]["alert_count"],
                    "result": str(Path(result_one["artifact_root"]) / "result.json"),
                },
                {
                    "batch_id": result_two["batch_id"],
                    "overall_trend": result_two["trend_analysis"]["overall"]["label"],
                    "alerts": result_two["alerts"]["alert_count"],
                    "result": str(Path(result_two["artifact_root"]) / "result.json"),
                    "comparison": {
                        key: result_two.get("persistence", {}).get(key)
                        for key in (
                            "has_previous",
                            "previous_batch_id",
                            "overall_previous",
                            "overall_current",
                            "trend_changed_count",
                            "summary",
                        )
                    },
                },
            ],
            "next": f"python3 -m buoy_diag.cli serve --db {db}",
        }
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from .web import create_app

    app = create_app(
        db_path=args.db,
        results_root=args.results_root,
        data_root=args.data_root,
    )
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False)
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    with BatchStore(args.db) as store:
        _print(store.list_batches(args.buoy_id))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Buoy attitude monitoring workbench")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a deterministic observation batch")
    generate.add_argument("--out", required=True)
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--scenario", choices=SCENARIOS, default="mixed")
    generate.add_argument("--frames", type=int, default=36)
    generate.add_argument("--fps", type=float, default=2.0)
    generate.add_argument("--buoy-id", default="BUOY-01")
    generate.add_argument("--batch-id", default=None)
    generate.add_argument("--width", type=int, default=640)
    generate.add_argument("--height", type=int, default=480)
    generate.set_defaults(func=_cmd_generate)

    process = subparsers.add_parser("process", help="correct, track, solve, analyse and persist a batch")
    process.add_argument("--dataset", required=True, help="dataset directory or dataset.json")
    process.add_argument("--out", default=None, help="result artifact directory")
    process.add_argument("--config", default=None, help="processing JSON config")
    process.add_argument("--db", default=str(default_database_path()))
    process.add_argument("--no-persist", action="store_true")
    process.set_defaults(func=_cmd_process)

    init_db = subparsers.add_parser("init-db", help="create/open the local SQLite database")
    init_db.add_argument("--db", default=str(default_database_path()))
    init_db.set_defaults(func=_cmd_init_db)

    demo = subparsers.add_parser("demo", help="generate and process two comparable batches")
    demo.add_argument("--root", default=".")
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--frames", type=int, default=36)
    demo.add_argument("--buoy-id", default="BUOY-01")
    demo.add_argument("--db", default=str(default_database_path()))
    demo.set_defaults(func=_cmd_demo)

    serve = subparsers.add_parser("serve", help="start the local Flask diagnostic dashboard")
    serve.add_argument("--db", default=str(default_database_path()))
    serve.add_argument("--results-root", default="results")
    serve.add_argument("--data-root", default="data")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=int(os.environ.get("PORT", "5055")))
    serve.set_defaults(func=_cmd_serve)

    inspect = subparsers.add_parser("inspect", help="list persisted batches")
    inspect.add_argument("--db", default=str(default_database_path()))
    inspect.add_argument("--buoy-id", default=None)
    inspect.set_defaults(func=_cmd_inspect)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
