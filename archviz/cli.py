"""Command-line interface for all preview pipeline components."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from .analysis import analyze_view, load_reference
from .edits import apply_edit, load_edit
from .errors import ArchvizError, parse_error_payload
from .generator import generate_demo_scene
from .geometry import Geometry, build_gbuffer
from .io import atomic_output_dir, read_json, write_json, write_npy
from .pipeline import (
    analyze_state,
    build_render_state,
    incremental_edit,
)
from .reference import render_references
from .scene import load_scene, scene_reference_path
from .writer import save_analysis_tree, save_render_tree, view_directory_names


def _resolution(value: str) -> tuple[int, int]:
    try:
        height_text, width_text = value.lower().split("x", 1)
        height, width = int(height_text), int(width_text)
    except (ValueError, AttributeError):
        raise argparse.ArgumentTypeError("resolution must be HEIGHTxWIDTH")
    if height <= 0 or width <= 0:
        raise argparse.ArgumentTypeError("resolution dimensions must be positive")
    return height, width


def _print(payload: dict, stream=None) -> None:
    stream = stream or sys.stdout
    json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=False)
    stream.write("\n")


def command_generate(args: argparse.Namespace) -> dict:
    path = generate_demo_scene(
        args.out,
        seed=args.seed,
        resolution=args.resolution,
    )
    return {
        "ok": True,
        "scene": str(path),
        "out": str(Path(args.out).resolve()),
        "seed": args.seed,
        "resolution": list(args.resolution),
    }


def command_validate(args: argparse.Namespace) -> dict:
    scene = load_scene(args.scene)
    result = {
        "ok": True,
        "scene_id": scene.scene_id,
        "views": [camera.id for camera in scene.cameras],
        "materials": sorted(scene.materials),
        "lights": [light.id for light in scene.lights],
        "probe_spacing": scene.probe_spacing,
    }
    if args.edit:
        edit = load_edit(args.edit)
        applied = apply_edit(scene, edit)
        result["edit"] = {
            "valid": True,
            "kind": applied.kind,
            "target_id": applied.target_id,
        }
    return result


def command_render(args: argparse.Namespace) -> dict:
    scene = load_scene(args.scene)
    if args.view:
        selected = set(args.view)
        unknown = selected - {camera.id for camera in scene.cameras}
        if unknown:
            raise ArchvizError(
                "E_CAMERA_NOT_FOUND",
                "$.view",
                f"Unknown camera view(s): {', '.join(sorted(unknown))}",
            )
        scene.cameras = [camera for camera in scene.cameras if camera.id in selected]
    with atomic_output_dir(Path(args.out)) as staging:
        state = build_render_state(scene)
        analyses = None
        if not args.no_analysis:
            analyses = analyze_state(state, require_reference=True)
        view_names = save_render_tree(
            staging,
            state,
            analyses=analyses,
            include_catalogs=True,
            include_references=True,
        )
        result = {
            "ok": True,
            "out": str(Path(args.out).resolve()),
            "scene_id": scene.scene_id,
            "views": {
                camera.id: {
                    **state.views[camera.id].stats,
                    "directory": f"views/{view_names[camera.id]}",
                }
                for camera in scene.cameras
            },
            "cache_entries": len(state.cache.entries),
            "probe_grid": list(state.probes.dims),
            "analysis": "analysis/analysis.json" if analyses is not None else None,
        }
    return result


def command_analyze(args: argparse.Namespace) -> dict:
    scene = load_scene(args.scene)
    render_dir = Path(args.render_dir).resolve()
    manifest_path = render_dir / "manifest.json"
    manifest = read_json(manifest_path)
    mapping = {item["id"]: item["directory"] for item in manifest["views"]}
    geometry = Geometry(scene)
    analyses = {}
    for camera in scene.cameras:
        if camera.id not in mapping:
            continue
        gbuffer = build_gbuffer(scene, camera, geometry)
        preview_path = render_dir / "views" / mapping[camera.id] / "final.npy"
        try:
            preview = np.load(preview_path, allow_pickle=False)
        except (OSError, ValueError) as exc:
            raise ArchvizError(
                "E_RENDER_MISSING",
                f"$.views.{camera.id}.final",
                f"Cannot read rendered preview {preview_path}: {exc}",
            )
        reference_path = scene_reference_path(scene, camera)
        reference = load_reference(reference_path, *scene.resolution)
        analyses[camera.id] = analyze_view(
            scene,
            gbuffer,
            camera.id,
            preview,
            reference,
        )
    view_names = view_directory_names(scene)
    with atomic_output_dir(render_dir / "analysis") as staging:
        save_analysis_tree(staging, analyses, view_names)
    return {
        "ok": True,
        "render_dir": str(render_dir),
        "analysis": "analysis/analysis.json",
        "aggregate": json.loads(
            (render_dir / "analysis" / "analysis.json").read_text(encoding="utf-8")
        )["aggregate"],
    }


def command_incremental(args: argparse.Namespace) -> dict:
    scene = load_scene(args.scene)
    edit_payload = load_edit(args.edit)
    # Validate before publishing or touching an existing output directory.
    apply_edit(scene, edit_payload)
    with atomic_output_dir(Path(args.out)) as staging:
        local, full, baseline, edit, report = incremental_edit(scene, edit_payload)
        local.scene = edit.scene
        save_render_tree(
            staging,
            local,
            analyses=None,
            include_catalogs=True,
            include_references=True,
        )
        save_render_tree(
            staging / "baseline",
            baseline,
            analyses=None,
            include_catalogs=False,
            include_references=False,
        )
        save_render_tree(
            staging / "full",
            full,
            analyses=None,
            include_catalogs=False,
            include_references=False,
        )
        write_json(
            staging / "edit_applied.json",
            {
                "kind": edit.kind,
                "target_id": edit.target_id,
                "payload": edit.payload,
            },
        )
        invalidation = {
            "candidate_entry_count": report["candidate_entry_count"],
            "candidate_probe_count": report["candidate_probe_count"],
            "candidate_views": report["candidate_views"],
            "recomputed_views": report["recomputed_views"],
            "affected_views": report["affected_views"],
            "invalidated_entry_ids": report["invalidated_entry_ids"],
            "invalidated_probe_indices": report["invalidated_probe_indices"],
            "reused_entry_count": report["reused_entry_count"],
            "invalidation_match": report["invalidation_match"],
        }
        consistency = {
            "local_vs_full": report["local_vs_full"],
            "affected_views": report["affected_views"],
            "baseline_vs_full_changed_views": report["baseline_vs_full_changed_views"],
            "missing_views": report["missing_views"],
            "extra_views": report["extra_views"],
            "affected_view_match": report["affected_view_match"],
            "invalidated_entry_ids": report["invalidated_entry_ids"],
            "actual_changed_entry_ids": report["actual_changed_entry_ids"],
            "full_changed_entry_ids": report["full_changed_entry_ids"],
            "invalidated_probe_indices": report["invalidated_probe_indices"],
            "actual_changed_probe_indices": report["actual_changed_probe_indices"],
            "full_changed_probe_indices": report["full_changed_probe_indices"],
            "invalidation_match": report["invalidation_match"],
        }
        write_json(staging / "invalidation.json", invalidation)
        write_json(staging / "consistency.json", consistency)
        result = {
            "ok": True,
            "out": str(Path(args.out).resolve()),
            "edit": report["edit"],
            "affected_views": report["affected_views"],
            "missing_views": report["missing_views"],
            "extra_views": report["extra_views"],
            "invalidated_entry_count": len(report["invalidated_entry_ids"]),
            "invalidated_probe_count": len(report["invalidated_probe_indices"]),
            "invalidation_match": report["invalidation_match"],
            "local_vs_full_exact": report["local_vs_full"]["matches_exactly"],
            "max_abs_pixel_difference": report["local_vs_full"][
                "max_abs_pixel_difference"
            ],
            "consistency": "consistency.json",
            "invalidation": "invalidation.json",
        }
    return result


def command_bake_reference(args: argparse.Namespace) -> dict:
    scene = load_scene(args.scene)
    geometry = Geometry(scene)
    references = render_references(scene, geometry)
    base = scene.source_path.parent if scene.source_path else Path.cwd()
    outputs = []
    for camera in scene.cameras:
        path = scene_reference_path(scene, camera)
        if path is None:
            path = base / "reference" / f"{camera.id}.npy"
        write_npy(path, references[camera.id].display.astype(np.float32))
        outputs.append(str(path))
    return {"ok": True, "references": outputs}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m archviz",
        description="Deterministic architectural preview with irradiance caches and probes",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate deterministic demo scene")
    generate.add_argument("--out", required=True, help="Output scene directory")
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--resolution", type=_resolution, default=(72, 96))
    generate.set_defaults(func=command_generate)

    validate = subparsers.add_parser("validate", help="Validate scene and optional edit")
    validate.add_argument("--scene", required=True)
    validate.add_argument("--edit")
    validate.set_defaults(func=command_validate)

    render = subparsers.add_parser("render", help="Render every camera view")
    render.add_argument("--scene", required=True)
    render.add_argument("--out", required=True)
    render.add_argument("--no-analysis", action="store_true")
    render.add_argument(
        "--view",
        action="append",
        help="Render only this camera id (repeatable); default renders all views",
    )
    render.set_defaults(func=command_render)

    analyze = subparsers.add_parser("analyze", help="Compare a render tree with references")
    analyze.add_argument("--scene", required=True)
    analyze.add_argument("--render-dir", required=True)
    analyze.set_defaults(func=command_analyze)

    incremental = subparsers.add_parser(
        "incremental",
        aliases=["edit"],
        help="Apply one edit, run local recompute, and verify against full recompute",
    )
    incremental.add_argument("--scene", required=True)
    incremental.add_argument("--edit", required=True)
    incremental.add_argument("--out", required=True)
    incremental.set_defaults(func=command_incremental)

    reference = subparsers.add_parser(
        "bake-reference",
        help="Bake higher-sample reference images into the scene",
    )
    reference.add_argument("--scene", required=True)
    reference.set_defaults(func=command_bake_reference)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except ArchvizError as exc:
        _print({"ok": False, "error": exc.as_dict()}, stream=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - final safety net
        payload = parse_error_payload(exc)
        _print({"ok": False, "error": payload}, stream=sys.stderr)
        return 1
    _print(result)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
