"""Command line entry point: ``python -m gemtrace.cli <command>``."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .generate import SEED, generate_all
from .geom import GeomError, load_mesh, validate_mesh
from .incremental import run_local_update
from .pipeline import run_replay
from .reports import dump_json
from .trace import run_evaluation
from .verify import run_verify


def _add_io(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data", default="data", help="sample data directory")
    p.add_argument("--out", default="out", help="output root directory")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gemtrace",
                                     description="Deterministic multi-facet gemstone path-tracing kernel")
    parser.add_argument("--version", action="version", version=f"gemtrace {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="generate fixed-seed sample + analytical truth")
    p_gen.add_argument("--data", default="data")
    p_gen.add_argument("--seed", type=int, default=SEED)

    p_run = sub.add_parser("run", help="run one full trace + gap + views evaluation")
    _add_io(p_run)
    p_run.add_argument("--no-views", action="store_true")

    p_local = sub.add_parser("local", help="single-facet local vs full recompute")
    _add_io(p_local)

    p_rep = sub.add_parser("replay", help="replay the whole flow twice and compare bytes")
    _add_io(p_rep)

    p_ver = sub.add_parser("verify", help="run all acceptance checks")
    _add_io(p_ver)

    p_val = sub.add_parser("validate", help="validate a mesh file; exit 4 with E_GEOM on bad faces")
    p_val.add_argument("--mesh", required=True)

    p_all = sub.add_parser("all", help="generate -> run -> local -> replay -> verify")
    _add_io(p_all)

    args = parser.parse_args(argv)

    if args.command == "generate":
        info = generate_all(args.data, seed=args.seed)
        print(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if args.command == "validate":
        mesh = load_mesh(args.mesh)
        issues = validate_mesh(mesh)
        if issues:
            payload = {"code": "E_GEOM", "mesh": mesh.name, "n_issues": len(issues), "issues": issues}
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            return 4
        print(json.dumps({"code": "OK", "mesh": mesh.name, "n_faces": mesh.n_faces},
                         ensure_ascii=False))
        return 0

    if args.command == "run":
        bundle = run_evaluation(args.data, Path(args.out) / "run", with_views=not args.no_views)
        print(f"run complete: {len(bundle.irradiance['facets'])} facets, "
              f"{len(bundle.hotspots)} hotspots, escape={bundle.escape_faces}")
        return 0

    if args.command == "local":
        rep = run_local_update(args.data, Path(args.out) / "run", Path(args.out) / "local")
        print(rep["conclusion"])
        return 0 if rep["consistent"] else 1

    if args.command == "replay":
        rep = run_replay(args.data, Path(args.out))
        print(f"replay byte_identical={rep['byte_identical']} files={rep['compared_report_files']} "
              f"mismatches={rep['mismatches']}")
        return 0 if rep["byte_identical"] else 1

    if args.command == "verify":
        rep = run_verify(args.data, Path(args.out))
        return 0 if rep["all_passed"] else 1

    if args.command == "all":
        generate_all(args.data)
        print("[all] sample generated")
        run_evaluation(args.data, Path(args.out) / "run")
        print("[all] primary run complete")
        run_local_update(args.data, Path(args.out) / "run", Path(args.out) / "local")
        print("[all] local update complete")
        run_replay(args.data, Path(args.out))
        print("[all] replay complete")
        rep = run_verify(args.data, Path(args.out))
        return 0 if rep["all_passed"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
