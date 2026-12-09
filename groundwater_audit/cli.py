"""Command-line interface for local quarterly estimation."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from .archive import archive_result, conclusion_digest
from .io import load_ledger
from .kernel import _decision, estimate_ledger
from .validation import validate_estimate


def _atomic_json(path: str | Path, payload: object) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, destination)


def _configure_logging(path: str | Path | None) -> None:
    handlers: list[logging.Handler] = []
    if path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(destination, encoding="utf-8"))
    handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=handlers,
        force=True,
    )


def _run(args: argparse.Namespace) -> dict:
    started = time.perf_counter()
    _configure_logging(args.log)
    path = Path(args.input)
    logging.info("loading ledger %s", path)
    ledger = load_ledger(
        path,
        sheet=args.sheet,
        reference_sheet=args.reference_sheet,
        aliases_file=args.aliases,
        target_quarter=args.target_quarter,
    )
    logging.info(
        "loaded %d canonical rows, %d quarters, target=%s",
        len(ledger.records),
        len(ledger.quarter_order),
        ledger.target_quarter,
    )
    result = estimate_ledger(
        ledger,
        input_path=path,
        validation_simulations=args.simulations,
        validation_seed=args.seed,
    )
    result.pop("_ledger", None)
    validate_estimate(
        result,
        ledger,
        simulations=args.simulations,
        seed=args.seed,
    )
    result["recommendation"] = _decision(
        result["validation"],
        result["drift"]["any_detected"],
        result["attribution"],
        result["overall"],
        result["strata"],
    )
    digest = conclusion_digest(result)
    result["conclusion_digest"] = digest

    if args.archive_dir:
        result["archive"] = archive_result(
            result,
            args.archive_dir,
            retention_limit=args.retention_limit,
        )
        logging.info(
            "archive: prior=%s consistent=%s action=%s",
            result["archive"]["prior_run_found"],
            result["archive"]["conclusion_consistent_with_prior"],
            result["archive"]["action"],
        )
    else:
        result["archive"] = {"enabled": False}

    result["runtime"]["total_wall_seconds"] = round(time.perf_counter() - started, 6)
    _atomic_json(args.result, result)
    for row in result["strata"]:
        logging.info(
            "layer %s n=%d y=%d p=%.6f ci=[%.6f, %.6f] evidence=%s drift=%s",
            row["stratum"],
            row["sample_size"],
            row["successes_observed"],
            row["point_estimate"]
            if row["point_estimate"] is not None
            else float("nan"),
            row["interval_95"]["low"] or 0.0,
            row["interval_95"]["high"] or 0.0,
            ",".join(row["evidence_categories"]),
            row["drift"].get("change_quarter") or "none",
        )
    logging.info(
        "attribution: uncertainty=%s (%.1f%%), events=%s (%.1f%%), shift=%s (%.1f%%), targets=%s",
        result["attribution"]["dominant_uncertainty_layer"],
        100.0 * (result["attribution"]["dominant_uncertainty_share"] or 0.0),
        result["attribution"]["dominant_event_layer"],
        100.0 * (result["attribution"]["dominant_event_share"] or 0.0),
        result["attribution"]["dominant_drift_layer"],
        100.0 * (result["attribution"]["dominant_drift_share"] or 0.0),
        result["attribution"]["target_layers"],
    )
    logging.info(
        "result: overall=%.4f [%.4f, %.4f], alert=%s, gates=%s",
        result["overall"]["point_estimate"] or 0.0,
        result["overall"]["interval_95"]["low"] or 0.0,
        result["overall"]["interval_95"]["high"] or 0.0,
        result["recommendation"]["publish_alert"],
        result["validation"].get("all_gates_pass"),
    )
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="groundwater-audit",
        description="Local stratified rare exceedance estimator and drift monitor",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    estimate = subparsers.add_parser("estimate", help="estimate one quarter and archive it")
    estimate.add_argument("--input", required=True, help="local CSV/TSV/XLSX/JSON ledger")
    estimate.add_argument("--sheet", default=None)
    estimate.add_argument("--reference-sheet", default=None)
    estimate.add_argument("--aliases", default=None, help="optional JSON column-alias map")
    estimate.add_argument("--target-quarter", default=None)
    estimate.add_argument("--result", default="artifacts/current_result.json")
    estimate.add_argument("--log", default="artifacts/current_run.log")
    estimate.add_argument("--archive-dir", default="archive")
    estimate.add_argument("--retention-limit", type=int, default=32)
    estimate.add_argument("--simulations", type=int, default=6000)
    estimate.add_argument("--seed", type=int, default=20261209)
    estimate.set_defaults(handler=_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except Exception as exc:
        logging.exception("run failed: %s", exc)
        return 2
    return 0

