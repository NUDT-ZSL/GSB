from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from .evaluation import evaluate_project
from .incremental import build_incremental, verify_incremental
from .io import load_json, write_json
from .sample import (
    SAMPLE_SEED,
    generate_project,
    generate_revision_sets,
    generate_revisions,
)
from .scene import Scene
from .timeline import build_timeline
from .util import canonical_fingerprint
from .validation import validate_project


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="camp-teaching",
        description="Camp equipment teaching visibility and incremental analysis",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate a teaching project")
    validate.add_argument("--project", "-p", required=True)

    frames = subparsers.add_parser("frames", help="compute integer teaching frame ranges")
    frames.add_argument("--project", "-p", required=True)

    visibility = subparsers.add_parser(
        "visibility", help="evaluate step-camera visibility and causes"
    )
    visibility.add_argument("--project", "-p", required=True)

    evaluate = subparsers.add_parser(
        "evaluate", help="run full timeline, visibility, cause, and reachability analysis"
    )
    evaluate.add_argument("--project", "-p", required=True)

    query = subparsers.add_parser(
        "query", help="find the first blocker from a camera toward a point or direction"
    )
    query.add_argument("--project", "-p", required=True)
    query.add_argument("--camera-id", required=True)
    target_or_direction = query.add_mutually_exclusive_group()
    target_or_direction.add_argument("--target", nargs=3, type=float)
    target_or_direction.add_argument("--direction", nargs=3, type=float)
    query.add_argument("--max-distance", type=float, default=100.0)

    incremental = subparsers.add_parser(
        "incremental", help="apply local revisions and recompute the dependency closure"
    )
    incremental.add_argument("--project", "-p", required=True)
    incremental.add_argument("--revision", "-r", required=True)
    incremental.add_argument("--base-result", "-b")

    verify = subparsers.add_parser(
        "verify", help="compare incremental results with a full recomputation"
    )
    verify.add_argument("--project", "-p", required=True)
    verify.add_argument("--revision", "-r", required=True)

    generate = subparsers.add_parser(
        "generate-sample", help="write the deterministic sample project"
    )
    generate.add_argument("--seed", type=int, default=SAMPLE_SEED)
    generate.add_argument(
        "--output", default="data/camp_teaching_project.json"
    )
    generate.add_argument(
        "--revision-output", default="data/camp_teaching_revisions.json"
    )
    generate.add_argument("--revision-dir", default="data/revisions")
    return parser


def _invalid_payload(failure, mode: str) -> dict[str, Any]:
    payload = failure.to_dict()
    payload["mode"] = mode
    return payload


def _load_validated(path: str) -> dict[str, Any]:
    project = load_json(path)
    validate_project(project)
    return project


def _validate_summary(project: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "schema_version": 1,
        "mode": "validate",
        "valid": True,
        "computed": False,
        "project_id": project["project_id"],
        "project_seed": project["seed"],
        "project_fingerprint": canonical_fingerprint(project),
        "counts": {
            "equipment": len(project["equipment"]),
            "obstacles": len(project.get("obstacles", [])),
            "steps": len(project["steps"]),
            "cameras": len(project["cameras"]),
            "terrain_cells": (
                (len(project["terrain"]["heights"]) - 1)
                * (len(project["terrain"]["heights"][0]) - 1)
            ),
        },
    }


def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "generate-sample":
        project = generate_project(args.seed)
        revisions = generate_revisions(project)
        revision_sets = generate_revision_sets(project)
        write_json(args.output, project)
        write_json(args.revision_output, revisions)
        revision_files = {}
        for name, payload in revision_sets.items():
            path = Path(args.revision_dir) / f"{name}.json"
            write_json(path, payload)
            revision_files[name] = str(path)
        return {
            "ok": True,
            "mode": "generate-sample",
            "project_file": str(Path(args.output)),
            "revision_file": str(Path(args.revision_output)),
            "revision_files": revision_files,
            "project_id": project["project_id"],
            "seed": project["seed"],
        }

    project = _load_validated(args.project)
    if args.command == "validate":
        return _validate_summary(project)
    if args.command == "frames":
        return {
            "ok": True,
            "schema_version": 1,
            "mode": "frames",
            "project_id": project["project_id"],
            "project_fingerprint": canonical_fingerprint(project),
            "timeline": build_timeline(project),
        }
    if args.command == "visibility":
        output = evaluate_project(project)
        return {
            "ok": True,
            "schema_version": 1,
            "mode": "visibility",
            "project_id": project["project_id"],
            "project_fingerprint": canonical_fingerprint(project),
            "timeline": output["timeline"],
            "visibility": output["visibility"],
            "visibility_causes": output["visibility_causes"],
            "summary": output["summary"],
        }
    if args.command == "evaluate":
        return evaluate_project(project)
    if args.command == "query":
        scene = Scene(project)
        cameras = scene.cameras_from_project(project)
        if args.camera_id not in cameras:
            return {
                "ok": False,
                "mode": "query",
                "errors": [
                    {
                        "code": 1006,
                        "message": "unknown camera_id",
                        "path": "camera_id",
                    }
                ],
            }
        camera = cameras[args.camera_id]
        if args.direction is not None:
            if args.max_distance <= 0:
                return {
                    "ok": False,
                    "mode": "query",
                    "errors": [
                        {
                            "code": 1006,
                            "message": "max-distance must be positive",
                            "path": "max_distance",
                        }
                    ],
                }
            result = scene.query_direction(
                camera, np.asarray(args.direction, dtype=np.float64), args.max_distance
            )
        else:
            target = args.target if args.target is not None else camera.target.tolist()
            result = scene.query_from_camera(camera, target)
        result.update(
            {
                "ok": True,
                "schema_version": 1,
                "mode": "query",
                "project_id": project["project_id"],
                "project_fingerprint": canonical_fingerprint(project),
            }
        )
        return result
    if args.command == "incremental":
        revision = load_json(args.revision)
        base_output = load_json(args.base_result) if args.base_result else None
        return build_incremental(project, revision, base_output)
    if args.command == "verify":
        revision = load_json(args.revision)
        return verify_incremental(project, revision)
    raise ValueError(f"unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        payload = _run(args)
    except Exception as error:
        failure = getattr(error, "to_dict", None)
        if callable(failure):
            payload = failure()
            payload["mode"] = args.command
        else:
            payload = {
                "ok": False,
                "mode": args.command,
                "errors": [
                    {"code": 1099, "message": str(error), "path": "$"}
                ],
            }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload.get("ok", False) else 2


if __name__ == "__main__":
    raise SystemExit(main())
