"""Command-line entry point for the brush-depth kernel.

Examples:
  python -m brushdepth.cli generate --samples-dir samples
  python -m brushdepth.cli run --samples-dir samples --out outputs/run1
  python -m brushdepth.cli snapshot --run-dir outputs/run1 --sample s01_cross_close --hole H02
  python -m brushdepth.cli verify --samples-dir samples --run-dir outputs/run1
  python -m brushdepth.cli all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import (
    EXIT_ACCEPTANCE,
    EXIT_GENERIC,
    EXIT_IO,
    EXIT_OK,
    EXIT_SCHEMA,
    EXIT_SNAPSHOT,
    __version__,
)
from .config import PipelineConfig
from .errors import BrushDepthError, SchemaError, SnapshotError
from .generator import MASTER_SEED, generate_samples
from .pipeline import run_pipeline
from .schema import discover_sample_dirs, load_sample
from .snapshot import load_snapshot_manifest, retrieve_snapshot
from .verify import verify_run


def _print_json(payload: object, stream=sys.stdout) -> None:
    json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=False)
    stream.write("\n")


def _load_config(path: str | None) -> PipelineConfig:
    if not path:
        return PipelineConfig()
    with Path(path).open("r", encoding="utf-8") as handle:
        return PipelineConfig.from_dict(json.load(handle))


def cmd_generate(args: argparse.Namespace) -> int:
    dirs = generate_samples(args.samples_dir, master_seed=args.seed, only=args.only or None)
    print(f"generated {len(dirs)} sample(s) with master seed {args.seed} -> {args.samples_dir}")
    for directory in dirs:
        print(f"  - {directory.name}")
    return EXIT_OK


def _manifest_id(directory: Path) -> str | None:
    try:
        with (directory / "sample.json").open("r", encoding="utf-8") as handle:
            return str(json.load(handle).get("sample_id"))
    except (OSError, json.JSONDecodeError):
        return None


def cmd_validate(args: argparse.Namespace) -> int:
    report: dict[str, object] = {"samples": [], "valid": True}
    sample_dirs = discover_sample_dirs(args.samples_dir)
    if args.sample:
        sample_dirs = [d for d in sample_dirs
                       if d.name == args.sample or _manifest_id(d) == args.sample]
    for directory in sample_dirs:
        try:
            sample = load_sample(directory, validate=True)
        except SchemaError as exc:
            report["valid"] = False
            report["samples"].append(exc.to_dict())
            print(f"ERROR E_SCHEMA sample={exc.sample_id} "
                  f"fields={[i.field for i in exc.issues]}", file=sys.stderr)
            for issue in exc.issues:
                print(f"  - [{issue.field}] {issue.message}", file=sys.stderr)
        else:
            entry = {
                "sample_id": sample.sample_id,
                "directory": str(directory),
                "valid": True,
                "strokes": [s.stroke_id for s in sample.strokes],
                "pairs": [p.pair_id for p in sample.pairs],
                "hole_pixels": int(sample.hole_mask.sum()),
                "size": [sample.height, sample.width],
            }
            report["samples"].append(entry)
            print(f"OK  {sample.sample_id} {sample.height}x{sample.width} "
                  f"strokes={len(sample.strokes)} pairs={len(sample.pairs)} "
                  f"hole_px={int(sample.hole_mask.sum())}")
    if args.json:
        _print_json(report)
    return EXIT_OK if report["valid"] else EXIT_SCHEMA


def cmd_run(args: argparse.Namespace) -> int:
    config = _load_config(args.config)
    sample_ids = args.sample or None
    report = run_pipeline(args.samples_dir, args.out, config, sample_ids=sample_ids)
    print(f"brushdepth {__version__} run complete -> {args.out} "
          f"(config {config.config_hash()})")
    print(f"{'sample':22s} {'holes':>5s} {'bg':>4s} {'in':>4s} "
          f"{'order':>7s} {'rev':>4s} {'refMax':>10s} {'sec':>7s}")
    for summary in report["samples"]:
        print(f"{summary['sample_id']:22s} {summary['holes']:5d} "
              f"{summary['background_holes']:4d} {summary['intra_holes']:4d} "
              f"{summary['judgment_correct']}/{summary['pairs']:<3d} "
              f"{summary['judgment_reversed']:4d} "
              f"{summary['reference_max_abs_diff']:10.2e} "
              f"{summary['timings_seconds']['total_seconds']:7.2f}")
    reversed_total = sum(s["judgment_reversed"] for s in report["samples"])
    if reversed_total:
        print(f"WARNING: {reversed_total} pair(s) judged reversed; see "
              f"{Path(args.out)}/<sample>/overlap_judgments.json evidence.", file=sys.stderr)
    else:
        print("all overlap pairs match human annotations in the main repair path.")
    return EXIT_OK


def cmd_snapshot(args: argparse.Namespace) -> int:
    if args.list:
        manifest = load_snapshot_manifest(args.run_dir)
        keys = [k for k in manifest["snapshots"] if k.startswith(f"{args.sample}/")]
        _print_json({"sample_id": args.sample, "snapshots": keys})
        return EXIT_OK
    if not args.hole:
        raise SystemExit("snapshot requires --hole H01 (or use --list)")
    record = retrieve_snapshot(args.run_dir, args.sample, args.hole)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        print(f"snapshot written to {args.output}")
    else:
        _print_json(record)
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    acceptance = verify_run(
        args.samples_dir, args.run_dir,
        rerun_snapshots=not args.no_rerun_snapshots, verbose=True)
    snap = acceptance["checks"].get("snapshot_determinism", {})
    if snap and not snap.get("passed", True):
        print("ERROR E_SNAP: snapshot re-run content differs from first record:", file=sys.stderr)
        _print_json(snap.get("mismatches", []), sys.stderr)
        return EXIT_SNAPSHOT
    totals = acceptance["checks"]["totals"]
    print("\n==== acceptance summary ====")
    for sample in acceptance["samples"]:
        r = sample["repair_vs_truth"]
        c = sample["hole_classification"]
        o = sample["overlap_order"]
        g = sample["junction_gradient_preservation"]
        ref = sample["reference_cross_check"]["stats"]
        print(f"{sample['sample_id']}: pass={sample['passed']}")
        print(f"  repair max|err| hole={r['max_abs_error_hole_pixels']:.3e} "
              f"all={r['max_abs_error_all_pixels']:.3e} tol={r['depth_tol']}")
        print(f"  holes labels {c['label_correct']}/{c['matched']} "
              f"(owners {c['owner_correct']}/{c['owner_evaluable']}); "
              f"order {o['correct']}/{o['pair_count']} reversed={o['reversed']}")
        print(f"  gradient min retention={g['min_retention']} "
              f"signs={g['all_signs_agree']} above_thr={g['all_above_threshold']}")
        print(f"  reference main-vs-ref max={ref['main_vs_ref_max_abs']:.3e} "
              f"within={ref['within_threshold']}")
    print(f"TOTAL pairs {totals['pairs_correct']}/{totals['pairs']} correct; "
          f"hole labels {totals['holes_label_correct']}/{totals['holes']}; "
          f"snapshot determinism={snap.get('passed', 'skipped')}")
    print(f"acceptance report: {Path(args.run_dir) / 'acceptance.json'}")
    if acceptance["passed"]:
        print("ACCEPTANCE PASSED")
        return EXIT_OK
    print("ACCEPTANCE FAILED", file=sys.stderr)
    return EXIT_ACCEPTANCE


def cmd_all(args: argparse.Namespace) -> int:
    print(f"[1/3] generating fixed-seed samples (seed={args.seed}) ...")
    generate_samples(args.samples_dir, master_seed=args.seed)
    print("[2/3] running repair kernel ...")
    config = _load_config(args.config)
    run_pipeline(args.samples_dir, args.out, config)
    print("[3/3] verifying acceptance + snapshot determinism ...")
    acceptance = verify_run(
        args.samples_dir, args.out,
        rerun_snapshots=not args.no_rerun_snapshots, verbose=True)
    snap = acceptance["checks"].get("snapshot_determinism", {})
    if snap and not snap.get("passed", True):
        print("ERROR E_SNAP: snapshot re-run mismatch", file=sys.stderr)
        return EXIT_SNAPSHOT
    if acceptance["passed"]:
        print("ALL STAGES PASSED")
        return EXIT_OK
    print("PIPELINE COMPLETED WITH ACCEPTANCE FAILURES", file=sys.stderr)
    return EXIT_ACCEPTANCE


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="brushdepth",
        description="Calligraphy stroke depth-field recovery, hole classification, "
                    "anisotropic diffusion repair and overlap-order judgment.")
    parser.add_argument("--version", action="version", version=f"brushdepth {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate fixed-seed glyph samples")
    p_gen.add_argument("--samples-dir", default="samples")
    p_gen.add_argument("--seed", type=int, default=MASTER_SEED)
    p_gen.add_argument("--only", nargs="*", help="optional sample ids to generate")
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate", help="validate a sample directory contract")
    p_val.add_argument("--samples-dir", default="samples")
    p_val.add_argument("--sample", help="single sample id/directory name")
    p_val.add_argument("--json", action="store_true", help="print full JSON report")
    p_val.set_defaults(func=cmd_validate)

    p_run = sub.add_parser("run", help="run the kernel and write all artefacts")
    p_run.add_argument("--samples-dir", default="samples")
    p_run.add_argument("--out", default="outputs/run1")
    p_run.add_argument("--config", help="optional PipelineConfig JSON file")
    p_run.add_argument("--sample", action="append", help="restrict to sample id (repeatable)")
    p_run.set_defaults(func=cmd_run)

    p_snap = sub.add_parser("snapshot", help="retrieve a per-hole snapshot by sample/hole id")
    p_snap.add_argument("--run-dir", default="outputs/run1")
    p_snap.add_argument("--sample", required=True)
    p_snap.add_argument("--hole", required=False, help="hole id such as H02")
    p_snap.add_argument("--list", action="store_true", help="list snapshot keys for sample")
    p_snap.add_argument("--output", help="write JSON to this file instead of stdout")
    p_snap.set_defaults(func=cmd_snapshot)

    p_ver = sub.add_parser("verify", help="check truth/order/reference/snapshot acceptance")
    p_ver.add_argument("--samples-dir", default="samples")
    p_ver.add_argument("--run-dir", default="outputs/run1")
    p_ver.add_argument("--no-rerun-snapshots", action="store_true")
    p_ver.set_defaults(func=cmd_verify)

    p_all = sub.add_parser("all", help="generate + run + verify in one command")
    p_all.add_argument("--samples-dir", default="samples")
    p_all.add_argument("--out", default="outputs/run1")
    p_all.add_argument("--seed", type=int, default=MASTER_SEED)
    p_all.add_argument("--config")
    p_all.add_argument("--no-rerun-snapshots", action="store_true")
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SchemaError as exc:
        print(f"ERROR {exc.code} sample={exc.sample_id} "
              f"fields={[i.field for i in exc.issues]}", file=sys.stderr)
        for issue in exc.issues:
            print(f"  - [{issue.field}] {issue.message}", file=sys.stderr)
        return EXIT_SCHEMA
    except SnapshotError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        _print_json(exc.mismatches, sys.stderr)
        return EXIT_SNAPSHOT
    except FileNotFoundError as exc:
        print(f"ERROR E_IO: {exc}", file=sys.stderr)
        return EXIT_IO
    except KeyError as exc:
        print(f"ERROR E_NOTFOUND: {exc}", file=sys.stderr)
        return EXIT_GENERIC
    except BrushDepthError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    sys.exit(main())
