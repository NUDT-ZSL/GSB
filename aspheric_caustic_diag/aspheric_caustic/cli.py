"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .errors import BusinessError
from .generation import DEFAULT_SAMPLING_CONFIG, generate_scene, load_scene, replace_scene_lights, save_scene
from .pipeline import diagnose_scene, incremental_light_update
from .storage import latest_snapshot
from .verification import run_verification


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))


def _generate(args: argparse.Namespace) -> dict[str, Any]:
    config = dict(DEFAULT_SAMPLING_CONFIG)
    config["initial_samples"] = args.initial_samples
    config["resample_samples"] = args.resample_samples
    config["tolerance"] = args.tolerance
    config["variance_threshold"] = args.variance_threshold
    config["standard_error_threshold"] = args.sigma_threshold
    scene = generate_scene(
        seed=args.seed,
        width=args.width,
        height=args.height,
        mesh_grid_n=args.mesh_grid_n,
        defect_count=args.defects,
        sampling_config=config,
    )
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    scene_path = save_scene(scene, output / "scene.npz")
    return {
        "status": "ok",
        "command": "generate",
        "scene_path": str(scene_path),
        "scene_json": str(scene_path.with_suffix(".json")),
        "seed": scene.seed,
        "geometry_hash": scene.geometry_hash,
        "scene_hash": scene.scene_hash,
        "defect_count": len(scene.metadata.get("defects", [])),
        "lights": scene.lights.count,
        "views": len(scene.views),
        "resolution": [args.height, args.width],
        "reference_shape": list(scene.arrays["reference_irradiance"].shape),
        "normal_diff_stats": scene.metadata["normal_diff_stats"],
    }


def _diagnose(args: argparse.Namespace) -> dict[str, Any]:
    scene = load_scene(args.scene)
    report = diagnose_scene(scene, args.view, args.output, store_initial_directions=True)
    return {
        "status": "ok",
        "command": "diagnose",
        "report_path": report["report_path"],
        "view_id": report["view"]["view_id"],
        "snapshot": report["snapshot"],
        "sampling": report["sampling"],
        "convergence": {
            key: report["convergence"][key]
            for key in (
                "converged_pixels",
                "valid_pixels",
                "converged_fraction",
                "mean_absolute_error",
                "rms_error",
                "max_absolute_error",
                "unconverged_pixel_count",
                "tolerance",
            )
        },
        "attribution_summary": report["attribution"]["summary"],
        "diagnostics": report["diagnostics"],
        "initial_directions_artifact": report["initial_directions_artifact"],
    }


def _move_light(args: argparse.Namespace) -> dict[str, Any]:
    scene = load_scene(args.scene)
    index = args.light_index
    if args.light_id is not None:
        try:
            index = scene.lights.index(args.light_id)
        except KeyError as exc:
            from .errors import E_LIGHT_NOT_FOUND

            raise BusinessError(E_LIGHT_NOT_FOUND, f"light id not found: {args.light_id}") from exc
    if index is None:
        raise BusinessError("E_INVALID_ARGUMENT", "either --light-index or --light-id is required")
    if index < 0 or index >= scene.lights.count:
        from .errors import E_LIGHT_NOT_FOUND

        raise BusinessError(E_LIGHT_NOT_FOUND, f"light index outside 0..{scene.lights.count - 1}")

    moved = replace_scene_lights(
        scene,
        scene.lights.changed(
            index,
            delta=tuple(args.delta),
            intensity_delta=args.intensity_delta,
            new_intensity=args.new_intensity,
        ),
    )
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    moved_path = save_scene(moved, output / "scene_moved.npz")
    snapshot = args.snapshot
    if snapshot is None:
        snapshot = latest_snapshot(output, view_index=args.view, kind="full")
    report = incremental_light_update(
        moved,
        args.view,
        snapshot,
        output,
        light_index=index,
        run_full_check=True,
    )
    return {
        "status": "ok",
        "command": "move-light",
        "moved_scene_path": str(moved_path),
        "report_path": report["report_path"],
        "changed_light": report["incremental_update"]["changed_light"],
        "affected_pixels": report["incremental_update"]["affected_pixels"],
        "local_vs_full": report["incremental_update"]["local_vs_full"],
        "snapshot": report["snapshot"],
        "diagnostics": report["diagnostics"],
    }


