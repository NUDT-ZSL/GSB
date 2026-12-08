from __future__ import annotations

import argparse
import json
import resource
import sys

import torch

from .benchmark import configure_threads, _batched_scores, _single_scores
from .config import RunConfig
from .generator import make_dataset
from .model import make_model
from .weights import build_weights


def peak_rss_mb() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return usage / (1024.0 * 1024.0)
    return usage / 1024.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Single-process peak-memory probe")
    parser.add_argument("--mode", choices=["single", "batch"], required=True)
    parser.add_argument("--n-parts", type=int, default=256)
    parser.add_argument("--micro-batch", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--weight-seed", type=int, default=4107)
    parser.add_argument("--max-tiles", type=int, default=12)
    parser.add_argument("--tile-size", type=int, default=12)
    parser.add_argument("--order", default="shuffle")
    parser.add_argument("--shuffle-seed", type=int, default=9001)
    args = parser.parse_args()

    threads = configure_threads()
    config = RunConfig(
        seed=args.seed,
        weight_seed=args.weight_seed,
        n_parts=args.n_parts,
        max_tiles=args.max_tiles,
        tile_size=args.tile_size,
        micro_batch_size=args.micro_batch,
        order=args.order,
        shuffle_seed=args.shuffle_seed,
    )
    samples = make_dataset(config)
    weights = build_weights(config.weight_seed)
    model = make_model(weights)
    model.eval()

    if args.mode == "single":
        _single_scores(samples, model)
    else:
        _batched_scores(samples, model, config)

    cuda_peak_mb = None
    if torch.cuda.is_available():
        cuda_peak_mb = torch.cuda.max_memory_allocated() / (1024.0 * 1024.0)

    print(
        json.dumps(
            {
                "mode": args.mode,
                "n_parts": len(samples),
                "micro_batch_size": args.micro_batch,
                "threads": threads,
                "peak_rss_mb": peak_rss_mb(),
                "peak_cuda_mb": cuda_peak_mb,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

