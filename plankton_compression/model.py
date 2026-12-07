from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Callable, TypeAlias

import numpy as np
import torch
import torch.nn as nn

from .config import ModelConfig, read_json, sha256_file, utc_now, write_json


ConvFactory: TypeAlias = Callable[..., nn.Module]
LinearFactory: TypeAlias = Callable[..., nn.Module]


class PlanktonCNN(nn.Module):
    def __init__(
        self,
        config: ModelConfig,
        conv_factory: ConvFactory = nn.Conv2d,
        linear_factory: LinearFactory = nn.Linear,
    ) -> None:
        super().__init__()
        config.validate()
        self.config = config
        c1, c2, c3 = config.channels
        self.features = nn.Sequential(
            conv_factory(config.in_channels, c1, 3, padding=1),
            nn.ReLU(),
            conv_factory(c1, c2, 3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            conv_factory(c2, c3, 3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
        )
        self.classifier = nn.Sequential(
            nn.Flatten(),
            linear_factory(config.flat_features, config.hidden_dim),
            nn.ReLU(),
            linear_factory(config.hidden_dim, config.num_classes),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.features(x)
        return self.classifier(x)


def build_model(
    config: ModelConfig,
    conv_factory: ConvFactory = nn.Conv2d,
    linear_factory: LinearFactory = nn.Linear,
) -> PlanktonCNN:
    return PlanktonCNN(config, conv_factory=conv_factory, linear_factory=linear_factory)


def state_dict_digest(state_dict: dict[str, torch.Tensor]) -> str:
    digest = hashlib.sha256()
    for name in sorted(state_dict):
        tensor = state_dict[name].detach().cpu().contiguous()
        digest.update(name.encode("utf-8"))
        digest.update(str(tuple(tensor.shape)).encode("utf-8"))
        digest.update(str(tensor.dtype).encode("utf-8"))
        digest.update(tensor.numpy().tobytes())
    return digest.hexdigest()


def make_model_id(prefix: str, state_dict: dict[str, torch.Tensor]) -> str:
    return f"{prefix}-{state_dict_digest(state_dict)[:10]}"


def preprocess_arrays(images: list[np.ndarray], input_size: int) -> torch.Tensor:
    prepared = []
    for image in images:
        array = np.asarray(image, dtype=np.float32) / 255.0
        if array.shape != (input_size, input_size):
            raise ValueError(
                f"image shape {array.shape} does not match model input "
                f"{(input_size, input_size)}"
            )
        prepared.append((array - 0.5) / 0.5)
    return torch.from_numpy(np.stack(prepared, axis=0)).unsqueeze(1)


def preprocess_array(image: np.ndarray, input_size: int) -> torch.Tensor:
    return preprocess_arrays([image], input_size)


def save_baseline_artifact(
    model: PlanktonCNN,
    path: str | Path,
    *,
    meta: dict[str, Any],
    model_id: str | None = None,
) -> dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    state_dict = {
        key: value.detach().cpu().clone() for key, value in model.state_dict().items()
    }
    model_id = model_id or make_model_id("baseline", state_dict)
    payload = {
        "format": "plankton-float-v1",
        "kind": "baseline",
        "model_id": model_id,
        "arch": model.config.to_dict(),
        "state_dict": state_dict,
        "meta": dict(meta),
        "created_at": utc_now(),
    }
    torch.save(payload, target)
    meta_document = {
        "artifact_path": str(target),
        "artifact_size_bytes": target.stat().st_size,
        "artifact_sha256": sha256_file(target),
        "format": payload["format"],
        "kind": payload["kind"],
        "model_id": model_id,
        "arch": payload["arch"],
        "meta": payload["meta"],
    }
    write_json(target.with_suffix(".json"), meta_document)
    return meta_document


def load_artifact(path: str | Path, *, map_location: str | torch.device = "cpu") -> dict[str, Any]:
    payload = torch.load(path, map_location=map_location, weights_only=False)
    if not isinstance(payload, dict) or "format" not in payload:
        raise ValueError(f"unrecognized model artifact: {path}")
    return payload


def model_from_baseline_payload(payload: dict[str, Any]) -> PlanktonCNN:
    config = ModelConfig.from_dict(payload["arch"])
    model = build_model(config)
    model.load_state_dict(payload["state_dict"])
    model.eval()
    return model


def sidecar_meta(path: str | Path) -> dict[str, Any]:
    return read_json(Path(path).with_suffix(".json"))
