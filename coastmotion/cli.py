from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .demo import write_demo_batch
from .geometry import CLASS_LABEL_ZH, CLASS_NAMES, ShorelineModel
from .model import ControlPoint
from .pipeline import generate_batch
from .storage import compare_segment, frame_lookup
from .verify import verify_batch


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _generate(args: argparse.Namespace) -> int:
    progress = None if args.quiet else (lambda message: print(message, file=sys.stderr))
    manifest = generate_batch(
        args.input,
        args.out,
        database_path=args.db,
        frame_format=args.frame_format,
        profile=args.profile,
        progress=progress,
    )
    if not args.quiet:
        _print_json(
            {
                "run_id": manifest["run_id"],
                "sequence_count": manifest["sequence_count"],
                "frame_count": manifest["frame_count"],
                "status": manifest["status"],
                "resources": manifest["resources"],
                "manifest": str(Path(args.out).resolve() / "manifest.json"),
                "catalog": str(Path(args.out).resolve() / "catalog.json"),
                "database": manifest["database_path"],
            }
        )
    return 0 if manifest["status"] != "failed" else 1


def _verify(args: argparse.Namespace) -> int:
    report = verify_batch(args.input, args.out, report_path=args.report)
    if args.json:
        _print_json(report)
    else:
        for check in report["checks"]:
            marker = "PASS" if check["ok"] else "FAIL"
            print(f"[{marker}] {check['check_id']}: value={check['value']} limit={check['limit']}")
            for detail in check.get("details", [])[:8]:
                print(f"       {detail}")
        print(f"overall: {'PASS' if report['ok'] else 'FAIL'}")
    return 0 if report["ok"] else 1


def _demo(args: argparse.Namespace) -> int:
    write_demo_batch(
        args.path,
        sequence_count=args.sequences,
        width=args.width,
        height=args.height,
        frames=args.frames,
        fps=args.fps,
        pan_px=args.pan,
        anomalies=args.anomalies,
    )
    print(str(Path(args.path).resolve()))
    return 0


def _frame(args: argparse.Namespace) -> int:
    record = frame_lookup(
        args.db,
        segment_id=args.segment,
        year=args.year,
        frame_index=args.frame,
        run_id=args.run_id,
        sequence_id=args.sequence,
    )
    if record is None:
        print("frame not found", file=sys.stderr)
        return 2
    _print_json(record)
    return 0


def _trace(args: argparse.Namespace) -> int:
    record = frame_lookup(
        args.db,
        segment_id=args.segment,
        year=args.year,
        frame_index=args.frame,
        run_id=args.run_id,
        sequence_id=args.sequence,
    )
    if record is None:
        print("frame not found", file=sys.stderr)
        return 2
    provenance = record.get("provenance") or {}
    points = [
        ControlPoint(
            point_id=str(point["id"]),
            x=float(point["x"]),
            y=float(point["y"]),
        )
        for point in provenance.get("control_points", [])
    ]
    source_size = provenance.get("source_size_px") or record.get("frame_size_px") or [1, 1]
    shoreline = ShorelineModel(
        points=points,
        image_width=int(source_size[0]),
        image_height=int(source_size[1]),
        sea_side=str(provenance.get("sea_side", "top")),
        revetment_width_px=float(provenance.get("revetment_width_px", 14.0)),
    )
    crop_x, crop_y = record["crop_origin_px"]
    world_x = float(crop_x + args.x)
    world_y = float(crop_y + args.y)
    class_id = int(shoreline.class_at(np.asarray([world_x]), np.asarray([world_y]))[0])
    containing = []
    for region in record.get("extension_regions", []):
        box = region["bbox_px"]
        if box[0] <= args.x < box[2] and box[1] <= args.y < box[3]:
            containing.append(region)
    result = {
        "segment_id": record["segment_id"],
        "year": record["year"],
        "sequence_id": record["sequence_id"],
        "frame_index": record["frame_index"],
        "pixel_local": [args.x, args.y],
        "pixel_world": [world_x, world_y],
        "class": CLASS_NAMES[class_id],
        "class_zh": CLASS_LABEL_ZH[class_id],
        "inside_source": (
            0 <= world_x < int(source_size[0]) and 0 <= world_y < int(source_size[1])
        ),
        "extension_regions": containing,
        "nearest_control_point": shoreline.nearest_point_id(world_x, world_y),
        "motion_direction": record.get("motion_direction"),
        "cumulative_pan_px": record.get("cumulative_pan_px"),
        "pose": {
            "crop_origin_px": record["crop_origin_px"],
            "yaw_deg": record["yaw_deg"],
            "pitch_deg": record["pitch_deg"],
        },
        "basis_control_points": sorted(
            {
                point_id
                for region in containing
                for point_id in region.get("basis_control_points", [])
            }
        ),
    }
    _print_json(result)
    return 0


def _compare(args: argparse.Namespace) -> int:
    result = compare_segment(args.db, args.segment)
    _print_json(result)
    return 0 if result["year_count"] else 2


def _catalog(args: argparse.Namespace) -> int:
    catalog_path = Path(args.out).expanduser().resolve() / "catalog.json"
    if not catalog_path.exists():
        print("catalog not found", file=sys.stderr)
        return 2
    _print_json(json.loads(catalog_path.read_text(encoding="utf-8")))
    return 0


