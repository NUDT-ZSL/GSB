"""Command-line interface for local garment UV validation."""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

import numpy as np

from .distortion import compute_distortion
from .errors import GarmentUVError
from .generate import SAMPLE_NAMES, generate_sample
from .mesh import Mesh, load_mesh, parse_constraints
from .optimize import optimize_seams
from .parametric import unwrap_mesh
from .pipeline import run_pipeline
from .storage import RecordStore
from .texture import Texture
from .topology import analyze_mesh


def _write_json(payload: Any, path: str | Path | None = None, *, compact: bool = False) -> None:
    text = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        indent=None if compact else 2,
        separators=(",", ":") if compact else None,
    )
    if path is None:
        print(text)
    else:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")


def _constraints_payload(path: str | None) -> dict[str, Any] | None:
    if path is None:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(payload.get("constraints", payload))


def _mesh_with_constraints(mesh: Mesh, payload: dict[str, Any] | None) -> Mesh:
    if payload is None:
        return mesh
    constraints = parse_constraints(payload)
    return replace(mesh, constraints=constraints)


def _seam_length(mesh: Mesh, cuts) -> float:
    return float(
        sum(
            np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
            for a, b in cuts
        )
    )


def command_generate(args: argparse.Namespace) -> dict[str, Any]:
    if args.name == "all":
        names = list(SAMPLE_NAMES)
    else:
        names = [args.name]
    root = Path(args.output)
    written: dict[str, Any] = {}
    for name in names:
        sample = generate_sample(name, seed=args.seed)
        paths = sample.write(root)
        written[name] = {
            **paths,
            "mesh_fingerprint": sample.mesh.fingerprint(),
            "texture_digest": sample.texture_digest(),
        }
    return {
        "ok": True,
        "seed": args.seed,
        "output": str(root),
        "samples": written,
    }


def command_analyze(args: argparse.Namespace) -> dict[str, Any]:
    mesh = _mesh_with_constraints(load_mesh(args.mesh), _constraints_payload(args.constraints))
    return {"ok": True, "analysis": analyze_mesh(mesh, mesh.seams)}


def command_unwrap(args: argparse.Namespace) -> dict[str, Any]:
    mesh = _mesh_with_constraints(load_mesh(args.mesh), _constraints_payload(args.constraints))
    if args.optimize:
        optimization = optimize_seams(mesh, mesh.constraints)
        result = {
            "ok": True,
            "optimization": optimization.to_dict(include_uv=True),
        }
    else:
        unwrap = unwrap_mesh(mesh, mesh.seams, mesh.constraints)
        distortion = compute_distortion(mesh, unwrap, mesh.constraints)
        result = {
            "ok": True,
            "unwrap": unwrap.to_dict(),
            "distortion": distortion.to_dict(),
        }
    return result


def command_run(args: argparse.Namespace) -> dict[str, Any]:
    mesh = _mesh_with_constraints(load_mesh(args.mesh), _constraints_payload(args.constraints))
    texture = Texture.from_path(
        args.texture, wrap=mesh.constraints.texture_wrap
    )
    report = run_pipeline(
        mesh,
        texture,
        constraints=mesh.constraints,
        optimize=not args.no_optimize,
        include_texture_samples=args.include_texture_samples,
    )
    if args.store:
        store = RecordStore(args.store)
        record_id = args.record_id
        texture_digest = hashlib.sha256(Path(args.texture).read_bytes()).hexdigest()
        if args.no_optimize:
            final_unwrap = unwrap_mesh(mesh, mesh.seams, mesh.constraints)
            final_distortion = compute_distortion(
                mesh, final_unwrap, mesh.constraints
            )
            store.save_result(
                record_id,
                mesh,
                final_unwrap,
                final_distortion,
                seam_length=_seam_length(mesh, final_unwrap.cut_edges),
                texture_digest=texture_digest,
                parameters=mesh.constraints.to_dict(),
                extra={"source_report": args.output, "optimized": False},
            )
        else:
            optimization = optimize_seams(mesh, mesh.constraints)
            store.save(
                record_id,
                mesh,
                optimization,
                texture_digest=texture_digest,
                parameters=mesh.constraints.to_dict(),
                extra={"source_report": args.output, "optimized": True},
            )
        report["record"] = {"store": args.store, "record_id": record_id}
    if args.output:
        _write_json(report, args.output)
    return report


def command_compare(args: argparse.Namespace) -> dict[str, Any]:
    mesh = load_mesh(args.mesh)
    store = RecordStore(args.store)
    return {
        "ok": True,
        **store.compare(args.id_a, args.id_b, mesh=mesh),
    }


