from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import torch
from torch import nn

from .utils import sha256_file


class ParcelRouteCNN(nn.Module):
    """Small CPU CNN for synthetic parcel route images."""

    def __init__(
        self,
        n_classes: int = 6,
        channels: tuple[int, ...] = (48, 96, 192, 192),
    ) -> None:
        super().__init__()
        blocks: list[nn.Module] = []
        in_channels = 3
        for out_channels in channels:
            blocks.extend(
                [
                    nn.Conv2d(in_channels, out_channels, kernel_size=3, padding=1),
                    nn.ReLU(inplace=True),
                    nn.MaxPool2d(kernel_size=2),
                ]
            )
            in_channels = out_channels
        blocks.extend(
            [
                nn.AdaptiveAvgPool2d(output_size=1),
                nn.Flatten(),
                nn.Linear(in_channels, n_classes),
            ]
        )
        self.network = nn.Sequential(*blocks)

    def forward(self, images: torch.Tensor) -> torch.Tensor:
        return self.network(images)


def state_dict_fingerprint(state_dict: dict[str, torch.Tensor]) -> str:
    digest = hashlib.sha256()
    for key in sorted(state_dict):
        tensor = state_dict[key].detach().cpu().contiguous()
        digest.update(key.encode("utf-8"))
        digest.update(str(tuple(tensor.shape)).encode("utf-8"))
        digest.update(str(tensor.dtype).encode("utf-8"))
        digest.update(tensor.reshape(-1).numpy().tobytes())
    return digest.hexdigest()


def save_model_checkpoint(
    path: str | Path,
    model: ParcelRouteCNN,
    *,
    seed: int,
    train_accuracy: float,
    target_size: int,
) -> dict[str, Any]:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = {
        "format_version": "parcel-route-model/1",
        "model_name": "ParcelRouteCNN",
        "n_classes": model.network[-1].out_features,
        "channels": tuple(
            module.out_channels
            for module in model.modules()
            if isinstance(module, nn.Conv2d)
        ),
        "target_size": target_size,
        "seed": seed,
        "train_accuracy": train_accuracy,
        "state_dict": model.state_dict(),
    }
    torch.save(checkpoint, path)
    return {
        "model_file": path.name,
        "model_file_sha256": sha256_file(path),
        "state_dict_sha256": state_dict_fingerprint(model.state_dict()),
        "n_classes": checkpoint["n_classes"],
        "channels": list(checkpoint["channels"]),
        "target_size": target_size,
        "seed": seed,
        "train_accuracy": train_accuracy,
    }


def load_model_checkpoint(path: str | Path, threads: int = 1) -> tuple[ParcelRouteCNN, dict[str, Any]]:
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    model = ParcelRouteCNN(
        n_classes=int(checkpoint["n_classes"]),
        channels=tuple(int(value) for value in checkpoint["channels"]),
    )
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    torch.set_num_threads(max(1, int(threads)))
    return model, dict(checkpoint)