def _benchmark(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    input_path = out / "benchmark_input.json"
    write_demo_batch(
        input_path,
        sequence_count=args.sequences,
        width=args.width,
        height=args.height,
        frames=args.frames,
        fps=args.fps,
        pan_px=args.pan,
        anomalies=False,
    )
    manifest = generate_batch(
        input_path,
        out / "run",
        database_path=out / "run" / "review.sqlite",
        frame_format=args.frame_format,
        profile="balanced",
        progress=None if args.quiet else (lambda message: print(message, file=sys.stderr)),
    )
    report = verify_batch(input_path, out / "run", report_path=out / "run" / "verify.json")
    summary = {
        "manifest": str(out / "run" / "manifest.json"),
        "verify_report": str(out / "run" / "verify.json"),
        "sequence_count": manifest["sequence_count"],
        "frame_count": manifest["frame_count"],
        "elapsed_sec": manifest["resources"].get("batch_elapsed_sec"),
        "peak_rss_mib": manifest["resources"].get("batch_peak_rss_mib"),
        "max_sequence_elapsed_sec": manifest["resources"].get("elapsed_sec"),
        "resource_ok": manifest["resources"].get("ok"),
        "batch_resource_ok": manifest["resources"].get("batch_15min_768mib_ok"),
        "verify_ok": report["ok"],
        "failed_checks": [check["check_id"] for check in report["checks"] if not check["ok"]],
    }
    _print_json(summary)
    return 0 if report["ok"] and manifest["resources"].get("ok") else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coastmotion",
        description="Offline coastal shoreline-motion frame and provenance kernel",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="render a batch of coastal motion sequences")
    generate.add_argument("--input", required=True)
    generate.add_argument("--out", "--output", dest="out", required=True)
    generate.add_argument("--db", default=None)
    generate.add_argument("--frame-format", choices=["png", "jpg", "jpeg"], default=None)
    generate.add_argument("--profile", choices=["fast", "compact", "balanced"], default="balanced")
    generate.add_argument("--quiet", action="store_true")
    generate.set_defaults(handler=_generate)

    verify = subparsers.add_parser("verify", help="recompute acceptance metrics from delivered frames")
    verify.add_argument("--input", required=True)
    verify.add_argument("--out", "--output", dest="out", required=True)
    verify.add_argument("--report", default=None)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=_verify)

    demo = subparsers.add_parser("demo", help="write a deterministic synthetic coastal batch")
    demo.add_argument("--path", required=True)
    demo.add_argument("--sequences", type=int, default=3)
    demo.add_argument("--width", type=int, default=1024)
    demo.add_argument("--height", type=int, default=768)
    demo.add_argument("--frames", type=int, default=90)
    demo.add_argument("--fps", type=float, default=30.0)
    demo.add_argument("--pan", type=int, default=None)
    demo.add_argument("--anomalies", action="store_true")
    demo.set_defaults(handler=_demo)

    frame = subparsers.add_parser("frame", help="retrieve one frame's pose, extension range and provenance")
    frame.add_argument("--db", required=True)
    frame.add_argument("--segment", required=True)
    frame.add_argument("--year", required=True)
    frame.add_argument("--frame", type=int, required=True)
    frame.add_argument("--run-id", default=None)
    frame.add_argument("--sequence", default=None)
    frame.set_defaults(handler=_frame)

    trace = subparsers.add_parser("trace", help="trace one output pixel to class, control points and motion")
    trace.add_argument("--db", required=True)
    trace.add_argument("--segment", required=True)
    trace.add_argument("--year", required=True)
    trace.add_argument("--frame", type=int, required=True)
    trace.add_argument("--x", type=int, required=True)
    trace.add_argument("--y", type=int, required=True)
    trace.add_argument("--run-id", default=None)
    trace.add_argument("--sequence", default=None)
    trace.set_defaults(handler=_trace)

    compare = subparsers.add_parser("compare", help="compare all delivered years for one coast segment")
    compare.add_argument("--db", required=True)
    compare.add_argument("--segment", required=True)
    compare.set_defaults(handler=_compare)

    catalog = subparsers.add_parser("catalog", help="print the segment/year delivery catalog")
    catalog.add_argument("--out", required=True)
    catalog.set_defaults(handler=_catalog)

    benchmark = subparsers.add_parser("benchmark", help="generate, render and verify a synthetic load")
    benchmark.add_argument("--out", required=True)
    benchmark.add_argument("--sequences", type=int, default=18)
    benchmark.add_argument("--width", type=int, default=2048)
    benchmark.add_argument("--height", type=int, default=1536)
    benchmark.add_argument("--frames", type=int, default=90)
    benchmark.add_argument("--fps", type=float, default=30.0)
    benchmark.add_argument("--pan", type=int, default=None)
    benchmark.add_argument("--frame-format", choices=["png", "jpg", "jpeg"], default="jpg")
    benchmark.add_argument("--quiet", action="store_true")
    benchmark.set_defaults(handler=_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0].startswith("--") and any(
        token in argv for token in ("--input", "--out", "--output")
    ) and argv[0] != "--version":
        argv = ["generate", *argv]
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
