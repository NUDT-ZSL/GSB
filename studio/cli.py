"""Command line entry point for the local transparent-product studio.

Sub-commands::

    generate   --samples DIR [--bit-depth 8|16]
    process    --sample DIR --store DIR
    process-all --samples DIR --store DIR
    verify     --store DIR --sample-id ID --version VER
    compare    --store DIR --sample-id ID --old v1 --new v2
    validate   --sample DIR --store DIR
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .errors import StudioError
from .generator import generate_all
from .pipeline import run_sample
from .storage import compare_versions, verify_version
from .validation import score


def _print(payload: dict) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))


def _cmd_generate(args: argparse.Namespace) -> None:
    ids = generate_all(args.samples, bit_depth=args.bit_depth)
    _print({"generated": ids, "count": len(ids), "bit_depth": args.bit_depth})


def _cmd_process(args: argparse.Namespace) -> None:
    out = run_sample(args.sample, args.store)
    _print({"sample_id": out.model.label.sample_id,
            "version": out.model.label.version,
            "files": len(out.manifest["files"]),
            "band_counts": out.result.band_counts,
            "residual_blocks": len(out.edge.blocks)})


def _cmd_process_all(args: argparse.Namespace) -> None:
    samples_root = Path(args.samples)
    summaries = []
    for sample_dir in sorted(p for p in samples_root.iterdir() if p.is_dir()):
        out = run_sample(sample_dir, args.store)
        summaries.append({
            "sample_id": out.model.label.sample_id,
            "residual_pixels": int(out.edge.residual_mask.sum()),
            "monotonic_violations": out.edge.monotonic_violations,
            "composites_consistent": all(c.stats["consistent"] for c in out.composites),
        })
    _print({"processed": summaries})


def _cmd_verify(args: argparse.Namespace) -> None:
    result = verify_version(args.store, args.sample_id, args.version)
    _print({"verified": result["verified"], "file_count": len(result["manifest"]["files"])})


def _cmd_compare(args: argparse.Namespace) -> None:
    _print(compare_versions(args.store, args.product, args.old, args.new))


def _cmd_validate(args: argparse.Namespace) -> None:
    out = run_sample(args.sample, args.store)
    _print(asdict(score(out)))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="studio", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate")
    gen.add_argument("--samples", required=True)
    gen.add_argument("--bit-depth", type=int, default=8, choices=(8, 16))
    gen.set_defaults(func=_cmd_generate)

    proc = sub.add_parser("process")
    proc.add_argument("--sample", required=True)
    proc.add_argument("--store", required=True)
    proc.set_defaults(func=_cmd_process)

    allp = sub.add_parser("process-all")
    allp.add_argument("--samples", required=True)
    allp.add_argument("--store", required=True)
    allp.set_defaults(func=_cmd_process_all)

    ver = sub.add_parser("verify")
    ver.add_argument("--store", required=True)
    ver.add_argument("--sample-id", required=True)
    ver.add_argument("--version", required=True)
    ver.set_defaults(func=_cmd_verify)

    cmp_p = sub.add_parser("compare")
    cmp_p.add_argument("--store", required=True)
    cmp_p.add_argument("--product", required=True, help="product name, e.g. glass_cup")
    cmp_p.add_argument("--old-version", dest="old", required=True)
    cmp_p.add_argument("--new-version", dest="new", required=True)
    cmp_p.set_defaults(func=_cmd_compare)

    val = sub.add_parser("validate")
    val.add_argument("--sample", required=True)
    val.add_argument("--store", required=True)
    val.set_defaults(func=_cmd_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except StudioError as exc:
        _print({"error": exc.code, "message": exc.message, "locations": exc.locations})
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
