"""Command-line entry point for the SmokeEgress kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import EXIT_ACCEPTANCE, EXIT_OK, MASTER_SEED, __version__
from .config import SolveConfig
from .errors import SmokeEgressError
from .generator import generate_scene
from .incremental import run_power_revision_demo, run_smoke_revision_demo
from .pipeline import run_pipeline
from .schema import load_scene, validation_report
from .snapshot import check_snapshot_against_scene, load_snapshot
from .verify import run_acceptance


def _print_json(payload: object, stream=sys.stdout) -> None:
    json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=False)
    stream.write("\n")


def _load_config(path: str | None) -> SolveConfig:
    if not path:
        return SolveConfig()
    with Path(path).open("r", encoding="utf-8") as handle:
        return SolveConfig.from_dict(json.load(handle))


def cmd_generate(args: argparse.Namespace) -> int:
    scene = generate_scene(args.scene_dir, seed=args.seed)
    print(f"generated fixed-seed scene (seed={args.seed}) -> {args.scene_dir}")
    print(f"  patches={len(scene.patches)} lights={len(scene.lights)} "
          f"viewpoints={len(scene.viewpoints)} ref_points={len(scene.reference_points)} "
          f"ff_checks={len(scene.form_factor_checks)}")
    print(f"  smoke_version={scene.versions['smoke_version']}")
    print(f"  light_config_version={scene.versions['light_config_version']}")
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    scene = load_scene(args.scene_dir, validate=True)
    report = validation_report(scene)
    print(f"OK scene={args.scene_dir} seed={scene.seed}")
    print(f"  patches={report['patch_count']} roles={report['role_counts']}")
    print("  area by role: " + ", ".join(
        f"{role}={area:.3f}m2" for role, area in report["area_by_role"].items()))
    for light in report["lights"]:
        print(f"  light {light['light_id']:10s} {light['location_role']:10s} "
              f"power={light['power_lm']:.0f} lm fixture={light['fixture_patch_id']}")
    print(f"  viewpoints={report['viewpoint_count']} "
          f"reference_points={report['reference_point_count']} "
          f"ff_checks={report['form_factor_check_count']}")
    print(f"  smoke beta range [{report['smoke']['beta_min']:.3f}, "
          f"{report['smoke']['beta_max_observed']:.3f}] 1/m "
          f"version={report['versions']['smoke_version']}")
    if args.json:
        _print_json(report)
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    result = run_pipeline(args.scene_dir, args.out, config)
    invis = [s["segment_id"] for s in result.segments if s["status"] == "invisible"]
    print(f"smoke-egress {__version__} run complete -> {args.out}")
    print(f"  patches={len(result.scene.patches)} F analytic "
          f"{result.ff_report['analytic_passed']}/{result.ff_report['analytic_total']} "
          f"rowSumMaxDev={result.ff_report['row_sum']['max_abs_deviation_from_one']:.2e} "
          f"recipRel={result.ff_report['reciprocity']['max_rel_over_significant']:.2e}")
    print(f"  radiosity iterations={result.rad.iterations} "
          f"converged={result.rad.converged} residual={result.rad.final_update_residual:.2e}")
    print(f"  transmittance pair ref maxDiff={result.trans_report_pair['max_abs_quad_vs_exact_ref']:.2e}; "
          f"view ref maxDiff={result.trans_report_view['max_abs_quad_vs_exact_ref']:.2e}")
    print(f"  H0 range [{result.rad.H.min():.3f}, {result.rad.H.max():.3f}] lux; "
          f"H_smoke range [{result.synth['H_smoke'].min():.3f}, "
          f"{result.synth['H_smoke'].max():.3f}] lux")
    print(f"  invisible segments ({len(invis)}): {', '.join(invis) if invis else 'none'}")
    print(f"  report: {Path(args.out) / 'diagnostic_report.md'}")
    print(f"  snapshot: {Path(args.out) / 'snapshot.json'}")
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    acceptance = run_acceptance(args.scene_dir, args.run_dir, config,
                                  run_revisions=not args.no_revisions)
    if acceptance["passed"]:
        print("VERIFY PASSED")
        return EXIT_OK
    print("VERIFY FAILED -> see acceptance.json", file=sys.stderr)
    return EXIT_ACCEPTANCE


def cmd_incremental(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    scene = load_scene(args.scene_dir, validate=True)
    from .pipeline import solve_scene
    base = solve_scene(scene, config)
    if args.revision in ("smoke", "both"):
        demo = run_smoke_revision_demo(base, args.run_dir, config,
                                        exhaust_scale=args.exhaust_scale)
        print(f"smoke revision: passed={demo['passed']} "
              f"patchMaxDiff={demo['metrics']['patch_max_abs_diff']:.2e} "
              f"viewMaxDiff={demo['metrics']['view_max_abs_diff']:.2e} "
              f"affected patches={demo['metrics']['recomputed_patches']}/"
              f"{demo['metrics']['total_patches']}")
    if args.revision in ("power", "both"):
        demo = run_power_revision_demo(base, args.run_dir, config,
                                        light_id=args.light,
                                        new_power_lm=args.new_power)
        print(f"power revision ({args.light} -> {args.new_power} lm): "
              f"passed={demo['passed']} "
              f"patchMaxDiff={demo['metrics']['patch_max_abs_diff']:.2e} "
              f"viewMaxDiff={demo['metrics']['view_max_abs_diff']:.2e}")
    return EXIT_OK


def cmd_snapshot(args: argparse.Namespace) -> int:
    if args.snap_command == "check":
        report = check_snapshot_against_scene(args.snapshot, args.scene_dir)
        print(f"SNAPSHOT FRESH: {args.snapshot}")
        _print_json(report)
        return EXIT_OK
    if args.snap_command == "show":
        snapshot = load_snapshot(args.snapshot)
        _print_json({
            "schema": snapshot.get("schema"),
            "created_at_utc": snapshot.get("created_at_utc"),
            "versions": snapshot.get("versions"),
            "canonical_sha256": snapshot.get("canonical_sha256"),
            "summary": snapshot.get("result_core", {}).get("summary"),
        })
        return EXIT_OK
    raise SystemExit("snapshot requires 'check' or 'show'")


def cmd_all(args: argparse.Namespace) -> int:
    print(f"[1/4] generate (seed={args.seed}) -> {args.scene_dir}")
    generate_scene(args.scene_dir, seed=args.seed)
    print("[2/4] validate ...")
    load_scene(args.scene_dir, validate=True)
    print("  validation OK")
    print(f"[3/4] solve + write artefacts -> {args.out}")
    config = _load_config(args.config)
    result = run_pipeline(args.scene_dir, args.out, config)
    invis = [s["segment_id"] for s in result.segments if s["status"] == "invisible"]
    print(f"  invisible segments: {', '.join(invis) if invis else 'none'}")
    print("[4/4] acceptance + incremental + snapshot checks ...")
    acceptance = run_acceptance(args.scene_dir, args.out, config,
                                 run_revisions=not args.no_revisions)
    if acceptance["passed"]:
        print("ALL STAGES PASSED")
        return EXIT_OK
    print("PIPELINE FINISHED BUT ACCEPTANCE FAILED", file=sys.stderr)
    return EXIT_ACCEPTANCE


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smoke-egress",
        description="含烟尘疏散通道应急照明可达照度评估内核 "
                    "(form factors / radiosity / Beer transmittance / "
                    "visibility / incremental / snapshots).")
    parser.add_argument("--version", action="version",
                        version=f"smoke-egress {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate the fixed-seed scene")
    p_gen.add_argument("--scene-dir", default="scene")
    p_gen.add_argument("--seed", type=int, default=MASTER_SEED)
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate", help="validate scene and list patches/lights")
    p_val.add_argument("--scene-dir", default="scene")
    p_val.add_argument("--json", action="store_true")
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="solve one scene and write all artefacts")
    p_run.add_argument("--scene-dir", default="scene")
    p_run.add_argument("--out", default="outputs/run1")
    p_run.add_argument("--config", help="optional SolveConfig JSON")
    p_run.set_defaults(func=cmd_run)

    p_ver = sub.add_parser("verify", help="run acceptance / revision / snapshot checks")
    p_ver.add_argument("--scene-dir", default="scene")
    p_ver.add_argument("--run-dir", default="outputs/run1")
    p_ver.add_argument("--config")
    p_ver.add_argument("--no-revisions", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_inc = sub.add_parser("incremental", help="revision demo: incremental vs full")
    p_inc.add_argument("--scene-dir", default="scene")
    p_inc.add_argument("--run-dir", default="outputs/run1")
    p_inc.add_argument("--config")
    p_inc.add_argument("--revision", choices=["smoke", "power", "both"], default="both")
    p_inc.add_argument("--exhaust-scale", type=float, default=0.30)
    p_inc.add_argument("--light", default="L_CORNER")
    p_inc.add_argument("--new-power", type=float, default=4200.0)
    p_inc.set_defaults(func=cmd_incremental)

    p_snap = sub.add_parser("snapshot", help="snapshot freshness / inspection")
    snap_sub = p_snap.add_subparsers(dest="snap_command", required=True)
    p_sc = snap_sub.add_parser("check", help="reject stale snapshot versions")
    p_sc.add_argument("--snapshot", default="outputs/run1/snapshot.json")
    p_sc.add_argument("--scene-dir", default="scene")
    p_sc.set_defaults(func=cmd_snapshot)
    p_ss = snap_sub.add_parser("show", help="show snapshot summary")
    p_ss.add_argument("--snapshot", default="outputs/run1/snapshot.json")
    p_ss.set_defaults(func=cmd_snapshot)

    p_all = sub.add_parser("all", help="generate + validate + run + verify")
    p_all.add_argument("--scene-dir", default="scene")
    p_all.add_argument("--out", default="outputs/run1")
    p_all.add_argument("--seed", type=int, default=MASTER_SEED)
    p_all.add_argument("--config")
    p_all.add_argument("--no-revisions", action="store_true")
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SmokeEgressError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        if exc.details:
            print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        return int(exc.exit_code)
    except FileNotFoundError as exc:
        print(f"ERROR E_IO: 文件不存在: {exc}", file=sys.stderr)
        return 3
    except KeyError as exc:
        print(f"ERROR E_SCHEMA: 缺少键/引用: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - top-level CLI guard
        print(f"ERROR E_ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
