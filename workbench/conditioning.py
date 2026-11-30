"""Fuse text, reference images and style constraints into one tensor."""

from __future__ import annotations

import hashlib
import re
from typing import Any

import numpy as np
from PIL import Image

from .settings import canonical_json


TOKEN_PATTERN = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")


def normalize_weights(raw_weights: dict[str, Any]) -> tuple[dict[str, float], dict[str, float]]:
    keys = ("text", "reference", "style")
    sanitized = {
        key: max(0.0, float(raw_weights.get(key, 0.0))) for key in keys
    }
    total = sum(sanitized.values())
    if total <= 0:
        raise ValueError("condition weights must contain a positive value")
    normalized = {key: sanitized[key] / total for key in keys}
    return sanitized, normalized


def _token_vector(token: str, dimension: int, salt: str) -> np.ndarray:
    digest = hashlib.sha256(f"{salt}:{token}".encode("utf-8")).digest()
    rng = np.random.RandomState(int.from_bytes(digest[:4], "little"))
    vector = rng.normal(0.0, 1.0, dimension)
    vector /= max(float(np.linalg.norm(vector)), 1e-9)
    return vector


def _l2_normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        vector = vector.copy()
        vector[0] = 1.0
        norm = 1.0
    return vector / norm


def _structured_text_embedding(
    shot: dict[str, Any],
    dimension: int,
    config_version: str,
) -> tuple[np.ndarray, list[str]]:
    tokens = [
        f"景别:{shot.get('sizes') or '未定'}",
        f"角色:{shot.get('character') or '缺省主体'}",
        f"情绪:{shot.get('emotion') or '未定'}",
        f"场景:{shot.get('location') or '未定'}",
    ]
    action_tokens = TOKEN_PATTERN.findall(shot.get("action") or "")
    tokens.extend(f"动作:{token}" for token in action_tokens)
    vector = np.zeros(dimension, dtype=np.float64)
    for index, token in enumerate(tokens):
        weight = 1.0 if index < 4 else 0.55
        vector += weight * _token_vector(token, dimension, f"{config_version}:text")
    vector = _l2_normalize(vector)
    return vector, tokens


