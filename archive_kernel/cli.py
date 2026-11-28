from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .errors import KernelError
from .generator import DEFAULT_NODES, DEFAULT_SEED, generate_dataset
from .model import load_catalog
from .workflows import run_demo, run_full_analysis, run_incremental_analysis


def _json_print(value: Any, *, stream: Any = sys.stdout) -> None:
    json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
    stream.write("\n")


def _version_value(value: str) -> int | None:
    if value.lower() in ("latest", "all"):
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("version must be an integer or 'latest'") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("version must be non-negative")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive-kernel",
        description=(
            "Deterministic distributed archive-catalog analytics kernel with "
            "partitioning, exchange accounting, and incremental recomputation."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser(
        "demo",
        help="generate samples and run full, incremental, and final verification",
    )
    demo.add_argument("--out", default="out/demo", help="demo output directory")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--nodes", type=int, default=DEFAULT_NODES)

    generate = subparsers.add_parser(
        "generate",
        help="generate deterministic base tables, append batches, and a query spec",
    )
    generate.add_argument("--out", default="out/catalog", help="catalog output directory")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--nodes", type=int, default=DEFAULT_NODES)
    generate.add_argument("--spec", default=None, help="query spec output path")

    analyze = subparsers.add_parser(
        "analyze",
        help="run a full distributed analysis and compare with the single-process oracle",
    )
    analyze.add_argument("--data", required=True, help="generated catalog directory")
    analyze.add_argument("--spec", required=True, help="query specification JSON")
    analyze.add_argument("--out", required=True, help="analysis output directory")
    analyze.add_argument(
        "--version",
        type=_version_value,
        default=None,
        help="apply the first N append batches, or 'latest' (default)",
    )
    analyze.add_argument("--nodes", type=int, default=None, help="override spec node count")

    incremental = subparsers.add_parser(
        "incremental",
        help="materialize a baseline, apply append batches, and verify every version",
    )
    incremental.add_argument("--data", required=True, help="generated catalog directory")
    incremental.add_argument("--spec", required=True, help="query specification JSON")
    incremental.add_argument("--out", required=True, help="incremental output directory")
    incremental.add_argument(
        "--baseline-version",
        type=int,
        default=0,
        help="number of manifest batches already included in the baseline",
    )
    incremental.add_argument(
        "--batch-file",
        action="append",
        default=None,
        help="explicit batch JSON; may be repeated; defaults to manifest batches",
    )
    incremental.add_argument("--nodes", type=int, default=None, help="override spec node count")

    validate_batch = subparsers.add_parser(
        "validate-batch",
        help="validate a batch against the base catalog without writing results",
    )
    validate_batch.add_argument("--data", required=True, help="generated catalog directory")
    validate_batch.add_argument("--batch", required=True, help="batch JSON to validate")
    validate_batch.add_argument(
        "--baseline-version",
        type=int,
        default=0,
        help="number of manifest batches to apply before validation",
    )

    return parser


def _success_payload(command: str, report: dict[str, Any], output: str) -> dict[str, Any]:
    return {
        "status": "ok",
        "command": command,
        "output": output,
        "verified": report.get("verified"),
        "mode": report.get("mode"),
    }


def _run(args: argparse.Namespace) -> int:
    if args.command in (None, "demo"):
        output = getattr(args, "out", "out/demo")
        report = run_demo(
            output,
            seed=getattr(args, "seed", DEFAULT_SEED),
            nodes=getattr(args, "nodes", DEFAULT_NODES),
        )
        _json_print(_success_payload("demo", report, output))
        return 0

    if args.command == "generate":
        manifest = generate_dataset(
            args.out,
            seed=args.seed,
            nodes=args.nodes,
            spec_path=args.spec,
        )
        _json_print(
            {
                "status": "ok",
                "command": "generate",
                "output": args.out,
                "dataset_sha256": manifest["dataset_sha256"],
                "row_counts": {
                    table: entry["rows"]
                    for table, entry in manifest["tables"].items()
                },
                "batches": manifest["batch_order"],
            }
        )
        return 0

    if args.command == "analyze":
        report = run_full_analysis(
            args.data,
            args.spec,
            args.out,
            version=args.version,
            nodes_override=args.nodes,
        )
        _json_print(_success_payload("analyze", report, args.out))
        return 0

    if args.command == "incremental":
        report = run_incremental_analysis(
            args.data,
            args.spec,
            args.out,
            baseline_version=args.baseline_version,
            batch_files=args.batch_file,
            nodes_override=args.nodes,
        )
        _json_print(_success_payload("incremental", report, args.out))
        return 0

    if args.command == "validate-batch":
        catalog, _selected, _manifest = load_catalog(
            args.data,
            version=args.baseline_version,
        )
        batch_path = Path(args.batch)
        try:
            with open(batch_path, "r", encoding="utf-8") as handle:
                batch = json.load(handle)
        except (OSError, ValueError) as exc:
            raise KernelError(
                "E_BATCH_JSON",
                f"cannot read batch JSON: {exc}",
                query=f"batch:{batch_path.name}",
                field="batch",
            ) from exc
        catalog.append_batch(batch, source=str(batch_path))
        _json_print(
            {
                "status": "ok",
                "command": "validate-batch",
                "batch": str(batch_path),
                "valid": True,
                "catalog": catalog.manifest(),
            }
        )
        return 0

    raise KernelError(
        "E_CLI",
        f"unknown command '{args.command}'",
        field="command",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except KernelError as error:
        _json_print(
            {
                "status": "error",
                "command": getattr(args, "command", None) or "demo",
                "error": error.to_dict(),
            },
            stream=sys.stderr,
        )
        if error.code in ("E_INCREMENTAL_MISMATCH", "E_ORACLE_MISMATCH"):
            return 3
        return 2
    except Exception as error:  # pragma: no cover - defensive CLI boundary
        message = f"{type(error).__name__}: {error}"
        _json_print(
            {
                "status": "error",
                "command": getattr(args, "command", None) or "demo",
                "error": {
                    "code": "E_INTERNAL",
                    "message": message,
                    "query": None,
                    "field": None,
                    "details": {},
                },
            },
            stream=sys.stderr,
        )
        return 4


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
