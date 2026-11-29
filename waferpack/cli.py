"""Command-line entry points for the waferpack demonstration pipeline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import analyze_project
from .codec import decode_layer_stream
from .generator import generate_project
from .masks import build_mask_outputs
from .ratecontrol import allocate_and_encode
from .reconstruct import reconstruct_and_score
from .revision import revise_and_compare
from .util import ensure_dir, write_json
from .verify import verify_all


def _paths(root: Path) -> tuple[Path, Path, Path]:
    return root / "project", root / "outputs" / "base", root / "outputs" / "revised"


def _run_all(root: Path, budget_bytes: int | None = None) -> dict[str, Any]:
    project, base, revised = _paths(root)
    print("[1/7] generating deterministic project")
    generate_project(project)
    print("[2/7] rasterizing masks and detecting area jumps")
    mask_report = build_mask_outputs(project, base / "masks")
    print("[3/7] measuring texture activity and distortion sensitivity")
    activity_report = analyze_project(project, base / "analysis")
    print("[4/7] allocating qsteps and encoding independent layer streams")
    allocation = allocate_and_encode(project, base, budget_bytes_override=budget_bytes)
    print("[5/7] decoding, composing, and scoring layer streams")
    reconstruction = reconstruct_and_score(project, base)
    print("[6/7] applying revision and incremental re-encode")
    revision = revise_and_compare(project, base, revised)
    print("[7/7] running independent acceptance checks")
    verification = verify_all(root)

    summary = {
        "project": str(project),
        "mask_report": mask_report,
        "activity_report": activity_report,
        "rate_plan": allocation["plan"],
        "reconstruction": reconstruction["report"],
        "revision": revision["report"],
        "verification": verification,
        "commands": {
            "full_pipeline": ".venv/bin/python -m waferpack all",
            "decode_one_layer": (
                ".venv/bin/python -m waferpack decode-layer --stream "
                "outputs/base/streams/layer_00/000000.wpl --output outputs/one_layer.npz"
            ),
        },
    }
    write_json(root / "outputs" / "summary.json", summary)
    return summary


def _decode_layer(args: argparse.Namespace) -> int:
    decoded = decode_layer_stream(args.stream)
    output = Path(args.output)
    ensure_dir(output.parent)
    np.savez_compressed(
        output,
        image=decoded.image,
        mask=decoded.mask,
        pps=np.asarray(json.dumps(decoded.pps, sort_keys=True)),
    )
    report = {
        "stream": str(args.stream),
        "output": str(output),
        "layer_id": int(decoded.pps["layer_id"]),
        "frame_index": int(decoded.pps["frame_index"]),
        "timestamp_ms": int(decoded.pps["timestamp_ms"]),
        "qstep": int(decoded.pps["qstep"]),
        "palette_version": int(decoded.pps["palette_version"]),
        "blend_version": int(decoded.pps["blend_version"]),
        "decoded_mask_pixels": int(np.count_nonzero(decoded.mask)),
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="waferpack",
        description="Layered codec demo for wafer-packaging presentation frames",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    all_parser = subparsers.add_parser("all", help="run generation through verification")
    all_parser.add_argument("--root", default=".", help="workspace root")
    all_parser.add_argument(
        "--budget-bytes", type=int, default=None, help="optional overall byte budget"
    )

    generate_parser = subparsers.add_parser("generate", help="generate deterministic sample")
    generate_parser.add_argument("--root", default=".")

    mask_parser = subparsers.add_parser("masks", help="rasterize masks and area timelines")
    mask_parser.add_argument("--root", default=".")

    analysis_parser = subparsers.add_parser("analyze", help="compute activity metrics")
    analysis_parser.add_argument("--root", default=".")

    encode_parser = subparsers.add_parser("encode", help="allocate qsteps and encode streams")
    encode_parser.add_argument("--root", default=".")
    encode_parser.add_argument(
        "--budget-bytes", type=int, default=None, help="optional overall byte budget"
    )

    reconstruct_parser = subparsers.add_parser("reconstruct", help="decode and score streams")
    reconstruct_parser.add_argument("--root", default=".")

    revision_parser = subparsers.add_parser("revise", help="incremental revision and compare")
    revision_parser.add_argument("--root", default=".")

    verify_parser = subparsers.add_parser("verify", help="run acceptance checks")
    verify_parser.add_argument("--root", default=".")

    decode_parser = subparsers.add_parser(
        "decode-layer", help="decode one self-contained layer stream"
    )
    decode_parser.add_argument("--stream", required=True)
    decode_parser.add_argument("--output", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(getattr(args, "root", ".")).resolve()
    project, base, revised = _paths(root)
    if args.command == "all":
        summary = _run_all(root, args.budget_bytes)
        print(json.dumps(summary["verification"], indent=2, sort_keys=True))
        return 0 if summary["verification"]["all_pass"] else 1
    if args.command == "generate":
        generate_project(project)
    elif args.command == "masks":
        build_mask_outputs(project, base / "masks")
    elif args.command == "analyze":
        analyze_project(project, base / "analysis")
    elif args.command == "encode":
        allocate_and_encode(project, base, budget_bytes_override=args.budget_bytes)
    elif args.command == "reconstruct":
        reconstruct_and_score(project, base)
    elif args.command == "revise":
        revise_and_compare(project, base, revised)
    elif args.command == "verify":
        report = verify_all(root)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["all_pass"] else 1
    elif args.command == "decode-layer":
        return _decode_layer(args)
    else:
        parser.error(f"unknown command {args.command}")
    return 0
