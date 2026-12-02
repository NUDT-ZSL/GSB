"""Command-line entry point: python -m cascade_shadow_demo ..."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import apply_overrides, load_config
from .cache import CascadeCache
from .io_utils import write_json
from .pipeline import run_pipeline
from .scene import build_scene, write_scene_summary
from .snapshot import SnapshotStore
from .verification import verify_incremental, verify_snapshot_roundtrip


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", required=True, help="Path to a cascade configuration JSON file")
    parser.add_argument("--seed", type=int, default=None, help="Override the deterministic seed")
    parser.add_argument("--frame-index", default=None, help="Frame index or 'key'")
    parser.add_argument("--output", default=None, help="Override output directory")
    parser.add_argument("--set", action="append", default=[], dest="overrides", help="Dotted config override")
    parser.add_argument("--scene-input", default=None, help="Directory produced by the generate-scene command")
    parser.add_argument(
        "--reuse-cache-from",
        default=None,
        help="Previous run or snapshot directory containing cache_manifest.json and shadow maps",
    )


def _load_run_config(args: argparse.Namespace):
    config = load_config(args.config)
    if args.seed is not None:
        config.seed = args.seed
    if args.overrides:
        config = apply_overrides(config, args.overrides)
    if args.output is not None:
        config.output_dir = args.output
    if args.frame_index is not None:
        if args.frame_index == "key":
            config.frame_index = "key"
        else:
            config.frame_index = int(args.frame_index)
    return config


def command_generate(args: argparse.Namespace) -> int:
    scene = build_scene(args.seed)
    target = Path(args.out)
    scene.save(target)
    write_scene_summary(scene, target)
    print(f"Generated deterministic scene seed={scene.seed} -> {target}")
    print(f"Key frame: {scene.key_frame_index} ({scene.depth_samples['key_frame_phase']})")
    print(f"Meshes: {len(scene.meshes)}; tea records: {len(scene.tea_distribution)}")
    print(f"Frames: {len(scene.track.frames)}")
    return 0


def command_run(args: argparse.Namespace) -> int:
    config = _load_run_config(args)
    scene = None
    if args.scene_input:
        from .scene import Scene

        scene = Scene.load(args.scene_input)
        if args.seed is not None:
            scene.seed = args.seed
    store = SnapshotStore(config.snapshot_store) if config.save_snapshot else None
    cache = CascadeCache.from_output_dir(args.reuse_cache_from) if args.reuse_cache_from else CascadeCache()
    output = run_pipeline(
        config,
        scene=scene,
        output_dir=config.output_dir,
        cache=cache,
        snapshot_store=store,
        save_snapshot=bool(config.save_snapshot),
        write_scene_input=(scene is None),
    )
    report = output.report
    print(f"Pipeline complete: {output.output_dir}")
    print(f"Split cascades: {report['split']['active_count']}/{report['split']['requested_count']} active")
    print("Resolutions: " + ", ".join(
        f"C{item['cascade_id']}={item['resolution']}x{item['resolution']}" for item in report["allocation"]["items"]
    ))
    seam = report["seam_summary"]
    print(f"Seam violations: {seam['violation_count']} (all_pass={seam['all_pass']})")
    for metric in seam["metrics"]:
        print(
            f"  {metric['pair_id']}: step={metric['luminance_step']:.6f} "
            f"stripe={metric['stripe_strength_rms']:.6f} status={metric['exceeds_tolerance']}"
        )
    if output.snapshot_version:
        print(f"Snapshot version: {output.snapshot_version} ({report.get('snapshot_reused')})")
    print(f"Cache events: rerasterized={output.run_cache_stats['rerasterized_cascades']} reused={output.run_cache_stats['reused_cascades']}")
    print(f"Diagnostic: {output.output_dir / 'diagnostic.txt'}")
    return 0 if seam["all_pass"] else 2


def command_update(args: argparse.Namespace) -> int:
    if not args.output:
        raise SystemExit("update requires --output for the new parameter-round directory")
    config = _load_run_config(args)
    base = Path(args.base)
    if not base.exists():
        raise SystemExit(f"Base run directory does not exist: {base}")

    scene = None
    if args.scene_input:
        from .scene import Scene

        scene = Scene.load(args.scene_input)
    elif (base / "scene_input" / "scene_manifest.json").exists():
        from .scene import Scene

        scene = Scene.load(base / "scene_input")

    cache = CascadeCache.from_output_dir(base)
    store = SnapshotStore(config.snapshot_store) if config.save_snapshot else None
    output = run_pipeline(
        config,
        scene=scene,
        output_dir=config.output_dir,
        cache=cache,
        snapshot_store=store,
        save_snapshot=bool(config.save_snapshot),
        write_scene_input=(scene is None),
    )
    print(f"Incremental update complete: {output.output_dir}")
    print(
        "Cache events: "
        f"rerasterized={output.run_cache_stats['rerasterized_cascades']} "
        f"reused={output.run_cache_stats['reused_cascades']}"
    )
    seam = output.report["seam_summary"]
    print(f"Seam violations: {seam['violation_count']} (all_pass={seam['all_pass']})")
    if output.snapshot_version:
        print(f"Snapshot version: {output.snapshot_version} ({output.report.get('snapshot_reused')})")
    return 0 if seam["all_pass"] else 2


def command_verify_incremental(args: argparse.Namespace) -> int:
    report = verify_incremental(args.seed, args.workdir)
    print(json.dumps(report["comparison"], ensure_ascii=False, indent=2))
    print("Transition comparison:", report["transition_width_comparison"])
    if not report["comparison"]["passes_within_tolerance"]:
        return 3
    return 0


def command_verify_snapshots(args: argparse.Namespace) -> int:
    report = verify_snapshot_roundtrip(args.seed, args.workdir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passes"] else 4


def command_snapshot_list(args: argparse.Namespace) -> int:
    store = SnapshotStore(args.store)
    versions = store.list_versions()
    if not versions:
        print("No snapshots found.")
        return 0
    for version in versions:
        print(
            f"{version['version_id']}  {version['config_hash'][:12]}  "
            f"{version['created_at']}  seed={version.get('seed')} frame={version.get('frame_index')}  "
            f"transition={version.get('transition_width')}  {version['path']}"
        )
    return 0


def command_snapshot_rollback(args: argparse.Namespace) -> int:
    store = SnapshotStore(args.store)
    target = store.rollback(args.version, args.out)
    print(f"Rolled back {args.version} -> {target}")
    print(f"Split table: {target / 'split_table.csv'}")
    print(f"Seam metrics: {target / 'seam_metrics.json'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cascade_shadow_demo",
        description="Deterministic tea-processing CSM shadow design and diagnostics toolkit.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate-scene", help="Generate deterministic scene and camera track")
    generate.add_argument("--seed", type=int, default=20261203)
    generate.add_argument("--out", default="outputs/scene_input")
    generate.set_defaults(func=command_generate)

    run = subparsers.add_parser("run", help="Run split, allocation, shadow maps, seams and diagnostics")
    _add_config_argument(run)
    run.set_defaults(func=command_run)

    update = subparsers.add_parser(
        "update",
        help="Apply a modified config and reuse unchanged cascade shadow maps from a base run",
    )
    _add_config_argument(update)
    update.add_argument("--base", required=True, help="Previous run/snapshot directory with cache_manifest.json")
    update.set_defaults(func=command_update)

    verify_inc = subparsers.add_parser("verify-incremental", help="Compare incremental and full recomputation")
    verify_inc.add_argument("--seed", type=int, default=20261203)
    verify_inc.add_argument("--workdir", default="outputs/verification")
    verify_inc.set_defaults(func=command_verify_incremental)

    verify_snap = subparsers.add_parser("verify-snapshots", help="Check version dedupe and rollback")
    verify_snap.add_argument("--seed", type=int, default=20261203)
    verify_snap.add_argument("--workdir", default="outputs/snapshot_check")
    verify_snap.set_defaults(func=command_verify_snapshots)

    snapshot = subparsers.add_parser("snapshot", help="List or rollback snapshot versions")
    snapshot_sub = snapshot.add_subparsers(dest="snapshot_command", required=True)
    list_parser = snapshot_sub.add_parser("list")
    list_parser.add_argument("--store", default="snapshots")
    list_parser.set_defaults(func=command_snapshot_list)
    rollback_parser = snapshot_sub.add_parser("rollback")
    rollback_parser.add_argument("--store", default="snapshots")
    rollback_parser.add_argument("--version", required=True)
    rollback_parser.add_argument("--out", required=True)
    rollback_parser.set_defaults(func=command_snapshot_rollback)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    known_commands = {"generate-scene", "run", "update", "verify-incremental", "verify-snapshots", "snapshot"}
    has_config = any(item == "--config" or item.startswith("--config=") for item in raw_argv)
    if raw_argv and raw_argv[0] not in known_commands and has_config:
        raw_argv = ["run", *raw_argv]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
