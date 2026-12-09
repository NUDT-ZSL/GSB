from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.utils.data import DataLoader, TensorDataset

from . import DEFAULT_ROUTE_COUNT, DEFAULT_TARGET_SIZE
from . import DEFAULT_MODEL_FILE
from .data_generation import generate_batch
from .model import ParcelRouteCNN, save_model_checkpoint
from .preprocess import preprocess_image_file
from .sharding import build_parameter_shards
from .utils import read_json, write_json


def _load_preprocessed_dataset(manifest: dict[str, Any], root: Path, target_size: int):
    images = []
    labels = []
    for sample in manifest["samples"]:
        image_path = root / "data" / manifest["batch_id"] / sample["image"]
        images.append(preprocess_image_file(image_path, target_size))
        labels.append(int(sample["route_label"]))
    return torch.stack(images, dim=0), torch.tensor(labels, dtype=torch.long)


def train_model(
    root: Path,
    manifest: dict[str, Any],
    *,
    seed: int,
    epochs: int = 32,
    batch_size: int = 64,
    target_size: int = DEFAULT_TARGET_SIZE,
) -> tuple[ParcelRouteCNN, float]:
    torch.manual_seed(seed)
    np.random.seed(seed)
    torch.set_num_threads(min(8, max(1, os.cpu_count() or 1)))

    images, labels = _load_preprocessed_dataset(manifest, root, target_size)
    dataset = TensorDataset(images, labels)
    loader = DataLoader(dataset, batch_size=batch_size, shuffle=True, num_workers=0)
    model = ParcelRouteCNN(n_classes=int(manifest.get("route_count", DEFAULT_ROUTE_COUNT)))
    optimizer = torch.optim.Adam(model.parameters(), lr=2.0e-3)
    loss_function = torch.nn.CrossEntropyLoss()

    model.train()
    for epoch in range(epochs):
        epoch_loss = 0.0
        for batch_images, batch_labels in loader:
            optimizer.zero_grad(set_to_none=True)
            logits = model(batch_images)
            loss = loss_function(logits, batch_labels)
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.detach()) * len(batch_labels)
        model.eval()
        with torch.inference_mode():
            epoch_predictions = model(images).argmax(dim=1)
        accuracy = float((epoch_predictions == labels).float().mean())
        print(
            f"[prepare] epoch {epoch + 1}/{epochs} loss={epoch_loss / len(dataset):.6f} accuracy={accuracy:.6f}",
            flush=True,
        )
        if accuracy >= 0.999:
            break
        model.train()

    model.eval()
    with torch.inference_mode():
        predictions = model(images).argmax(dim=1)
    accuracy = float((predictions == labels).float().mean())
    if accuracy < 0.999:
        raise RuntimeError(f"synthetic route model accuracy too low: {accuracy:.4f}")
    return model, accuracy


def ensure_model_and_shards(
    root: str | Path,
    base_manifest: dict[str, Any],
    *,
    seed: int,
    target_size: int = DEFAULT_TARGET_SIZE,
) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    root = Path(root)
    model_dir = root / "models"
    model_path = model_dir / DEFAULT_MODEL_FILE
    meta_path = model_dir / "model_meta.json"

    if model_path.exists() and meta_path.exists():
        model_info = read_json(meta_path)
        print(f"[prepare] reuse calibrated model {model_path}", flush=True)
    else:
        model, accuracy = train_model(root, base_manifest, seed=seed, target_size=target_size)
        model_info = save_model_checkpoint(
            model_path,
            model,
            seed=seed,
            train_accuracy=accuracy,
            target_size=target_size,
        )
        write_json(meta_path, model_info)
        print(f"[prepare] model accuracy={accuracy:.6f}", flush=True)

    declarations = build_parameter_shards(root, model_path, shard_counts=(1, 2, 4, 8))
    write_json(root / "shard_declarations" / "shard_declarations.json", {str(key): value for key, value in declarations.items()})
    return model_info, declarations