def command_demo(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.output_dir)
    sample_dir = root / "samples"
    report_dir = root / "reports"
    store = RecordStore(root / "records")
    sample_dir.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {}
    for name in SAMPLE_NAMES:
        sample = generate_sample(name, seed=args.seed)
        sample.write(sample_dir)
        texture = Texture.from_array(
            sample.texture, wrap=sample.mesh.constraints.texture_wrap
        )
        report = run_pipeline(
            sample.mesh,
            texture,
            constraints=sample.mesh.constraints,
            optimize=True,
        )
        report_path = report_dir / f"{name}.report.json"
        _write_json(report, report_path)

        initial_unwrap = unwrap_mesh(
            sample.mesh, sample.mesh.seams, sample.mesh.constraints
        )
        initial_distortion = compute_distortion(
            sample.mesh, initial_unwrap, sample.mesh.constraints
        )
        initial_id = f"{name}-initial"
        optimized_id = f"{name}-optimized"
        store.save_result(
            initial_id,
            sample.mesh,
            initial_unwrap,
            initial_distortion,
            seam_length=_seam_length(sample.mesh, initial_unwrap.cut_edges),
            texture_digest=sample.texture_digest(),
            parameters=sample.mesh.constraints.to_dict(),
            extra={"stage": "initial"},
        )
        optimization = optimize_seams(sample.mesh, sample.mesh.constraints)
        store.save(
            optimized_id,
            sample.mesh,
            optimization,
            texture_digest=sample.texture_digest(),
            parameters=sample.mesh.constraints.to_dict(),
            extra={"stage": "optimized"},
        )
        comparison = store.compare(initial_id, optimized_id, mesh=sample.mesh)
        summary[name] = {
            "mesh_fingerprint": sample.mesh.fingerprint(),
            "texture_digest": sample.texture_digest(),
            "initial_seams": len(initial_unwrap.cut_edges),
            "final_seams": len(optimization.final_cuts),
            "initial_angle_error": initial_distortion.weighted_angle_error,
            "final_angle_error": optimization.final_distortion.weighted_angle_error,
            "initial_seam_length": comparison["seam_length_a"],
            "final_seam_length": comparison["seam_length_b"],
            "seam_length_difference": comparison["seam_length_difference"],
            "final_target": optimization.target,
            "optimization_rounds": len(optimization.rounds),
            "texture_seam_max_difference": report["texture"]["seam_report"][
                "max_pixel_difference"
            ],
            "texture_seam_exceeded_edges": report["texture"]["seam_report"][
                "exceeded_edge_count"
            ],
            "report": str(report_path),
        }
    manifest = {
        "ok": True,
        "seed": args.seed,
        "output_dir": str(root),
        "samples": summary,
    }
    _write_json(manifest, root / "demo-summary.json")
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="garment-uv",
        description="Local garment mesh unwrap, seam optimization and texture seam checks",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser(
        "generate", help="write deterministic sample meshes and textures"
    )
    generate_parser.add_argument(
        "--name", choices=["all", *SAMPLE_NAMES], default="all"
    )
    generate_parser.add_argument("--seed", type=int, default=20261205)
    generate_parser.add_argument("--output", default="artifacts/samples")
    generate_parser.set_defaults(handler=command_generate)

    analyze_parser = subparsers.add_parser(
        "analyze", help="validate mesh and print cut components and boundary loops"
    )
    analyze_parser.add_argument("--mesh", required=True)
    analyze_parser.add_argument("--constraints")
    analyze_parser.set_defaults(handler=command_analyze)

    unwrap_parser = subparsers.add_parser(
        "unwrap", help="run LSCM and distortion, optionally with seam optimization"
    )
    unwrap_parser.add_argument("--mesh", required=True)
    unwrap_parser.add_argument("--constraints")
    unwrap_parser.add_argument("--optimize", action="store_true")
    unwrap_parser.set_defaults(handler=command_unwrap)

    run_parser = subparsers.add_parser(
        "run", help="run the full pipeline with a fabric texture"
    )
    run_parser.add_argument("--mesh", required=True)
    run_parser.add_argument("--texture", required=True)
    run_parser.add_argument("--constraints")
    run_parser.add_argument("--output")
    run_parser.add_argument("--store")
    run_parser.add_argument("--record-id", default="latest")
    run_parser.add_argument("--no-optimize", action="store_true")
    run_parser.add_argument("--include-texture-samples", action="store_true")
    run_parser.set_defaults(handler=command_run)

    compare_parser = subparsers.add_parser(
        "compare", help="compare two versioned records for the same mesh fingerprint"
    )
    compare_parser.add_argument("--store", required=True)
    compare_parser.add_argument("--mesh", required=True)
    compare_parser.add_argument("--id-a", required=True)
    compare_parser.add_argument("--id-b", required=True)
    compare_parser.set_defaults(handler=command_compare)

    demo_parser = subparsers.add_parser(
        "demo", help="generate and validate all three analytic samples"
    )
    demo_parser.add_argument("--seed", type=int, default=20261205)
    demo_parser.add_argument("--output-dir", default="artifacts/demo")
    demo_parser.set_defaults(handler=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        arguments = [
            "demo",
            "--seed",
            "20261205",
            "--output-dir",
            "artifacts/demo",
        ]
    args = parser.parse_args(arguments)
    if not hasattr(args, "handler"):
        parser.print_help()
        return 0
    try:
        result = args.handler(args)
    except GarmentUVError as exc:
        _write_json(exc.to_dict())
        return 2
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        _write_json(
            {
                "ok": False,
                "code": "E_RUNTIME",
                "message": str(exc),
            }
        )
        return 1
    _write_json(result)
    return 0
