from __future__ import annotations

from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from . import DEFAULT_TARGET_SIZE


def load_image_array(path: str | Path) -> np.ndarray:
    array = np.load(path, allow_pickle=False)
    if array.ndim != 3 or array.shape[0] != 3:
        raise ValueError(f"expected CHW image array at {path}, got shape {array.shape}")
    return array


def preprocess_image_array(
    array: np.ndarray,
    target_size: int = DEFAULT_TARGET_SIZE,
) -> torch.Tensor:
    """Deterministic letterbox resize and fixed normalization."""
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    image = torch.from_numpy(np.ascontiguousarray(array)).float().div_(255.0)
    image = image.unsqueeze(0)
    height, width = int(array.shape[1]), int(array.shape[2])
    scale = min(target_size / height, target_size / width)
    new_height = max(1, int(round(height * scale)))
    new_width = max(1, int(round(width * scale)))
    resized = F.interpolate(
        image,
        size=(new_height, new_width),
        mode="bilinear",
        align_corners=False,
    )
    canvas = torch.full(
        (1, 3, target_size, target_size),
        fill_value=0.5,
        dtype=torch.float32,
    )
    top = (target_size - new_height) // 2
    left = (target_size - new_width) // 2
    canvas[:, :, top : top + new_height, left : left + new_width] = resized
    canvas = (canvas - 0.5).div_(0.5)
    return canvas.squeeze(0).contiguous()


def preprocess_image_file(path: str | Path, target_size: int = DEFAULT_TARGET_SIZE) -> torch.Tensor:
    return preprocess_image_array(load_image_array(path), target_size)


def predict_probabilities(model: torch.nn.Module, image_path: str | Path, target_size: int) -> np.ndarray:
    image = preprocess_image_file(image_path, target_size).unsqueeze(0)
    with torch.inference_mode():
        logits = model(image)
        probabilities = torch.softmax(logits, dim=1).squeeze(0)
    return probabilities.detach().cpu().numpy().astype(np.float32, copy=True)
