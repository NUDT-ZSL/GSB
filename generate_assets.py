from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from imaging_federation.model import (
    PARAMETER_ORDER,
    initialize_parameters,
    loss_and_gradients,
    sgd_step,
    validation_loss,
)


NODE_IDS = ("site-north", "site-east", "site-south")


def _render_split(rng: np.random.Generator, count: int) -> tuple[np.ndarray, np.ndarray]:
    height = width = 8
    y, x = np.mgrid[0:height, 0:width]
    images = np.empty((count, 1, height, width), dtype=np.float64)
    labels = np.empty((count, height, width), dtype=np.int64)
    for index in range(count):
        image = 0.08 + 0.025 * rng.standard_normal((height, width))
        image += 0.04 * x / max(width - 1, 1)
        label = np.zeros((height, width), dtype=np.int64)

        circle_x = rng.uniform(1.5, width - 1.5)
        circle_y = rng.uniform(1.5, height - 1.5)
        radius_x = rng.uniform(1.1, 2.4)
        radius_y = rng.uniform(1.0, 2.2)
        circle = (
            ((x - circle_x) / radius_x) ** 2
            + ((y - circle_y) / radius_y) ** 2
            <= 1.0
        )
        label[circle] = 1
        image[circle] += 0.9 - 0.05 * (
            ((x[circle] - circle_x) / radius_x) ** 2
            + ((y[circle] - circle_y) / radius_y) ** 2
        )

        left = int(rng.integers(1, max(2, width - 3)))
        top = int(rng.integers(1, max(2, height - 3)))
        rect_width = int(rng.integers(2, 4))
        rect_height = int(rng.integers(2, 4))
        rectangle = (
            (x >= left)
            & (x < min(width, left + rect_width))
            & (y >= top)
            & (y < min(height, top + rect_height))
        )
        label[rectangle] = 2
        image[rectangle] += 0.72

        images[index, 0] = np.clip(image, 0.0, 1.5)
        labels[index] = label
    return images.astype(np.float32), labels.astype(np.int16)


def _parameter_spec() -> dict[str, object]:
    channels = 1
    hidden = 6
    classes = 3
    shapes = {
        "encoder1.weight": [hidden, channels, 3, 3],
        "encoder1.bias": [hidden],
        "encoder2.weight": [hidden, hidden, 3, 3],
        "encoder2.bias": [hidden],
        "head.weight": [classes, hidden, 1, 1],
        "head.bias": [classes],
    }
    return {
        "format_version": 1,
        "name": "tiny-3class-medical-segmentation",
        "input": {
            "channels": channels,
            "height": 8,
            "width": 8,
            "num_classes": classes,
            "hidden_channels": hidden,
        },
        "parameter_storage": "float64 in memory; float32 on the wire",
        "parameter_order": list(PARAMETER_ORDER),
        "parameters": [
            {
                "name": name,
                "shape": shapes[name],
                "flat_element_count": int(np.prod(shapes[name])),
            }
            for name in PARAMETER_ORDER
        ],
    }


def _split_ranges(length: int) -> list[tuple[int, int]]:
    first = length // 3
    second = (2 * length) // 3
    boundaries = (0, first, second, length)
    return [
        (boundaries[index], boundaries[index + 1])
        for index in range(3)
    ]


def generate(
    output_dir: Path,
    *,
    seed: int,
    rounds: int,
    learning_rate: float,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    data_rng = np.random.default_rng(seed)
    model_rng = np.random.default_rng(seed + 1)

    train_images, train_labels = _render_split(data_rng, 24)
    validation_images, validation_labels = _render_split(data_rng, 12)
    parameters = initialize_parameters(
        input_channels=1,
        hidden_channels=6,
        num_classes=3,
        rng=model_rng,
    )

    model_spec = _parameter_spec()
    with (output_dir / "model_spec.json").open("w", encoding="utf-8") as handle:
        json.dump(model_spec, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    dataset_arrays = {
        "train_images": train_images,
        "train_labels": train_labels,
        "validation_images": validation_images,
        "validation_labels": validation_labels,
        "learning_rate": np.asarray(learning_rate, dtype=np.float64),
        "seed": np.asarray(seed, dtype=np.int64),
    }
    for name, values in parameters.items():
        dataset_arrays[f"initial::{name}"] = np.asarray(values, dtype=np.float64)
    np.savez_compressed(output_dir / "dataset.npz", **dataset_arrays)

    manifest_rounds: list[dict[str, object]] = []
    current = {
        name: np.asarray(values, dtype=np.float64).copy()
        for name, values in parameters.items()
    }
    print(f"initial validation loss: {validation_loss(current, validation_images, validation_labels):.8f}")
    for round_index in range(1, rounds + 1):
        _, gradients = loss_and_gradients(current, train_images, train_labels)
        wire_gradients = {
            name: np.asarray(gradients[name], dtype=np.float32)
            for name in PARAMETER_ORDER
        }
        shards: list[dict[str, object]] = []
        arrays: dict[str, np.ndarray] = {}
        round_file = f"gradients_round_{round_index:03d}.npz"
        for parameter in PARAMETER_ORDER:
            flat = wire_gradients[parameter].reshape(-1)
            expected_shape = list(wire_gradients[parameter].shape)
            for node_index, (start, end) in enumerate(_split_ranges(flat.size)):
                node_id = NODE_IDS[node_index]
                array_key = f"r{round_index:03d}__{node_id}__{parameter}"
                arrays[array_key] = flat[start:end].copy()
                shards.append(
                    {
                        "node_id": node_id,
                        "parameter": parameter,
                        "shape": expected_shape,
                        "start": start,
                        "end": end,
                        "array": array_key,
                    }
                )
        np.savez_compressed(output_dir / round_file, **arrays)
        manifest_rounds.append(
            {
                "round_index": round_index,
                "file": round_file,
                "shard_count": len(shards),
                "shards": shards,
            }
        )
        current = sgd_step(
            current,
            {
                name: np.asarray(values, dtype=np.float64)
                for name, values in wire_gradients.items()
            },
            learning_rate,
        )
        loss = validation_loss(current, validation_images, validation_labels)
        print(f"round {round_index}: validation loss {loss:.8f}")

    manifest = {
        "format_version": 1,
        "seed": seed,
        "uncompressed_float_bytes": 4,
        "parameter_order": list(PARAMETER_ORDER),
        "nodes": list(NODE_IDS),
        "rounds": manifest_rounds,
    }
    with (output_dir / "gradients_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate deterministic synthetic images, gradients, and shard manifest"
    )
    parser.add_argument("--output-dir", default="assets")
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--learning-rate", type=float, default=0.18)
    return parser.parse_args()


if __name__ == "__main__":
    arguments = parse_args()
    generate(
        Path(arguments.output_dir),
        seed=arguments.seed,
        rounds=arguments.rounds,
        learning_rate=arguments.learning_rate,
    )
