from __future__ import annotations

import argparse
from pathlib import Path

from .model import MeshParameters
from .pipeline import prepare_sample, run_model
from .selfcheck import run_selfcheck


def _parameters(args) -> MeshParameters:
    return MeshParameters(
        max_chord_error=args.max_chord,
        curvature_density_cap=args.curvature_density_cap,
        min_level=args.min_level,
        max_level=args.max_level,
        contact_gap_threshold=args.contact_gap_threshold,
        contact_cell_size_limit=args.contact_cell_size_limit,
        numeric_noise_tolerance=args.noise_tolerance,
    )


def _add_mesh_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument(
        "--sample",
        type=Path,
        default=None,
        help="generated model JSON; defaults to samples/dental_model_seed_<seed>.json",
    )
    parser.add_argument("--max-chord", type=float, default=0.022)
    parser.add_argument("--curvature-density-cap", type=float, default=64.0)
    parser.add_argument("--min-level", type=int, default=3)
    parser.add_argument("--max-level", type=int, default=6)
    parser.add_argument("--contact-gap-threshold", type=float, default=0.20)
    parser.add_argument("--contact-cell-size-limit", type=float, default=0.24)
    parser.add_argument("--noise-tolerance", type=float, default=0.002)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dental-workbench",
        description="Deterministic B-spline crown remeshing and diagnostics",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="run one deterministic production pass")
    _add_mesh_options(run_parser)
    run_parser.add_argument("--out", type=Path, default=Path("artifacts/run"))

    selfcheck_parser = subparsers.add_parser(
        "selfcheck", help="run validation, determinism and local/full remesh checks"
    )
    _add_mesh_options(selfcheck_parser)
    selfcheck_parser.add_argument("--out", type=Path, default=Path("artifacts/selfcheck"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "selfcheck"
        args.seed = 20261203
        args.sample = None
        args.max_chord = 0.022
        args.curvature_density_cap = 64.0
        args.min_level = 3
        args.max_level = 6
        args.contact_gap_threshold = 0.20
        args.contact_cell_size_limit = 0.24
        args.noise_tolerance = 0.002
        args.out = Path("artifacts/selfcheck")

    parameters = _parameters(args)
    sample = args.sample or Path(f"samples/dental_model_seed_{args.seed}.json")
    if args.command == "run":
        model = prepare_sample(sample, args.seed)
        result = run_model(
            model,
            parameters,
            output_dir=args.out,
            write_outputs=True,
            sample_path=sample,
        )
        print(f"faces={result.summary['face_count']}")
        print(f"max_chord_error={result.summary['max_chord_error']:.6f}")
        print(
            "penetration_regions="
            f"{result.summary['significant_penetration_region_count']}"
        )
        print(f"acceptance_pass={result.acceptance['pass']}")
        print(f"report={result.output_paths['report']}")
        return 0 if result.acceptance["pass"] else 1

    report = run_selfcheck(
        output_dir=args.out,
        sample_path=sample,
        seed=args.seed,
        parameters=parameters,
    )
    print(f"selfcheck_pass={report['pass']}")
    for name, passed in sorted(report["checks"].items()):
        print(f"  {name}: {passed}")
    print(f"report={args.out / 'report.json'}")
    print(f"selfcheck_report={args.out / 'selfcheck_report.json'}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
