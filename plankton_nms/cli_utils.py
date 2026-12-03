"""Shared command-line helpers for the four executable entry points."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import ConfigError, RunConfig, build_run_config
from .iou import IoUMatrix
from .synthesis import CandidateBatch, load_batch, save_batch, synthesize_candidates

DEFAULT_DB_PATH = "data/plankton_nms.sqlite3"


def add_config_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--seed",
        default=None,
        help="Fixed integer random seed (default: 20261204).",
    )
    parser.add_argument(
        "--iou-threshold",
        "--iou_threshold",
        dest="iou_threshold",
        default=None,
        help="Required same-category IoU suppression threshold in [0, 1].",
    )
    parser.add_argument(
        "--confidence-min",
        "--confidence_min",
        dest="confidence_min",
        default=None,
        help="Required confidence lower bound in [0, 1]. Lower scores are prefiltered.",
    )


def add_batch_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--input",
        default=None,
        help="Candidate NPZ from generate_candidates.py. If omitted, data is generated.",
    )
    parser.add_argument(
        "--views",
        type=int,
        default=32,
        help="Number of synthetic views when --input is omitted (default: 32).",
    )
    parser.add_argument(
        "--noise-per-view",
        type=int,
        default=3,
        help="Low-confidence noise candidates per synthetic view (default: 3).",
    )


def config_from_args(args: argparse.Namespace) -> RunConfig:
    return build_run_config(args.seed, args.iou_threshold, args.confidence_min)


def load_or_generate_batch(
    args: argparse.Namespace,
    config: RunConfig,
) -> CandidateBatch:
    if args.input:
        batch = load_batch(args.input)
        if batch.config != config:
            raise ConfigError(
                "input",
                "The input batch was generated with different seed/"
                "iou_threshold/confidence_min values. Regenerate it with the "
                "requested configuration.",
                args.input,
            )
        return batch
    return synthesize_candidates(
        config.seed,
        config.iou_threshold,
        config.confidence_min,
        views=args.views,
        noise_per_view=args.noise_per_view,
    )


def emit_json(payload: dict[str, Any], *, stream: Any = sys.stdout) -> None:
    json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
    stream.write("\n")


def emit_config_error(error: ConfigError) -> int:
    emit_json(error.as_dict(), stream=sys.stderr)
    return 2


def emit_error(code: str, message: str, **details: Any) -> int:
    payload: dict[str, Any] = {"code": code, "message": message}
    payload.update(details)
    emit_json(payload, stream=sys.stderr)
    return 1


def load_input_or_exit(
    args: argparse.Namespace,
) -> tuple[RunConfig, CandidateBatch] | None:
    try:
        config = config_from_args(args)
        batch = load_or_generate_batch(args, config)
        return config, batch
    except ConfigError as error:
        emit_config_error(error)
        return None


def write_candidate_bundle(
    output: str | Path,
    metadata_output: str | Path | None,
    batch: CandidateBatch,
    *,
    views: int,
) -> tuple[Path, Path]:
    output_path = save_batch(output, batch)
    if metadata_output is None:
        metadata_path = Path(str(output_path) + ".metadata.json")
    else:
        metadata_path = Path(metadata_output)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    with metadata_path.open("w", encoding="utf-8") as handle:
        json.dump(
            batch.metadata(views=views),
            handle,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        handle.write("\n")
    return output_path, metadata_path


def write_iou_matrices(path: str | Path, matrices: dict[int, IoUMatrix]) -> Path:
    """Write one dense matrix and validity mask per category."""

    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {}
    for category_id, iou_matrix in sorted(matrices.items()):
        prefix = f"category_{int(category_id)}"
        payload[f"{prefix}_candidate_ids"] = iou_matrix.candidate_ids
        payload[f"{prefix}_iou"] = iou_matrix.matrix
        payload[f"{prefix}_valid"] = iou_matrix.valid
    import numpy as np

    np.savez_compressed(output, **payload)
    return output


def default_report_path(config: RunConfig) -> str:
    return (
        f"reports/consistency_seed{config.seed}_"
        f"iou{config.iou_threshold:.6g}_conf{config.confidence_min:.6g}.json"
    )


def default_csv_path(report_path: str | Path) -> str:
    return str(Path(report_path).with_suffix(".csv"))
