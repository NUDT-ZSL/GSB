from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .generator import DEFAULT_SEED, generate_files
from .pipeline import (
    build_solve_report,
    build_tune_comparison,
    scene_schema_digest,
    scene_summary,
    write_json_report,
)
from .schema import SchemaValidationError, load_scene
from .storage import VersionError, VersionStore


DEFAULT_SCENE = "data/shadow_puppet.json"
DEFAULT_DB = "artifacts/shadow_versions.sqlite"


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _load_or_schema_error(scene_path: str) -> tuple[Any | None, dict[str, Any] | None]:
    try:
        return load_scene(scene_path), None
    except SchemaValidationError as error:
        return None, error.as_dict()
    except (OSError, json.JSONDecodeError) as error:
        return None, {
            "ok": False,
            "code": "E_SCHEMA",
            "message": f"cannot read scene JSON: {error}",
            "errors": [
                {
                    "code": "E_SCHEMA",
                    "bone": None,
                    "field": "$",
                    "message": str(error),
                }
            ],
        }


def command_generate(args: argparse.Namespace) -> int:
    result = generate_files(
        seed=args.seed,
        output=args.out,
        samples_dir=None if args.no_samples else args.samples_dir,
    )
    _print(result)
    return 0


def command_solve(args: argparse.Namespace) -> int:
    if args.generate_if_missing and not Path(args.scene).exists():
        generate_files(output=args.scene, samples_dir="data/samples")
    scene, error = _load_or_schema_error(args.scene)
    if error is not None:
        _print(error)
        return 2
    assert scene is not None
    report = build_solve_report(
        scene,
        shadow_output_dir=args.shadow_dir,
        save_images=not args.no_images,
    )
    production = args.production or scene.production
    versions: list[dict[str, Any]] = []
    if not args.no_db:
        with VersionStore(args.db) as store:
            versions.append(
                store.save(
                    production=production,
                    payload=report,
                    kind=args.kind,
                    scene_seed=scene.seed,
                )
            )
    report = dict(report)
    report["versions"] = versions
    write_json_report(report, args.out)
    _print(
        {
            "ok": report["ok"],
            "code": report["code"],
            "scene": args.scene,
            "report": args.out,
            "versions": versions,
            "failures": report["failures"],
            "targets": [
                {
                    "target_id": target["target_id"],
                    "converged": target["converged"],
                    "position_error": target["position_error"],
                    "out_of_bounds": target["out_of_bounds"],
                }
                for target in report["targets"]
            ],
        }
    )
    return 0 if report["ok"] else 3


def _ensure_baseline(
    scene: Any,
    store: VersionStore,
    production: str,
    args: argparse.Namespace,
) -> int:
    latest = store.latest_version(production)
    if latest is not None:
        return latest
    base_report = build_solve_report(
        scene,
        shadow_output_dir=Path(args.shadow_dir) / "baseline",
        save_images=not args.no_images,
    )
    saved = store.save(
        production=production,
        payload=base_report,
        kind="baseline_full",
        scene_seed=scene.seed,
    )
    return int(saved["version"])


def _version_payload(scene: Any, mode: str, target_result: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": target_result["converged"],
        "code": target_result["failure"]["code"] if target_result["failure"] else None,
        "mode": mode,
        "scene": {
            **scene_summary(scene),
            "schema_digest": scene_schema_digest(scene),
        },
        "targets": [target_result],
        "out_of_bounds": [
            {"target_id": target_result["target_id"], **entry}
            for entry in target_result["out_of_bounds"]
        ],
        "failures": [target_result["failure"]] if target_result["failure"] else [],
    }


