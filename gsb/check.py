from __future__ import annotations

import argparse
import json

import numpy as np

from .config import load_config
from .data import load_dataset_npz, make_synthetic_dataset
from .gradcheck import run_gradient_check_on_batch, write_gradient_check
from .model import init_params
from .train import class_balance_weights


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Finite-difference check at provided graph/weights")
    parser.add_argument("--config", default=None)
    parser.add_argument("--data", default=None)
    parser.add_argument("--weights", default=None)
    parser.add_argument("--out", default="artifacts/gradient_check.json")
    parser.add_argument("--coords", type=int, default=260)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--seed", type=int, default=7)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    graph, train_cfg = load_config(args.config)
    if args.data:
        dataset, graph, _ = load_dataset_npz(args.data, graph)
    else:
        train_data, _, _ = make_synthetic_dataset(
            graph, total_samples=max(2000, graph.num_classes * 100), seed=args.seed
        )
        dataset = train_data
    initial = None
    if args.weights:
        with np.load(args.weights, allow_pickle=False) as data:
            initial = {key: data[key] for key in data.files}
    params = init_params(graph, seed=args.seed, initial=initial)
    size = min(args.batch_size, len(dataset))
    batch = dataset.batch(np.arange(size))
    weights = class_balance_weights(dataset.y, graph.num_classes, train_cfg.balance_power)
    scale = weights[batch.y] / float(size)
    result = run_gradient_check_on_batch(
        graph, params, batch, scale, coordinate_count=args.coords, seed=args.seed
    )
    write_gradient_check(args.out, result)
    print(
        json.dumps(
            {
                key: value
                for key, value in result.items()
                if key not in {"checks"}
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
