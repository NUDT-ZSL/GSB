from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .generator import generate_sample
from .pipeline import PipelineOptions, run_pipeline
from .store import latest_pointer, load_latest_index, load_version_index
from .utils import read_json, write_json


def _add_pipeline_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--assets", required=True, type=Path, help="asset library directory")
    parser.add_argument("--design", required=True, type=Path, help="planting design checklist JSON")
    parser.add_argument("--rotation", required=True, type=Path, help="seasonal rotation table JSON")
    parser.add_argument("--out", required=True, type=Path, help="output run directory")
    parser.add_argument("--store", type=Path, help="persistent versioned index store")
    parser.add_argument("--zone-map", type=Path, help="optional zone map override")
    parser.add_argument("--width", type=int, default=480)
    parser.add_argument("--height", type=int, default=270)
    parser.add_argument("--fps", type=int, default=12)
    parser.add_argument("--timeline-bitrate-kbps", type=int, default=1800)
    parser.add_argument("--transition-duration", type=float)
    parser.add_argument("--max-zone-duration", type=float)
    parser.add_argument("--previous-version")


def _summary_output(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "paths": result["paths"],
        "rotation_version": result["index"]["rotation_version"],
        "zones": [
            {
                "zone_id": row["zone_id"],
                "feasible": row["feasible"],
                "coverage_completeness": row["coverage_completeness"],
                "shot_count": row["shot_count"],
                "average_quality": row["average_quality"],
                "missing_tiers": row["missing_tiers"],
            }
            for row in result["summary"]["zones"]
        ],
        "timeline_duration_s": result["index"]["timeline"]["total_duration_s"],
        "diagnostic_counts": result["diagnostics"]["counts"],
        "revision_status": result["revision"]["status"],
        "all_unaffected_shots_identical": result["revision"].get(
            "all_unaffected_shots_identical"
        ),
    }


def _command_generate(args: argparse.Namespace) -> int:
    scenario = generate_sample(
        args.out,
        seed=args.seed,
        force=args.force,
        faults=args.faults,
    )
    print(json.dumps(scenario, ensure_ascii=False, indent=2))
    return 0


def _command_run(args: argparse.Namespace, revision: bool) -> int:
    store = args.store or (args.out / "store")
    options = PipelineOptions(
        width=args.width,
        height=args.height,
        fps=args.fps,
        timeline_bitrate_kbps=args.timeline_bitrate_kbps,
        transition_duration_s=args.transition_duration,
        max_zone_duration_s=args.max_zone_duration,
        previous_version=args.previous_version,
        revision=revision,
    )
    result = run_pipeline(
        assets_dir=args.assets,
        design_path=args.design,
        rotation_path=args.rotation,
        output_dir=args.out,
        store_dir=store,
        zone_map_path=args.zone_map,
        options=options,
    )
    print(json.dumps(_summary_output(result), ensure_ascii=False, indent=2))
    return 0


def _command_query(args: argparse.Namespace) -> int:
    store = args.store.resolve()
    index = (
        load_version_index(store, args.rotation_version)
        if args.rotation_version
        else load_latest_index(store)
    )
    if index is None:
        pointer = latest_pointer(store)
        if pointer is None:
            raise FileNotFoundError(f"store has no saved rotation version: {store}")
        index = load_version_index(store, str(pointer["rotation_version"]))
    if index is None:
        raise FileNotFoundError(
            f"rotation version {args.rotation_version!r} is not in store {store}"
        )
    if args.asset:
        catalog_path = store / "asset_catalog.json"
        if not catalog_path.is_file():
            raise FileNotFoundError(f"missing asset catalog: {catalog_path}")
        catalog = read_json(catalog_path)
        asset = catalog.get(args.asset)
        if asset is None:
            raise KeyError(f"asset not found: {args.asset}")
        shots = [entry for entry in index["shots"] if entry["asset_id"] == args.asset]
        payload = {
            "rotation_version": index["rotation_version"],
            "asset_id": args.asset,
            "catalog": asset,
            "selected_shots": shots,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.zone:
        zone = next(
            (item for item in index["zones"] if item["zone_id"] == args.zone),
            None,
        )
        if zone is None:
            raise KeyError(f"zone not found: {args.zone}")
        shots = [entry for entry in index["shots"] if entry["zone_id"] == args.zone]
        timing = {
            item["clip_id"]: item
            for item in index["timeline"]["clip_timing"]
            if item["zone_id"] == args.zone
        }
        payload = {
            "rotation_version": index["rotation_version"],
            "zone": zone,
            "shots": [
                {
                    "clip_id": entry["clip_id"],
                    "asset_id": entry["asset_id"],
                    "requirement_id": entry["requirement_id"],
                    "tier_used": entry["tier_used"],
                    "species_required": entry["species_required"],
                    "annotated_quality": entry["annotated_quality"],
                    "selection_reason": entry["selection_reason"],
                    "source_interval_frames": [
                        entry["source_start_frame"],
                        entry["source_end_frame"],
                    ],
                    "transcode": entry["transcode"],
                    "timeline": timing.get(entry["clip_id"]),
                    "reuse": entry.get("reuse"),
                }
                for entry in shots
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    payload = {
        "rotation_version": index["rotation_version"],
        "zones": [
            {
                "zone_id": zone["zone_id"],
                "zone_name": zone["zone_name"],
                "requirements": zone["requirements"],
                "feasible": zone["feasible"],
            }
            for zone in index["zones"]
        ],
        "shot_count": len(index["shots"]),
        "timeline_duration_s": index["timeline"]["total_duration_s"],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="seasonal-studio",
        description="Deterministic seasonal planting-film selector and timeline builder",
    )
    parser.add_argument("--version", action="version", version="seasonal-studio 1.0.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate fixed-seed sample assets and tables")
    generate.add_argument("--out", type=Path, default=Path("sample_data"))
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--force", action="store_true")
    generate.add_argument("--faults", action="store_true", help="inject the three declared asset faults")
    generate.set_defaults(handler=_command_generate)

    run = subparsers.add_parser("run", help="classify, select, transcode and assemble")
    _add_pipeline_arguments(run)
    run.set_defaults(handler=lambda args: _command_run(args, revision=False))

    revise = subparsers.add_parser("revise", help="local revision using a persistent store")
    _add_pipeline_arguments(revise)
    revise.set_defaults(handler=lambda args: _command_run(args, revision=True))

    query = subparsers.add_parser("query", help="read versioned selection and transcode records")
    query.add_argument("--store", required=True, type=Path)
    query.add_argument("--rotation-version")
    query.add_argument("--asset")
    query.add_argument("--zone")
    query.set_defaults(handler=_command_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except Exception as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