def command_tune(args: argparse.Namespace) -> int:
    scene, error = _load_or_schema_error(args.scene)
    if error is not None:
        _print(error)
        return 2
    assert scene is not None
    try:
        target = scene.target(args.target)
    except KeyError:
        _print(
            {
                "ok": False,
                "code": "E_SCHEMA",
                "message": f"target {args.target!r} does not exist",
                "errors": [
                    {
                        "code": "E_SCHEMA",
                        "bone": None,
                        "field": "targets.id",
                        "message": f"unknown target id {args.target!r}",
                    }
                ],
            }
        )
        return 2

    production = args.production or scene.production
    try:
        with VersionStore(args.db) as store:
            baseline_version = _ensure_baseline(scene, store, production, args)
            if args.baseline_version is not None:
                baseline_version = args.baseline_version
            stored = store.load(production, baseline_version)
            baseline_angles = store.target_angles(
                production, baseline_version, args.target
            )
            if args.position is not None:
                new_position = np.asarray(args.position, dtype=float)
            else:
                new_position = target.position + np.asarray(
                    [args.dx, args.dy, 0.0], dtype=float
                )
            comparison = build_tune_comparison(
                scene,
                args.target,
                new_position.tolist(),
                baseline_angles,
                shadow_output_dir=Path(args.shadow_dir) / "tune",
                save_images=not args.no_images,
            )
            local_payload = _version_payload(scene, "local_tune", comparison["local"])
            full_payload = _version_payload(scene, "full_tune", comparison["full"])
            local_saved = store.save(
                production=production,
                payload=local_payload,
                kind="local_tune",
                parent_version=baseline_version,
                scene_seed=scene.seed,
            )
            full_saved = store.save(
                production=production,
                payload=full_payload,
                kind="full_tune",
                parent_version=local_saved["version"],
                scene_seed=scene.seed,
            )
    except VersionError as version_error:
        _print(version_error.as_dict())
        return 4

    comparison["baseline"] = {
        "version": baseline_version,
        "digest": stored.digest,
        "created_at": stored.created_at,
    }
    comparison["versions"] = [local_saved, full_saved]
    comparison["report"] = args.out
    write_json_report(comparison, args.out)
    _print(
        {
            "ok": comparison["ok"],
            "code": comparison["code"],
            "report": args.out,
            "baseline_version": baseline_version,
            "local_version": local_saved["version"],
            "full_version": full_saved["version"],
            "all_angles_equal": comparison["comparison"]["all_angles_equal"],
            "first_mismatch": comparison["comparison"]["first_mismatch"],
        }
    )
    return 0 if comparison["ok"] else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shadow-puppet",
        description="Planar shadow-puppet arm IK, lamp-screen contour and version store.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="write fixed-seed scenes")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default=DEFAULT_SCENE)
    generate.add_argument("--samples-dir", default="data/samples")
    generate.add_argument("--no-samples", action="store_true")
    generate.set_defaults(func=command_generate)

    solve = subparsers.add_parser("solve", help="solve all targets and inspect shadows")
    solve.add_argument("--scene", default=DEFAULT_SCENE)
    solve.add_argument("--out", default="artifacts/solve_report.json")
    solve.add_argument("--shadow-dir", default="artifacts/shadows")
    solve.add_argument("--db", default=DEFAULT_DB)
    solve.add_argument("--production", default=None)
    solve.add_argument("--kind", default="full_solve")
    solve.add_argument("--no-images", action="store_true")
    solve.add_argument("--no-db", action="store_true")
    solve.add_argument("--generate-if-missing", action="store_true")
    solve.set_defaults(func=command_solve)

    tune = subparsers.add_parser("tune", help="micro-adjust one target and compare local/full solves")
    tune.add_argument("--scene", default=DEFAULT_SCENE)
    tune.add_argument("--target", required=True)
    tune.add_argument("--position", nargs=2, type=float, default=None)
    tune.add_argument("--dx", type=float, default=0.0)
    tune.add_argument("--dy", type=float, default=0.0)
    tune.add_argument("--baseline-version", type=int, default=None)
    tune.add_argument("--out", default="artifacts/tune_report.json")
    tune.add_argument("--shadow-dir", default="artifacts/shadows")
    tune.add_argument("--db", default=DEFAULT_DB)
    tune.add_argument("--production", default=None)
    tune.add_argument("--no-images", action="store_true")
    tune.set_defaults(func=command_tune)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
