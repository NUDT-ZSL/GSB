#!/usr/bin/env python3
"""Entry point for deterministic ranch feeding analysis.

Commands:
  run       generate missing fixtures, analyze, and write the SQLite snapshot
  generate  write only the deterministic topology and sample files
  analyze   analyze existing fixtures and write the SQLite snapshot
  verify    run the whole pipeline twice and compare bytes plus reference checks
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from ranch_ops.analysis import FILES, analyze_inputs
from ranch_ops.config import DEFAULT_SEED, SCHEMA_VERSION
from ranch_ops.database import build_snapshot, snapshot_counts
from ranch_ops.generator import write_workspace
from ranch_ops.util import atomic_write_text, sha256_file, stable_json
from ranch_ops.verify import verify_snapshot


def _resolve_paths(args: argparse.Namespace) -> tuple[Path, Path, Path, Path]:
    workspace = Path(args.workspace)
    topology = Path(args.topology) if args.topology else workspace / "topology.json"
    samples = (
        Path(args.samples_dir)
        if args.samples_dir
        else workspace / "samples"
    )
    database = (
        Path(args.db) if args.db else workspace / "ranch_snapshot.sqlite"
    )
    manifest = (
        Path(args.manifest)
        if args.manifest
        else workspace / "snapshot_manifest.json"
    )
    return topology, samples, database, manifest


def _write_manifest(
    path: Path,
    *,
    topology: Path,
    samples: Path,
    database: Path,
    result: dict[str, Any],
    snapshot_digest: str,
) -> None:
    source_hashes = {topology.name: sha256_file(topology)}
    for name in FILES.values():
        source_hashes[name] = sha256_file(samples / name)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": result["seed"],
        "snapshot_sha256": snapshot_digest,
        "source_sha256": dict(sorted(source_hashes.items())),
        "snapshot_counts": snapshot_counts(database),
        "summary": result["summary"],
    }
    atomic_write_text(path, stable_json(manifest) + "\n")


def _analyze_and_write(
    topology: Path,
    samples: Path,
    database: Path,
    manifest: Path,
    seed: int,
) -> tuple[dict[str, Any], str]:
    result = analyze_inputs(topology, samples, seed=seed)
    digest = build_snapshot(
        result,
        database,
        topology_path=topology,
        samples_dir=samples,
        seed=seed,
    )
    _write_manifest(
        manifest,
        topology=topology,
        samples=samples,
        database=database,
        result=result,
        snapshot_digest=digest,
    )
    return result, digest


def _run(args: argparse.Namespace) -> int:
    topology, samples, database, manifest = _resolve_paths(args)
    required = [topology] + [samples / name for name in FILES.values()]
    missing = [path for path in required if not path.exists()]
    if args.regenerate:
        generated = write_workspace(topology, samples, seed=args.seed)
        if not args.quiet:
            print(
                "generated: "
                + json.dumps(generated, ensure_ascii=False, sort_keys=True)
            )
    elif missing:
        write_topology = not topology.exists()
        write_samples = any(
            not (samples / name).exists() for name in FILES.values()
        )
        generated = write_workspace(
            topology,
            samples,
            seed=args.seed,
            write_topology=write_topology,
            write_samples=write_samples,
        )
        if not args.quiet:
            print(
                "generated missing inputs: "
                + json.dumps(generated, ensure_ascii=False, sort_keys=True)
            )
    result, digest = _analyze_and_write(
        topology,
        samples,
        database,
        manifest,
        args.seed,
    )
    if not args.quiet:
        output = {
            "snapshot": str(database),
            "manifest": str(manifest),
            "sha256": digest,
            "summary": result["summary"],
        }
        print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    return 0


def _generate(args: argparse.Namespace) -> int:
    topology, samples, _, _ = _resolve_paths(args)
    result = write_workspace(topology, samples, seed=args.seed)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


def _analyze(args: argparse.Namespace) -> int:
    topology, samples, database, manifest = _resolve_paths(args)
    result, digest = _analyze_and_write(
        topology,
        samples,
        database,
        manifest,
        args.seed,
    )
    output = {
        "snapshot": str(database),
        "manifest": str(manifest),
        "sha256": digest,
        "summary": result["summary"],
    }
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))
    return 0


def _verify(args: argparse.Namespace) -> int:
    reports: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="ranch-verify-a-") as first_dir:
        with tempfile.TemporaryDirectory(prefix="ranch-verify-b-") as second_dir:
            for directory in (first_dir, second_dir):
                root = Path(directory)
                topology = root / "topology.json"
                samples = root / "samples"
                database = root / "ranch_snapshot.sqlite"
                manifest = root / "snapshot_manifest.json"
                write_workspace(topology, samples, seed=args.seed)
                _result, digest = _analyze_and_write(
                    topology,
                    samples,
                    database,
                    manifest,
                    args.seed,
                )
                reports.append(
                    {
                        "root": root,
                        "topology_sha256": sha256_file(topology),
                        "sample_sha256": {
                            name: sha256_file(samples / name)
                            for name in FILES.values()
                        },
                        "snapshot_sha256": digest,
                        "manifest_sha256": sha256_file(manifest),
                        "database": database,
                        "topology": topology,
                        "samples": samples,
                    }
                )

            first, second = reports
            same_inputs = (
                first["topology_sha256"] == second["topology_sha256"]
                and first["sample_sha256"] == second["sample_sha256"]
            )
            same_snapshot = (
                first["snapshot_sha256"] == second["snapshot_sha256"]
            )
            same_manifest = (
                first["manifest_sha256"] == second["manifest_sha256"]
            )
            reference = verify_snapshot(
                first["database"],
                first["topology"],
                first["samples"],
            )
            report = {
                "ok": bool(
                    same_inputs
                    and same_snapshot
                    and same_manifest
                    and reference["ok"]
                ),
                "same_inputs": same_inputs,
                "same_snapshot_bytes": same_snapshot,
                "same_manifest_bytes": same_manifest,
                "snapshot_sha256": first["snapshot_sha256"],
                "reference": reference,
            }
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
            return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=("run", "generate", "analyze", "verify"),
    )
    parser.add_argument("--workspace", default=".")
    parser.add_argument("--topology")
    parser.add_argument("--samples-dir")
    parser.add_argument("--db")
    parser.add_argument("--manifest")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--regenerate", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.command == "generate":
        return _generate(args)
    if args.command == "analyze":
        return _analyze(args)
    if args.command == "verify":
        return _verify(args)
    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
