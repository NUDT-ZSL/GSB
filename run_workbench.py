"""CLI entry point for the chunked protein-attention workbench."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from workbench.config import (
    SUPPORTED_ACTIVATIONS,
    SUPPORTED_LAYOUTS,
    SUPPORTED_TIMING_MODES,
    WorkbenchConfig,
)
from workbench.generator import generate_embedding, generate_partition
from workbench.reporting import build_workbench, save_artifacts, write_report


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return parsed


def _non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0.0:
        raise argparse.ArgumentTypeError("value must be non-negative")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Chunk protein-sequence embeddings, apply ReLU/GELU, transpose to "
            "attention-head layout, and compare against a whole-sequence reference."
        )
    )
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--sequence-length", type=_positive_int, default=97)
    parser.add_argument("--embedding-dim", type=_positive_int, default=48)
    parser.add_argument("--chunk-size", type=_positive_int, default=16)
    parser.add_argument(
        "--activation", choices=SUPPORTED_ACTIVATIONS, default="gelu"
    )
    parser.add_argument("--heads", type=_positive_int, default=4)
    parser.add_argument(
        "--layout", choices=SUPPORTED_LAYOUTS, default="heads_head_dim_sequence"
    )
    parser.add_argument("--saturation-threshold", type=float, default=3.0)
    parser.add_argument(
        "--comparison-tolerance", type=_non_negative_float, default=0.0
    )
    parser.add_argument(
        "--timing-mode",
        choices=SUPPORTED_TIMING_MODES,
        default="deterministic",
        help=(
            "deterministic uses a stable logical work model; measured includes "
            "one-shot wall-clock timings and may make reports differ across runs."
        ),
    )
    parser.add_argument(
        "--report",
        default="report.json",
        help="path to the stable JSON report (default: report.json)",
    )
    parser.add_argument(
        "--artifact-dir",
        default="artifacts",
        help="directory for deterministic .npy tensors (default: artifacts)",
    )
    parser.add_argument(
        "--no-artifacts",
        action="store_true",
        help="skip writing .npy sidecar tensors",
    )
    parser.add_argument(
        "--generate-only",
        action="store_true",
        help="generate and print sample/chunk metadata without running the operators",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = WorkbenchConfig(
            seed=args.seed,
            sequence_length=args.sequence_length,
            embedding_dim=args.embedding_dim,
            chunk_size=args.chunk_size,
            activation=args.activation,
            heads=args.heads,
            target_layout=args.layout,
            saturation_threshold=args.saturation_threshold,
            comparison_tolerance=args.comparison_tolerance,
            timing_mode=args.timing_mode,
        )
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))

    embedding = generate_embedding(config)
    if args.generate_only:
        blocks = generate_partition(config.sequence_length, config.chunk_size)
        print(
            f"seed={config.seed} shape={embedding.shape} "
            f"chunks={len(blocks)} chunk_size={config.chunk_size} "
            f"remainder={config.remainder} activation={config.activation}"
        )
        print(f"embedding_sha256={hashlib.sha256(embedding.tobytes()).hexdigest()}")
        for block in blocks:
            print(
                f"block={block['block_index']} "
                f"[{block['start_residue']}:{block['end_residue_exclusive']}) "
                f"length={block['length']} "
                f"tail={block['is_tail_remainder']}"
            )
        return 0

    result = build_workbench(config, embedding)
    report_path = write_report(result.report, args.report)
    artifact_paths = {}
    if not args.no_artifacts:
        artifact_paths = save_artifacts(result, args.artifact_dir)

    summary = result.report["result_summary"]
    tail = result.report["tail_validation"]
    print(f"report: {Path(report_path).resolve()}")
    if artifact_paths:
        print(f"artifacts: {Path(args.artifact_dir).resolve()}")
    print(
        f"chunks={summary['chunk_count']} "
        f"remainder={config.remainder} "
        f"tail_length={summary['tail_actual_length'] if tail['present'] else 'n/a'}"
    )
    print(
        "max_abs_error: "
        f"activation={summary['activation_max_abs_error']:.12g} "
        f"transpose={summary['transpose_max_abs_error']:.12g} "
        f"within_tolerance={summary['within_comparison_tolerance']}"
    )
    print(
        f"target_contiguous={summary['target_c_contiguous']} "
        f"timing_mode={config.timing_mode} "
        f"activation={config.activation} "
        f"layout={config.target_layout}"
    )
    if config.timing_mode == "measured":
        print(
            "note: measured timing values are wall-clock observations and are "
            "not guaranteed to be byte-reproducible across runs.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