def _image_embedding(
    image: Image.Image,
    dimension: int,
    salt: str,
    center_region: tuple[float, float, float, float] | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    rgb = np.asarray(image.convert("RGB"), dtype=np.float64) / 255.0
    if center_region:
        height, width = rgb.shape[:2]
        left = int(center_region[0] * width)
        top = int(center_region[1] * height)
        right = int((center_region[0] + center_region[2]) * width)
        bottom = int((center_region[1] + center_region[3]) * height)
        rgb = rgb[top:bottom, left:right]
    downsample = np.asarray(
        Image.fromarray((rgb * 255).astype(np.uint8)).resize(
            (8, 8), resample=Image.Resampling.BICUBIC
        ),
        dtype=np.float64,
    ) / 255.0
    features = downsample.reshape(-1)
    features = (features - features.mean()) / max(float(features.std()), 1e-9)
    projection_rng = np.random.RandomState(
        int(hashlib.sha256(salt.encode("utf-8")).hexdigest()[:8], 16)
    )
    projection = projection_rng.normal(
        0.0, 1.0 / np.sqrt(features.size), (features.size, dimension)
    )
    vector = _l2_normalize(features @ projection)
    metadata = {
        "mean_rgb": [round(float(value), 6) for value in downsample.reshape(-1, 3).mean(axis=0)],
        "std": round(float(features.std()), 6),
    }
    return vector, metadata


def _style_embedding(
    style_reference: Image.Image,
    style_config: dict[str, Any],
    dimension: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    target_rgb = np.asarray(style_config["target_rgb"], dtype=np.float64) / 255.0
    target_hue = float(style_config["target_hue_deg"])
    hue_radians = np.deg2rad(target_hue)
    luminance_low, luminance_high = style_config["luminance_range"]
    scalars = np.asarray(
        [
            target_rgb[0],
            target_rgb[1],
            target_rgb[2],
            luminance_low,
            luminance_high,
            float(style_config["grain_intensity"]),
            float(np.sin(hue_radians)),
            float(np.cos(hue_radians)),
            float(style_config["hue_tolerance_deg"]) / 180.0,
            (luminance_high - luminance_low),
            float(style_config["projection_strength"]),
            1.0,
        ],
        dtype=np.float64,
    )
    style_pixels = np.asarray(
        style_reference.convert("RGB").resize(
            (4, 4), resample=Image.Resampling.BICUBIC
        ),
        dtype=np.float64,
    ).reshape(-1) / 255.0
    combined = np.concatenate([scalars, style_pixels])
    projection_rng = np.random.RandomState(
        int(hashlib.sha256(
            f"style:{canonical_json(style_config)}".encode("utf-8")
        ).hexdigest()[:8], 16)
    )
    projection = projection_rng.normal(
        0.0, 1.0 / np.sqrt(combined.size), (combined.size, dimension)
    )
    vector = _l2_normalize(combined @ projection)
    return vector, {
        "target_rgb": style_config["target_rgb"],
        "target_hue_deg": target_hue,
        "luminance_range": style_config["luminance_range"],
        "grain_intensity": style_config["grain_intensity"],
        "reference_mean_rgb": [
            round(float(value), 6)
            for value in np.asarray(style_reference.convert("RGB")).reshape(-1, 3).mean(axis=0)
        ],
    }


def build_condition_tensor(
    shot: dict[str, Any],
    reference_image: Image.Image,
    style_reference: Image.Image,
    config: dict[str, Any],
) -> dict[str, Any]:
    raw_weights, weights = normalize_weights(config["weights"])
    dimension = int(config.get("condition_dim", 32))
    version = str(config["version"])
    text_vector, text_tokens = _structured_text_embedding(
        shot, dimension, version
    )
    reference_vector, reference_metadata = _image_embedding(
        reference_image,
        dimension,
        f"{version}:reference:{reference_image.size}",
        center_region=(0.25, 0.18, 0.50, 0.64),
    )
    style_vector, style_metadata = _style_embedding(
        style_reference, config["style"], dimension
    )
    tensor = np.stack(
        [
            weights["text"] * text_vector,
            weights["reference"] * reference_vector,
            weights["style"] * style_vector,
        ]
    )
    tensor_rounded = np.round(tensor, 8)
    digest_payload = canonical_json(tensor_rounded.tolist())
    tensor_sha256 = hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()
    vector = tensor_rounded.reshape(-1)
    vector_digest = hashlib.sha256(
        canonical_json(np.round(vector, 8).tolist()).encode("utf-8")
    ).hexdigest()
    return {
        "shape": [3, dimension],
        "tensor": tensor_rounded.tolist(),
        "condition_vector": np.round(vector, 8).tolist(),
        "tensor_sha256": tensor_sha256,
        "vector_sha256": vector_digest,
        "l2_norm": round(float(np.linalg.norm(tensor)), 8),
        "weights_raw": raw_weights,
        "weights_normalized": {
            key: round(value, 8) for key, value in weights.items()
        },
        "block_norms": {
            "text": round(float(np.linalg.norm(tensor[0])), 8),
            "reference": round(float(np.linalg.norm(tensor[1])), 8),
            "style": round(float(np.linalg.norm(tensor[2])), 8),
        },
        "text_tokens": text_tokens,
        "reference_embedding": reference_metadata,
        "style_embedding": style_metadata,
    }


def condition_summary(condition: dict[str, Any]) -> dict[str, Any]:
    return {
        key: condition[key]
        for key in (
            "shape",
            "tensor_sha256",
            "vector_sha256",
            "l2_norm",
            "weights_raw",
            "weights_normalized",
            "block_norms",
            "tensor",
            "condition_vector",
        )
    }
