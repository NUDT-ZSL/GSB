"""Command-line interface for data generation and the analysis pipeline.

Examples:
    python -m heat_prediction.cli generate --data-dir data --seed 42
    python -m heat_prediction.cli analyze --data-dir data --out-dir artifacts/run --seed 42
    python -m heat_prediction.cli all --data-dir data --out-dir artifacts/run --seed 42
"""

from __future__ import annotations

import argparse
import json

from . import config as C
from .data_gen import write_batch
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic early-window topic heat prediction"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Generate seeded train/holdout batches")
    gen.add_argument("--data-dir", required=True)
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--train-topics", type=int, default=C.DEFAULT_TRAIN_SPEC.n_topics)
    gen.add_argument("--holdout-topics", type=int, default=C.DEFAULT_HOLDOUT_SPEC.n_topics)

    analyze = sub.add_parser("analyze", help="Run the full analysis pipeline")
    analyze.add_argument("--data-dir", required=True)
    analyze.add_argument("--out-dir", required=True)
    analyze.add_argument("--seed", type=int, default=42)

    all_cmd = sub.add_parser("all", help="Generate data then analyze")
    all_cmd.add_argument("--data-dir", required=True)
    all_cmd.add_argument("--out-dir", required=True)
    all_cmd.add_argument("--seed", type=int, default=42)
    all_cmd.add_argument("--train-topics", type=int, default=C.DEFAULT_TRAIN_SPEC.n_topics)
    all_cmd.add_argument("--holdout-topics", type=int, default=C.DEFAULT_HOLDOUT_SPEC.n_topics)
    return parser


def _replace(seed: int, train_n: int, hold_n: int):
    train = C.BatchSpec(
        name="train",
        n_topics=train_n,
        use_aliases=False,
        inject_unknown=False,
        cold_fraction=C.DEFAULT_TRAIN_SPEC.cold_fraction,
        missing_fraction=C.DEFAULT_TRAIN_SPEC.missing_fraction,
        burst_fraction=C.DEFAULT_TRAIN_SPEC.burst_fraction,
        duplicate_fraction=C.DEFAULT_TRAIN_SPEC.duplicate_fraction,
        seed=seed,
    )
    hold = C.BatchSpec(
        name="holdout",
        n_topics=hold_n,
        use_aliases=True,
        inject_unknown=True,
        cold_fraction=C.DEFAULT_HOLDOUT_SPEC.cold_fraction,
        missing_fraction=C.DEFAULT_HOLDOUT_SPEC.missing_fraction,
        burst_fraction=C.DEFAULT_HOLDOUT_SPEC.burst_fraction,
        duplicate_fraction=C.DEFAULT_HOLDOUT_SPEC.duplicate_fraction,
        seed=seed + 1,
    )
    return train, hold


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.command in {"generate", "all"}:
        train_spec, hold_spec = _replace(
            args.seed, args.train_topics, args.holdout_topics
        )
        for spec in (train_spec, hold_spec):
            paths = write_batch(spec, args.data_dir)
            print(f"[generate] {spec.name}: wrote {len(paths)} files to {args.data_dir}")
    if args.command in {"analyze", "all"}:
        result = run_pipeline(args.data_dir, args.out_dir, args.seed)
        print("[analyze] result:")
        print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