def _verify(args: argparse.Namespace) -> dict[str, Any]:
    return run_verification(
        output_root=args.output,
        seed=args.seed,
        width=args.width,
        height=args.height,
        mesh_grid_n=args.mesh_grid_n,
        view_index=args.view,
        light_index=args.light_index,
        delta=tuple(args.delta),
        intensity_delta=args.intensity_delta,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aspheric-caustic-diagnostic",
        description="Deterministic aspheric-mirror caustic diagnostics using NumPy only.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic scene and analytic reference")
    generate.add_argument("--output", required=True, help="project-local output directory")
    generate.add_argument("--seed", type=int, default=20261206)
    generate.add_argument("--width", type=int, default=64)
    generate.add_argument("--height", type=int, default=64)
    generate.add_argument("--mesh-grid-n", type=int, default=49)
    generate.add_argument("--defects", type=int, default=3)
    generate.add_argument("--initial-samples", type=int, default=DEFAULT_SAMPLING_CONFIG["initial_samples"])
    generate.add_argument("--resample-samples", type=int, default=DEFAULT_SAMPLING_CONFIG["resample_samples"])
    generate.add_argument("--tolerance", type=float, default=DEFAULT_SAMPLING_CONFIG["tolerance"])
    generate.add_argument(
        "--variance-threshold", type=float, default=DEFAULT_SAMPLING_CONFIG["variance_threshold"]
    )
    generate.add_argument(
        "--sigma-threshold", type=float, default=DEFAULT_SAMPLING_CONFIG["standard_error_threshold"]
    )
    generate.set_defaults(func=_generate)

    diagnose = subparsers.add_parser("diagnose", help="sample caustics, resample, classify, and snapshot one view")
    diagnose.add_argument("--scene", required=True)
    diagnose.add_argument("--output", required=True)
    diagnose.add_argument("--view", type=int, default=0)
    diagnose.set_defaults(func=_diagnose)

    move = subparsers.add_parser("move-light", help="move/adjust one lamp and locally recompute plus full-check")
    move.add_argument("--scene", required=True, help="base scene before the lamp change")
    move.add_argument("--output", required=True, help="output directory containing the prior snapshot and new artifacts")
    move.add_argument("--snapshot", help="explicit prior full snapshot; defaults to latest for the view")
    move.add_argument("--view", type=int, default=0)
    move.add_argument("--light-index", type=int)
    move.add_argument("--light-id")
    move.add_argument("--delta", type=float, nargs=3, default=[0.05, 0.0, 0.0], metavar=("DX", "DY", "DZ"))
    move.add_argument("--intensity-delta", type=float, default=0.0)
    move.add_argument("--new-intensity", type=float)
    move.set_defaults(func=_move_light)

    verify = subparsers.add_parser("verify", help="run the complete acceptance scenario")
    verify.add_argument("--output", required=True)
    verify.add_argument("--seed", type=int, default=20261206)
    verify.add_argument("--width", type=int, default=64)
    verify.add_argument("--height", type=int, default=64)
    verify.add_argument("--mesh-grid-n", type=int, default=49)
    verify.add_argument("--view", type=int, default=0)
    verify.add_argument("--light-index", type=int, default=5)
    verify.add_argument("--delta", type=float, nargs=3, default=[0.05, 0.0, 0.0], metavar=("DX", "DY", "DZ"))
    verify.add_argument("--intensity-delta", type=float, default=0.08)
    verify.set_defaults(func=_verify)

    demo = subparsers.add_parser("demo", help="alias of verify for a one-command local run")
    for action in verify._actions:
        if action.dest != "help":
            demo._add_action(action)
    demo.set_defaults(func=_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except BusinessError as exc:
        _print_json(exc.as_dict())
        return 2
    _print_json(result)
    return 0 if result.get("status") in ("ok", "passed") else 1
