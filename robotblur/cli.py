"""Command-line interface for the robot motion-blur kernel.

Examples:
  python -m robotblur.cli generate --samples-dir samples --seed 20261203
  python -m robotblur.cli validate --samples-dir samples
  python -m robotblur.cli run --samples-dir samples --out outputs/run1
  python -m robotblur.cli verify --samples-dir samples --run-dir outputs/run1
  python -m robotblur.cli incremental --samples-dir samples --work-dir outputs/incr
  python -m robotblur.cli inject --case all
  ./run.sh all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import (
    DEFAULT_ANGULAR_SPEED,
    DEFAULT_EXPOSURE,
    DEFAULT_MAX_SAMPLES,
    DEFAULT_STEP_PX,
    EXIT_ACCEPTANCE,
    EXIT_OK,
    MASTER_SEED,
    TOOL,
    VERSION,
)
from .config import RunConfig
from .errors import RobotBlurError, emit_error
from .generator import generate_bundle
from .inject import CASES, run_case, run_suite
from .pipeline import run_incremental_demo, run_pipeline
from .schema import load_bundle
from .verify import format_acceptance_summary, verify_run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="robotblur",
        description="Deterministic robot joint motion-blur teaching kernel "
                    "(reprojection MV, adaptive cone-weighted accumulation, "
                    "incremental recompute, acceptance verification).")
    parser.add_argument("--version", action="version",
                        version=f"{TOOL} {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="Generate the fixed-seed sample bundle.")
    p_gen.add_argument("--samples-dir", default="samples")
    p_gen.add_argument("--seed", type=int, default=MASTER_SEED)
    p_gen.add_argument("--view", default="front", choices=["front", "side", "high"])
    p_gen.add_argument("--angular-speed", type=float, default=DEFAULT_ANGULAR_SPEED)
    p_gen.add_argument("--exposure", type=float, default=DEFAULT_EXPOSURE)
    p_gen.add_argument("--truth-subsamples", type=int, default=48)
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate", help="Validate a sample bundle contract.")
    p_val.add_argument("--samples-dir", default="samples")
    p_val.add_argument("--json", action="store_true")
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="Run the blur pipeline into an output store.")
    p_run.add_argument("--samples-dir", default="samples")
    p_run.add_argument("--out", default="outputs/run1")
    p_run.add_argument("--exposure", type=float, default=None,
                       help="Override effective exposure seconds (default: bundle).")
    p_run.add_argument("--max-samples", type=int, default=DEFAULT_MAX_SAMPLES)
    p_run.add_argument("--step-px", type=float, default=DEFAULT_STEP_PX)
    p_run.add_argument("--mode", choices=["auto", "full", "incremental"], default="auto")
    p_run.add_argument("--no-diagnostics", action="store_true")
    p_run.set_defaults(func=cmd_run)

    p_ver = sub.add_parser("verify", help="Run all acceptance checks.")
    p_ver.add_argument("--samples-dir", default="samples")
    p_ver.add_argument("--run-dir", default="outputs/run1")
    p_ver.add_argument("--skip-incremental", action="store_true")
    p_ver.add_argument("--skip-injections", action="store_true")
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_inc = sub.add_parser("incremental",
                           help="A/B incremental vs full consistency demo.")
    p_inc.add_argument("--samples-dir", default="samples")
    p_inc.add_argument("--work-dir", default="outputs/verify_incremental")
    p_inc.set_defaults(func=cmd_incremental)

    p_inj = sub.add_parser("inject", help="Trigger and verify error injections.")
    p_inj.add_argument("--case", choices=list(CASES) + ["all"], default="all")
    p_inj.add_argument("--samples-dir", default="samples")
    p_inj.add_argument("--work-dir", default="outputs/injection")
    p_inj.set_defaults(func=cmd_inject)

    p_all = sub.add_parser("all", help="generate + run + verify.")
    p_all.add_argument("--samples-dir", default="samples")
    p_all.add_argument("--out", default="outputs/run1")
    p_all.add_argument("--seed", type=int, default=MASTER_SEED)
    p_all.add_argument("--view", default="front", choices=["front", "side", "high"])
    p_all.add_argument("--angular-speed", type=float, default=DEFAULT_ANGULAR_SPEED)
    p_all.add_argument("--exposure", type=float, default=DEFAULT_EXPOSURE)
    p_all.add_argument("--max-samples", type=int, default=DEFAULT_MAX_SAMPLES)
    p_all.add_argument("--step-px", type=float, default=DEFAULT_STEP_PX)
    p_all.add_argument("--skip-injections", action="store_true")
    p_all.set_defaults(func=cmd_all)
    return parser


def _config_from_args(args: argparse.Namespace) -> RunConfig:
    exposure = getattr(args, "exposure", None)
    if exposure is None:
        exposure = DEFAULT_EXPOSURE
    return RunConfig(exposure=float(exposure),
                     max_samples=int(getattr(args, "max_samples", DEFAULT_MAX_SAMPLES)),
                     step_px=float(getattr(args, "step_px", DEFAULT_STEP_PX)))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_bundle(
        args.samples_dir, seed=args.seed, view=args.view,
        angular_speed=args.angular_speed, exposure=args.exposure,
        truth_subsamples=args.truth_subsamples)
    print(f"[{TOOL}] generated {manifest['n_frames']} frames "
          f"seed={args.seed} view={args.view} "
          f"speed={manifest['angular_speed_rad_s']} "
          f"exposure={args.exposure}s -> {args.samples_dir}")
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    bundle = load_bundle(args.samples_dir)
    summary = {
        "schema": bundle.manifest.get("schema"),
        "samples_dir": str(Path(args.samples_dir).resolve()),
        "seed": bundle.manifest.get("seed"),
        "view": bundle.manifest.get("camera_view"),
        "n_frames": bundle.n_frames,
        "size": [bundle.height, bundle.width],
        "exposure_s": bundle.exposure,
        "omega_min": float(bundle.omega.min()),
        "omega_max": float(bundle.omega.max()),
        "dynamic_pixels_per_frame": [int(m.sum()) for m in bundle.dynamic],
        "baseline_order": bundle.baseline.get("frame_order"),
        "valid": True,
    }
    if args.json:
        json.dump(summary, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print(f"[{TOOL}] bundle valid: {bundle.n_frames} frames "
              f"{bundle.width}x{bundle.height} view={summary['view']} "
              f"omega=[{summary['omega_min']:.3f},"
              f"{summary['omega_max']:.3f}] exposure={bundle.exposure}s")
    return EXIT_OK


def cmd_run(args: argparse.Namespace) -> int:
    config = _config_from_args(args)
    report = run_pipeline(args.samples_dir, args.out, config, mode=args.mode,
                          build_diagnostics_views=not args.no_diagnostics)
    dist = report["sampling_distribution"]
    print(f"[{TOOL}] run complete -> {args.out} "
          f"(hash {report['config_hash']}, {report['elapsed_seconds']}s)")
    print(f"  counts: min={dist['counts_min']} max={dist['counts_max']} "
          f"mean={dist['counts_mean']} single={dist['single_sample_pixels']} "
          f"at_cap={dist['at_cap_pixels']}")
    motion = report["motion"]
    print(f"  motion MV max len diff={motion['length_max_abs_diff_px']}px "
          f"conf={motion['confidence_mean_dynamic']} passed={motion['passed']}")
    diag = report.get("diagnostics") or {}
    totals = diag.get("totals") or {}
    if totals:
        print(f"  diagnostics: fast={totals.get('fast_pixels')} "
              f"under={totals.get('under_sampled_pixels')} "
              f"drift/err={totals.get('drift_or_error_pixels')} "
              f"views in {Path(args.out) / 'diagnostics'}")
    if report.get("incremental"):
        inc = report["incremental"]
        print(f"  incremental recompute: {inc['recomputed_pixels']} pixels "
              f"({inc['recomputed_fraction'] * 100:.2f}%) "
              f"frames={inc['affected_frames']}")
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    doc = verify_run(
        args.samples_dir, args.run_dir,
        run_incremental_check=not args.skip_incremental,
        run_injection_check=not args.skip_injections)
    if args.json:
        json.dump(doc, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        print(format_acceptance_summary(doc))
    return EXIT_OK if doc["passed"] else EXIT_ACCEPTANCE


def cmd_incremental(args: argparse.Namespace) -> int:
    doc = run_incremental_demo(args.samples_dir, args.work_dir)
    for scenario in doc["scenarios"]:
        identical = scenario["comparison"]["pixel_identical"]
        print(f"[{scenario['scenario']}] identical={identical} "
              f"recomputed={scenario['recomputed_pixels']} "
              f"reused={scenario['reused_pixels']} "
              f"changed={scenario['changed_config_fields']}")
    print(f"incremental consistency: {'PASS' if doc['passed'] else 'FAIL'} "
          f"-> {Path(args.work_dir) / 'incremental_consistency.json'}")
    return EXIT_OK if doc["passed"] else EXIT_ACCEPTANCE


def cmd_inject(args: argparse.Namespace) -> int:
    if args.case == "all":
        doc = run_suite(args.work_dir, samples_dir=args.samples_dir)
        json.dump(doc, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return EXIT_OK if doc["passed"] else 17
    result = run_case(args.case, samples_dir=args.samples_dir,
                      work_root=Path(args.work_dir) / "cases")
    emit_error(result["record"], sys.stdout)
    return int(result["exit_code"]) if result["matched"] else 17


def cmd_all(args: argparse.Namespace) -> int:
    generate_bundle(args.samples_dir, seed=args.seed, view=args.view,
                    angular_speed=args.angular_speed, exposure=args.exposure)
    config = RunConfig(exposure=float(args.exposure),
                       max_samples=int(args.max_samples),
                       step_px=float(args.step_px))
    run_pipeline(args.samples_dir, args.out, config, mode="full")
    doc = verify_run(args.samples_dir, args.out,
                     run_injection_check=not args.skip_injections)
    print(format_acceptance_summary(doc))
    return EXIT_OK if doc["passed"] else EXIT_ACCEPTANCE


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except RobotBlurError as exc:
        emit_error(exc.to_dict(), sys.stdout)
        return int(exc.exit_code)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
