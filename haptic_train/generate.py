from __future__ import annotations

import argparse
import shutil
from pathlib import Path
from typing import Any, Sequence

import numpy as np

VOCAB_SIZE = 256
NUM_CLASSES = 8
EMBEDDING_DIM = 16
PADDING_INDEX = 255
HOT_INDICES = (1, 2, 3, 7, 13, 42, 100, 200, 254)
BASE_RECORD_COUNT = 3000
TRIPLE_EXTRA_COUNT = 6000


def _row_to_line(row: dict[str, Any]) -> str:
    mask = "".join(str(int(value)) for value in row["mask"])
    indices = ",".join(str(int(value)) for value in row["indices"])
    weight = float(row["weight"])
    weight_text = f"{weight:.10g}"
    return "\t".join(
        [
            str(int(row["label"])),
            str(int(row["length"])),
            indices,
            mask,
            str(int(row["tail_padding"])),
            str(int(row["order_number"])),
            weight_text,
        ]
    )


def write_samples(rows: Sequence[dict[str, Any]], path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(_row_to_line(row) + "\n")
    return target


def edge_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    rows.append(
        {
            "label": 0,
            "length": 0,
            "indices": [],
            "mask": [],
            "tail_padding": 0,
            "order_number": 7,
            "weight": 1.0,
        }
    )
    rows.append(
        {
            "label": 3,
            "length": 0,
            "indices": [],
            "mask": [],
            "tail_padding": 0,
            "order_number": 7,
            "weight": 0.75,
        }
    )
    rows.append(
        {
            "label": 1,
            "length": 1,
            "indices": [7],
            "mask": [1],
            "tail_padding": 0,
            "order_number": 101,
            "weight": 1.25,
        }
    )
    rows.append(
        {
            "label": 5,
            "length": 1,
            "indices": [200],
            "mask": [1],
            "tail_padding": 0,
            "order_number": 102,
            "weight": 0.5,
        }
    )
    rows.append(
        {
            "label": 2,
            "length": 8,
            "indices": [42] * 8,
            "mask": [1] * 8,
            "tail_padding": 0,
            "order_number": 103,
            "weight": 1.5,
        }
    )
    rows.append(
        {
            "label": 4,
            "length": 6,
            "indices": [13, 13, 7, 13, 200, 7],
            "mask": [1] * 6,
            "tail_padding": 0,
            "order_number": 7,
            "weight": 1.0,
        }
    )

    long_length = 256
    high_indices = [PADDING_INDEX] * long_length
    high_mask = [0] * long_length
    for position in range(56):
        high_indices[position] = HOT_INDICES[position % len(HOT_INDICES)]
        high_mask[position] = 1
    rows.append(
        {
            "label": 6,
            "length": long_length,
            "indices": high_indices,
            "mask": high_mask,
            "tail_padding": 200,
            "order_number": 201,
            "weight": 1.1,
        }
    )

    sparse_indices = [PADDING_INDEX] * long_length
    sparse_mask = [0] * long_length
    for position, contact_index in ((0, 1), (3, 3), (10, 42), (20, 100), (35, 254)):
        sparse_indices[position] = contact_index
        sparse_mask[position] = 1
    rows.append(
        {
            "label": 7,
            "length": long_length,
            "indices": sparse_indices,
            "mask": sparse_mask,
            "tail_padding": 220,
            "order_number": 202,
            "weight": 0.9,
        }
    )

    for record_index, length in enumerate((64, 128, 256)):
        rows.append(
            {
                "label": record_index % NUM_CLASSES,
                "length": length,
                "indices": [PADDING_INDEX] * length,
                "mask": [0] * length,
                "tail_padding": length,
                "order_number": 300 + record_index,
                "weight": 0.8 + 0.1 * record_index,
            }
        )

    for duplicate_order in range(12):
        rows.append(
            {
                "label": duplicate_order % NUM_CLASSES,
                "length": 5 + duplicate_order % 4,
                "indices": [HOT_INDICES[duplicate_order % len(HOT_INDICES)]] * (5 + duplicate_order % 4),
                "mask": [1] * (5 + duplicate_order % 4),
                "tail_padding": 0,
                "order_number": 7,
                "weight": 1.0 + (duplicate_order % 3) * 0.1,
            }
        )
    return rows


def _random_row(rng: np.random.Generator, *, length_scale: float, force_high_padding: bool = False) -> dict[str, Any]:
    shape_choice = rng.random()
    if force_high_padding or shape_choice < 0.18:
        length = int(rng.integers(max(64, int(64 * length_scale)), 257))
        maximum_valid = max(1, int(length * 0.28))
        valid_count = int(rng.integers(1, maximum_valid + 1))
        prefix_length = int(
            rng.integers(max(valid_count + 1, int(length * 0.25)), length + 1)
        )
        tail_padding = length - prefix_length
        candidate_positions = np.arange(prefix_length)
        valid_positions = rng.choice(candidate_positions, size=valid_count, replace=False)
    elif shape_choice < 0.195:
        length = int(rng.integers(max(32, int(32 * length_scale)), 257))
        valid_positions = np.array([], dtype=np.int64)
        tail_padding = length
        valid_count = 0
    elif shape_choice < 0.21:
        length = 0
        valid_positions = np.array([], dtype=np.int64)
        tail_padding = 0
        valid_count = 0
    elif length_scale > 1.0 and shape_choice < 0.34:
        long_lower = min(256, max(32, int(96 * length_scale)))
        length = int(rng.integers(long_lower, 257))
        tail_padding = int(rng.integers(0, min(24, max(0, length - 1)) + 1))
        prefix_length = length - tail_padding
        valid_count = int(rng.integers(1, prefix_length + 1))
        valid_positions = rng.choice(np.arange(prefix_length), size=valid_count, replace=False)
    else:
        upper = max(8, int(48 * length_scale))
        length = int(rng.integers(4, min(256, upper) + 1))
        tail_padding = int(rng.integers(0, min(12, length - 1) + 1))
        prefix_length = length - tail_padding
        valid_count = int(rng.integers(1, prefix_length + 1))
        valid_positions = rng.choice(np.arange(prefix_length), size=valid_count, replace=False)

    indices = [PADDING_INDEX] * length
    mask = [0] * length
    for position in valid_positions:
        position_int = int(position)
        if rng.random() < 0.65:
            contact_index = int(HOT_INDICES[int(rng.integers(0, len(HOT_INDICES)))])
        else:
            contact_index = int(rng.integers(0, PADDING_INDEX))
        indices[position_int] = contact_index
        mask[position_int] = 1

    if rng.random() < 0.72:
        order_number = int(rng.integers(0, 32))
    else:
        order_number = int(rng.integers(0, 100000))

    return {
        "label": int(rng.integers(0, NUM_CLASSES)),
        "length": length,
        "indices": indices,
        "mask": mask,
        "tail_padding": int(tail_padding),
        "order_number": order_number,
        "weight": float(rng.uniform(0.5, 1.5)),
    }


def generate_base_rows(count: int = BASE_RECORD_COUNT, seed: int = 20261211) -> list[dict[str, Any]]:
    rows = edge_rows()
    rng = np.random.default_rng(seed)
    while len(rows) < count:
        rows.append(_random_row(rng, length_scale=1.0))
    return rows[:count]


def generate_triple_extra_rows(count: int = TRIPLE_EXTRA_COUNT, seed: int = 20261212) -> list[dict[str, Any]]:
    rng = np.random.default_rng(seed)
    return [_random_row(rng, length_scale=3.0) for _ in range(count)]


def write_initial_checkpoint(path: str | Path, seed: int = 424242) -> Path:
    import torch

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    generator = np.random.default_rng(seed)
    embedding = generator.normal(0.0, 0.12, size=(VOCAB_SIZE, EMBEDDING_DIM)).astype(np.float64)
    classifier_weight = generator.normal(0.0, 0.10, size=(NUM_CLASSES, EMBEDDING_DIM)).astype(np.float64)
    classifier_bias = generator.normal(0.0, 0.02, size=(NUM_CLASSES,)).astype(np.float64)

    parameters = [
        torch.tensor(embedding, dtype=torch.float64, requires_grad=True),
        torch.tensor(classifier_weight, dtype=torch.float64, requires_grad=True),
        torch.tensor(classifier_bias, dtype=torch.float64, requires_grad=True),
    ]
    optimizer = torch.optim.Adam(parameters, lr=2.0e-3, betas=(0.9, 0.999), eps=1.0e-8)
    warmup_grads = [
        torch.tensor(generator.normal(0.0, 0.004, size=(VOCAB_SIZE, EMBEDDING_DIM)), dtype=torch.float64),
        torch.tensor(generator.normal(0.0, 0.006, size=(NUM_CLASSES, EMBEDDING_DIM)), dtype=torch.float64),
        torch.tensor(generator.normal(0.0, 0.002, size=(NUM_CLASSES,)), dtype=torch.float64),
    ]
    for parameter, gradient in zip(parameters, warmup_grads):
        parameter.grad = gradient
    optimizer.step()
    optimizer.zero_grad(set_to_none=True)

    checkpoint = {
        "format": "haptic-touch-kernel/1",
        "vocab_size": VOCAB_SIZE,
        "num_classes": NUM_CLASSES,
        "embedding_dim": EMBEDDING_DIM,
        "config": {
            "pooling": "masked_mean",
            "loss": "weighted_cross_entropy_global_weight",
            "max_sequence_length": 256,
            "optimizer": "adam",
        },
        "parameters": {
            "embedding.weight": parameters[0].detach().numpy().copy(),
            "classifier.weight": parameters[1].detach().numpy().copy(),
            "classifier.bias": parameters[2].detach().numpy().copy(),
        },
        "optimizer": {
            "type": "adam",
            "lr": 2.0e-3,
            "betas": (0.9, 0.999),
            "eps": 1.0e-8,
            "weight_decay": 0.0,
            "state_dict": optimizer.state_dict(),
        },
    }
    torch.save(checkpoint, target)
    return target


def generate_datasets(output_root: str | Path = "data") -> dict[str, Path]:
    root = Path(output_root)
    edge_dir = root / "edge"
    base_dir = root / "base"
    triple_dir = root / "triple"

    write_samples(edge_rows(), edge_dir / "samples.tsv")
    base_rows = generate_base_rows()
    write_samples(base_rows, base_dir / "samples.tsv")

    triple_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(base_dir / "samples.tsv", triple_dir / "samples.tsv")
    extra_rows = generate_triple_extra_rows()
    with (triple_dir / "samples.tsv").open("a", encoding="utf-8", newline="\n") as handle:
        for row in extra_rows:
            handle.write(_row_to_line(row) + "\n")

    init_path = root / "initial_parameters.pt"
    write_initial_checkpoint(init_path)
    for directory in (edge_dir, base_dir, triple_dir):
        shutil.copyfile(init_path, directory / "initial_parameters.pt")

    return {
        "root": root,
        "edge": edge_dir / "samples.tsv",
        "base": base_dir / "samples.tsv",
        "triple": triple_dir / "samples.tsv",
        "init": init_path,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成触觉标记训练的自包含样本与初始参数")
    parser.add_argument("--out", default="data", help="数据输出根目录")
    args = parser.parse_args(argv)
    paths = generate_datasets(args.out)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
