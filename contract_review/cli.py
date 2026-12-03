"""Command line interface for the contract review toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .acceptance import run_acceptance
from .config import Config, load_config, save_config
from .ingest import load_page_bundle
from .pipeline import ContractReviewPipeline
from .synthetic import generate_dataset, iter_page_dirs
from .storage import ResultStore


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _load_config_arg(path: str | None) -> Config:
    return load_config(path) if path else Config()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="contract_review",
        description="Seal/signature contract compliance review pipeline.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate a seeded synthetic dataset.")
    gen.add_argument("--out", required=True, help="Dataset output directory")
    gen.add_argument("--seed", type=int, default=20261204)
    gen.add_argument("--train-n", type=int, default=64)
    gen.add_argument("--batch-n", type=int, default=36)
    gen.add_argument("--incoming-n", type=int, default=1)
    gen.add_argument("--config", help="Optional Config JSON path")

    train = sub.add_parser("train", help="Train the two MIL discriminators.")
    train.add_argument("--data", required=True, help="Dataset root (contains train/)")
    train.add_argument("--model", required=True, help="Output model .npz path")
    train.add_argument("--config")
    train.add_argument("--epochs", type=int, default=None)
    train.add_argument("--seed", type=int, default=1234)

    batch = sub.add_parser("run-batch", help="Process a split and persist a batch.")
    batch.add_argument("--data", required=True)
    batch.add_argument("--split", default="batch")
    batch.add_argument("--batch-id", required=True)
    batch.add_argument("--model", required=True)
    batch.add_argument("--store", required=True)
    batch.add_argument("--config")

    inc = sub.add_parser("incremental", help="Recompute one newly arrived page.")
    inc.add_argument("--data", required=True)
    inc.add_argument("--batch-id", required=True)
    inc.add_argument("--model", required=True)
    inc.add_argument("--store", required=True)
    inc.add_argument("--page-dir", required=True, help="Single pages/<id> directory")
    inc.add_argument("--config")

    verify = sub.add_parser("verify", help="Recompute batch and compare box sets.")
    verify.add_argument("--data", required=True)
    verify.add_argument("--split", default="batch")
    verify.add_argument("--batch-id", required=True)
    verify.add_argument("--model", required=True)
    verify.add_argument("--store", required=True)
    verify.add_argument("--config")
    verify.add_argument("--extra-page-dir", action="append", default=[])

    read = sub.add_parser("read-batch", help="Read a persisted batch with drift flags.")
    read.add_argument("--store", required=True)
    read.add_argument("--batch-id", required=True)
    read.add_argument("--config")
    read.add_argument("--summary-only", action="store_true")

    review = sub.add_parser("set-review", help="Update review status of a page.")
    review.add_argument("--store", required=True)
    review.add_argument("--batch-id", required=True)
    review.add_argument("--page-id", required=True)
    review.add_argument("--status", choices=["pending", "confirmed", "rejected"], required=True)
    review.add_argument("--reviewer")
    review.add_argument("--note")

    validate = sub.add_parser("validate", help="Validate one page bundle.")
    validate.add_argument("--page-dir", required=True)

    accept = sub.add_parser("acceptance", help="Run the full acceptance verification.")
    accept.add_argument("--work", default="output/contract_review")
    accept.add_argument("--seed", type=int, default=20261204)
    accept.add_argument("--train-n", type=int, default=64)
    accept.add_argument("--batch-n", type=int, default=36)
    accept.add_argument("--incoming-n", type=int, default=1)
    accept.add_argument("--epochs", type=int, default=None)

    cfgcmd = sub.add_parser("write-config", help="Write a default Config JSON.")
    cfgcmd.add_argument("--out", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        config = _load_config_arg(args.config) if args.config else Config(seed=args.seed)
        manifest = generate_dataset(
            args.out, seed=args.seed, train_n=args.train_n,
            batch_n=args.batch_n, incoming_n=args.incoming_n, cfg=config,
        )
        _print_json({"out": str(Path(args.out).resolve()), "splits": {
            k: len(v) for k, v in manifest["splits"].items()}})
        return 0

    if args.command == "write-config":
        path = save_config(Config(), args.out)
        print(f"wrote {path}")
        return 0

    if args.command == "train":
        config = _load_config_arg(args.config)
        pipeline = ContractReviewPipeline(config=config)
        model = pipeline.train(
            args.data, args.model, seed=args.seed, epochs=args.epochs,
            progress=lambda msg: print(msg),
        )
        info = model.train_info["classes"]
        _print_json({
            "model": str(Path(args.model).resolve()),
            "seal_train_accuracy": info["seal"]["train_accuracy"],
            "signature_train_accuracy": info["signature"]["train_accuracy"],
            "seal_weights": [info["seal"]["class_weight_positive"],
                             info["seal"]["class_weight_negative"]],
        })
        return 0

    if args.command == "run-batch":
        config = _load_config_arg(args.config)
        pipeline = ContractReviewPipeline(config=config, store=ResultStore(args.store))
        pipeline.load_model(args.model)
        page_dirs = iter_page_dirs(Path(args.data) / args.split)
        results = pipeline.run_batch(
            page_dirs, args.batch_id, progress=lambda msg: print(msg)
        )
        summary = [{
            "page_id": r.page_id,
            "scenario": r.record.get("scenario"),
            "predictions": r.record["predictions"],
            "seal_candidates": len(r.record["candidates"]["seal"]),
            "signature_candidates": len(r.record["candidates"]["signature"]),
            "anomalies": [a["code"] for a in r.record["anomalies"]],
        } for r in results]
        _print_json({"batch_id": args.batch_id, "pages": len(results), "pages_summary": summary})
        return 0

    if args.command == "incremental":
        config = _load_config_arg(args.config)
        pipeline = ContractReviewPipeline(config=config, store=ResultStore(args.store))
        pipeline.load_model(args.model)
        result = pipeline.incremental_page(args.batch_id, args.page_dir)
        _print_json({
            "page_id": result.page_id,
            "elapsed_ms": result.elapsed_ms,
            "predictions": result.record["predictions"],
            "candidate_boxes": {
                c: [cand["box"] for cand in result.record["candidates"][c]]
                for c in ("seal", "signature")
            },
            "anomalies": [a["code"] for a in result.record["anomalies"]],
        })
        return 0

    if args.command == "verify":
        config = _load_config_arg(args.config)
        pipeline = ContractReviewPipeline(config=config, store=ResultStore(args.store))
        pipeline.load_model(args.model)
        page_dirs = iter_page_dirs(Path(args.data) / args.split)
        page_dirs.extend(Path(p) for p in args.extra_page_dir)
        report = pipeline.verify_consistency(args.batch_id, page_dirs)
        _print_json(report)
        return 0 if report["consistent"] else 2

    if args.command == "read-batch":
        config = _load_config_arg(args.config) if args.config else None
        store = ResultStore(args.store)
        readback = store.read_batch(args.batch_id, config)
        if args.summary_only:
            _print_json({
                "batch_id": args.batch_id,
                "records": len(readback["records"]),
                "stale_page_ids": readback["stale_page_ids"],
                "pages": [{
                    "page_id": r["page_id"],
                    "review_status": r.get("review_status"),
                    "stale": r["stale"],
                    "stale_reasons": r["stale_reasons"],
                    "anomalies": [a["code"] for a in r["anomalies"]],
                } for r in readback["records"]],
            })
        else:
            _print_json(readback)
        return 0

    if args.command == "set-review":
        store = ResultStore(args.store)
        record = store.set_review_status(
            args.batch_id, args.page_id, args.status,
            reviewer=args.reviewer, note=args.note,
        )
        _print_json({"page_id": args.page_id, "review_status": record["review_status"],
                     "reviewer": record.get("reviewer"), "reviewed_at": record.get("reviewed_at")})
        return 0

    if args.command == "validate":
        image, meta, _array = load_page_bundle(args.page_dir)
        _print_json({"page_id": meta["page_id"], "size": list(image.size),
                     "labels": meta["labels"], "template_version": meta["template_version"],
                     "valid": True})
        return 0

    if args.command == "acceptance":
        report = run_acceptance(
            args.work, seed=args.seed, train_n=args.train_n,
            batch_n=args.batch_n, incoming_n=args.incoming_n, epochs=args.epochs,
        )
        _print_json({
            "passed": report["passed"],
            "failures": report["failures"],
            "summary": report.get("summary"),
            "report_path": str(Path(args.work) / "acceptance_report.json"),
        })
        return 0 if report["passed"] else 1

    parser.error(f"unknown command {args.command}")  # pragma: no cover
    return 2


if __name__ == "__main__":
    sys.exit(main())
