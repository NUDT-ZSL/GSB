"""Command line interface for the ropeway orchestration kernel."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Sequence

from . import generator
from .report import verify_outputs
from .sharding import validate_shard_config
from .simulation import run_all
from .util import DEFAULT_SEED, ShardConfigError, load_json

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GEN_DIR = ROOT / "outputs" / "generated"
DEFAULT_OUT_DIR = ROOT / "outputs"


def _print_json(obj: object) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False))


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generator.generate_all(args.gen_dir, seed=args.seed)
    print(f"[generate] seed={args.seed} wrote {len(manifest['files'])} input files "
          f"to {Path(args.gen_dir).resolve()}")
    print(f"[generate] events={manifest['n_events']} fragments={manifest['n_fragments']} "
          f"preemptions={manifest['n_preemptions']} config={manifest['config_id']}")
    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:
    config = load_json(args.config)
    params_doc = load_json(args.params) if args.params else load_json(
        DEFAULT_GEN_DIR / "params.json")
    nodes_doc = load_json(args.nodes) if args.nodes else load_json(
        DEFAULT_GEN_DIR / "nodes.json")
    try:
        offenders = validate_shard_config(config, params_doc, nodes_doc)
    except ShardConfigError as exc:
        _print_json(exc.to_dict())
        print(f"[validate-config] REJECTED: {exc.code}", file=__import__("sys").stderr)
        return 2
    _print_json({"ok": True, "code": "OK", "offender_count": len(offenders)})
    print("[validate-config] configuration accepted")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    manifest = run_all(args.gen_dir, args.out_dir, seed=args.seed)
    report = verify_outputs(args.out_dir, args.gen_dir)
    print("[run] run manifest:", json.dumps({
        "seed": manifest["seed"],
        "selected_tp_size": manifest["selected_tp_size"],
        "shard_count": manifest["shard_count"],
        "reference_check_passed": manifest["reference_check_passed"],
        "cases": manifest["cases"],
    }, ensure_ascii=False, indent=2))
    print(f"[run] verification {'PASS' if report['passed'] else 'FAIL'} "
          f"({report['passed_count']}/{report['check_count']})")
    print(f"[run] report: {Path(args.out_dir) / 'verification_report.md'}")
    return 0 if report["passed"] else 1


def cmd_verify(args: argparse.Namespace) -> int:
    report = verify_outputs(args.out_dir, args.gen_dir)
    for check in report["checks"]:
        print(f"[{'PASS' if check['ok'] else 'FAIL'}] {check['name']} :: {check['detail']}")
    print(f"[verify] {'PASS' if report['passed'] else 'FAIL'} "
          f"({report['passed_count']}/{report['check_count']})")
    return 0 if report["passed"] else 1


def cmd_selftest(args: argparse.Namespace) -> int:
    """Run the full pipeline in a temp dir plus a deterministic rerun diff."""
    import filecmp

    with tempfile.TemporaryDirectory(prefix="ropeway-selftest-") as tmp:
        tmp_path = Path(tmp)
        gen_a = tmp_path / "gen_a"
        gen_b = tmp_path / "gen_b"
        manifest_a = generator.generate_all(gen_a, seed=DEFAULT_SEED)
        generator.generate_all(gen_b, seed=DEFAULT_SEED)
        differing = []
        for filename in manifest_a["files"]:
            if not filecmp.cmp(gen_a / filename, gen_b / filename, shallow=False):
                differing.append(filename)
        if differing:
            print(f"[selftest] FAIL: non-deterministic generation: {differing}")
            return 1

        out_a = tmp_path / "out_a"
        manifest = run_all(gen_a, out_a, seed=DEFAULT_SEED)
        report = verify_outputs(out_a, gen_a)
        if not report["passed"]:
            print("[selftest] FAIL: end-to-end verification did not pass")
            for check in report["checks"]:
                if not check["ok"]:
                    print("  failed:", check["name"], check["detail"])
            return 1
        detector = load_json(out_a / "kernel" / "divergence_detector_selftest.json")
        if not all(item["detected"] for item in detector.values()):
            print("[selftest] FAIL: divergence detector demo missed an injection")
            return 1
    print("[selftest] OK: deterministic generation, full pipeline and all "
          "acceptance checks pass in an isolated directory")
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    gen_dir = Path(args.gen_dir) if args.gen_dir else DEFAULT_GEN_DIR
    out_dir = Path(args.out_dir) if args.out_dir else DEFAULT_OUT_DIR
    generator.generate_all(gen_dir, seed=args.seed)
    print(f"[all] generated inputs in {gen_dir} (seed={args.seed})")
    manifest = run_all(gen_dir, out_dir, seed=args.seed)
    report = verify_outputs(out_dir, gen_dir)
    print(f"[all] selected tp_size={manifest['selected_tp_size']} "
          f"shards={manifest['shard_count']}")
    print(f"[all] reference per-sample check: "
          f"{'PASS' if manifest['reference_check_passed'] else 'FAIL'}")
    for case in manifest["cases"]:
        print(f"[all] case {case['name']}: {json.dumps(case, ensure_ascii=False)}")
    print(f"[all] verification {'PASS' if report['passed'] else 'FAIL'} "
          f"({report['passed_count']}/{report['check_count']})")
    print(f"[all] markdown report: {out_dir / 'verification_report.md'}")
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ropeway_kernel",
        description="Stdlib-only ropeway event-stream sharding/orchestration kernel")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help="fixed RNG seed (default %(default)s)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate fixed-seed inputs")
    p_gen.add_argument("--gen-dir", default=str(DEFAULT_GEN_DIR))
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.set_defaults(func=cmd_generate)

    p_val = sub.add_parser("validate-config", help="validate a shard config")
    p_val.add_argument("--config", required=True)
    p_val.add_argument("--params", default=None)
    p_val.add_argument("--nodes", default=None)
    p_val.set_defaults(func=cmd_validate_config)

    p_run = sub.add_parser("run", help="run planning and all recovery cases")
    p_run.add_argument("--gen-dir", default=str(DEFAULT_GEN_DIR))
    p_run.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run.set_defaults(func=cmd_run)

    p_ver = sub.add_parser("verify", help="reload artifacts and run acceptance checks")
    p_ver.add_argument("--gen-dir", default=str(DEFAULT_GEN_DIR))
    p_ver.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_ver.set_defaults(func=cmd_verify)

    p_selftest = sub.add_parser("selftest", help="isolated end-to-end self test")
    p_selftest.set_defaults(func=cmd_selftest)

    p_all = sub.add_parser("all", help="generate + run + verify (repeatable)")
    p_all.add_argument("--gen-dir", default=str(DEFAULT_GEN_DIR))
    p_all.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_all.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        import sys
        argv = sys.argv[1:]
    if not argv:
        argv = ["all"]
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
