"""Command-line interface for sample generation and event execution."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .cascades import CascadeError, load_cascades
from .engine import Kernel
from .generator import generate_sample
from .schema import SchemaError, load_json, load_schema


def _file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _input_metadata(paths: dict[str, str | None]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for label, path in paths.items():
        if path is None:
            continue
        payload[label] = {
            "file": Path(path).name,
            "sha256": _file_sha256(path),
        }
    return payload


def _write_json(path: str | Path, payload: dict[str, Any], *, compact: bool = False) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        if compact:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        else:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ticket-kernel",
        description="Deterministic local ticket transaction kernel",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate",
        help="generate deterministic sample tables, foreign keys, cascades, and events",
    )
    generate_parser.add_argument("--out-dir", default="samples")
    generate_parser.add_argument("--seed", type=int, default=20261129)

    run_parser = subparsers.add_parser(
        "run",
        help="execute an event stream and write the complete audit report",
    )
    source_group = run_parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--schema", help="unified tables + foreign_keys JSON")
    source_group.add_argument("--tables", help="tables JSON")
    run_parser.add_argument(
        "--foreign-keys",
        help="separate foreign_keys JSON (when --tables is used)",
    )
    run_parser.add_argument("--events", required=True, help="event stream JSON")
    run_parser.add_argument("--cascades", required=True, help="business cascade JSON")
    run_parser.add_argument("--output", required=True, help="audit report JSON path")
    run_parser.add_argument(
        "--snapshots",
        choices=["key", "all", "none"],
        default="key",
        help="snapshot policy: key events (default), every event, or none",
    )
    run_parser.add_argument(
        "--compact",
        action="store_true",
        help="write compact JSON instead of indented JSON",
    )
    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_sample(args.out_dir, args.seed)
    for label, path in paths.items():
        print(f"{label}: {path}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    if args.tables and not args.foreign_keys:
        table_document = load_json(args.tables)
        if "foreign_keys" not in table_document:
            raise SchemaError("--tables requires --foreign-keys when FKs are not embedded")
    schema = load_schema(
        schema_path=args.schema,
        tables_path=args.tables,
        foreign_keys_path=args.foreign_keys,
    )
    cascades_document = load_json(args.cascades)
    cascades = load_cascades(cascades_document, schema)
    events_document = load_json(args.events)
    kernel = Kernel(schema, cascades, snapshot_policy=args.snapshots)
    try:
        report = kernel.run(events_document)
    finally:
        kernel.close()
    payload = {
        "kernel_version": __version__,
        "input_metadata": _input_metadata(
            {
                "schema": args.schema,
                "tables": args.tables,
                "foreign_keys": args.foreign_keys,
                "events": args.events,
                "cascades": args.cascades,
            }
        ),
        "event_stream": {
            "seed": events_document.get("seed"),
            "declared_event_count": len(events_document.get("events", [])),
        },
        "options": {
            "snapshot_policy": args.snapshots,
        },
        **report,
    }
    _write_json(args.output, payload, compact=args.compact)
    if args.compact:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        sys.stdout.write("\n")
    else:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        sys.stdout.write("\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "run":
            return _cmd_run(args)
        parser.error("unknown command")
    except (SchemaError, CascadeError, OSError, json.JSONDecodeError) as exc:
        print(f"ticket-kernel: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
