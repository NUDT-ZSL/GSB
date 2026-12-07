from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn

from .config import ModelConfig, canonical_json, sha256_file, utc_now, write_json
from .model import PlanktonCNN, build_model, load_artifact


INT8_MIN = -127
INT8_MAX = 127


class FakeQuantConv2d(nn.Conv2d):
    """Conv2d with straight-through per-output-channel weight quantization."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        weight = fake_quantize_per_channel(self.weight)
        return nn.functional.conv2d(
            x,
            weight,
            self.bias,
            self.stride,
            self.padding,
            self.dilation,
            self.groups,
        )


class FakeQuantLinear(nn.Linear):
    """Linear layer with straight-through per-output-channel quantization."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        weight = fake_quantize_per_channel(self.weight)
        return nn.functional.linear(x, weight, self.bias)


def per_channel_scale(weight: torch.Tensor) -> torch.Tensor:
    if weight.ndim < 2:
        raise ValueError("quantized layers must have at least two dimensions")
    flat = weight.detach().reshape(weight.shape[0], -1).float()
    max_abs = flat.abs().amax(dim=1)
    scale = (max_abs / float(INT8_MAX)).clamp_min(1e-8)
    return scale


def quantize_per_channel(weight: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    scale = per_channel_scale(weight)
    flat = weight.detach().reshape(weight.shape[0], -1).float()
    quantized = torch.clamp(torch.round(flat / scale[:, None]), INT8_MIN, INT8_MAX)
    return quantized.to(torch.int8).reshape(weight.shape), scale


def dequantize_per_channel(
    quantized: torch.Tensor, scale: torch.Tensor
) -> torch.Tensor:
    shape = [scale.shape[0]] + [1] * (quantized.ndim - 1)
    return quantized.float() * scale.reshape(shape)


def fake_quantize_per_channel(weight: torch.Tensor) -> torch.Tensor:
    scale = per_channel_scale(weight)
    flat = weight.reshape(weight.shape[0], -1)
    quantized = torch.clamp(torch.round(flat / scale[:, None]), INT8_MIN, INT8_MAX)
    dequantized = (quantized * scale[:, None]).reshape(weight.shape)
    return weight + (dequantized - weight).detach()


def build_fake_quant_model(config: ModelConfig) -> PlanktonCNN:
    return build_model(
        config,
        conv_factory=FakeQuantConv2d,
        linear_factory=FakeQuantLinear,
    )


def quantize_model_weights(
    model: nn.Module,
    *,
    model_id_prefix: str,
    source_model_id: str,
    meta: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(model, PlanktonCNN):
        raise TypeError("expected a PlanktonCNN")
    layers: dict[str, dict[str, Any]] = {}
    summaries: list[dict[str, Any]] = []
    for name, module in model.named_modules():
        if not isinstance(module, (nn.Conv2d, nn.Linear)):
            continue
        quantized, scale = quantize_per_channel(module.weight)
        dequantized = dequantize_per_channel(quantized, scale)
        bias = None
        if module.bias is not None:
            bias = module.bias.detach().float().cpu().clone()
        layers[name] = {
            "weight_int8": quantized.cpu(),
            "weight_scale": scale.cpu(),
            "bias": bias,
            "qscheme": "per_channel_symmetric",
            "axis": 0,
            "shape": list(module.weight.shape),
        }
        summaries.append(
            {
                "name": name,
                "kind": type(module).__name__.replace("FakeQuant", ""),
                "shape": list(module.weight.shape),
                "weight_float_bytes": int(module.weight.numel() * 4),
                "weight_int8_bytes": int(module.weight.numel()),
                "scale_count": int(scale.numel()),
                "scale_bytes": int(scale.numel() * 4),
                "bias_bytes": int(module.bias.numel() * 4) if module.bias is not None else 0,
                "weight_abs_mean_before": float(module.weight.detach().abs().mean()),
                "weight_abs_mean_after": float(dequantized.abs().mean()),
            }
        )

    digest = hashlib.sha256()
    digest.update(canonical_json(model.config.to_dict()).encode("utf-8"))
    for name in sorted(layers):
        digest.update(name.encode("utf-8"))
        digest.update(layers[name]["weight_int8"].numpy().tobytes())
        digest.update(layers[name]["weight_scale"].numpy().tobytes())
        bias = layers[name]["bias"]
        if bias is not None:
            digest.update(bias.numpy().tobytes())
    model_id = f"{model_id_prefix}-{digest.hexdigest()[:10]}"

    payload = {
        "format": "plankton-int8-v1",
        "kind": "quantized",
        "model_id": model_id,
        "source_model_id": source_model_id,
        "arch": model.config.to_dict(),
        "layers": layers,
        "quantization": {
            "method": "post_training_dynamic_weight_quantization",
            "weight_storage": "int8",
            "weight_granularity": "per_output_channel",
            "qscheme": "symmetric",
            "qmin": INT8_MIN,
            "qmax": INT8_MAX,
            "activation_path": "float32_after_scale_dequantization",
            "bias_storage": "float32",
        },
        "meta": dict(meta),
        "created_at": utc_now(),
    }
    payload["_summaries"] = summaries
    return payload


def dequantized_state_dict(payload: dict[str, Any]) -> dict[str, torch.Tensor]:
    state: dict[str, torch.Tensor] = {}
    for name, layer in payload["layers"].items():
        state[f"{name}.weight"] = dequantize_per_channel(
            layer["weight_int8"], layer["weight_scale"]
        )
        if layer.get("bias") is not None:
            state[f"{name}.bias"] = layer["bias"].float().clone()
    return state


def save_quantized_artifact(payload: dict[str, Any], path: str | Path) -> dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    summaries = payload.pop("_summaries", [])
    torch.save(payload, target)
    document = {
        "artifact_path": str(target),
        "artifact_size_bytes": target.stat().st_size,
        "artifact_sha256": sha256_file(target),
        "format": payload["format"],
        "kind": payload["kind"],
        "model_id": payload["model_id"],
        "source_model_id": payload.get("source_model_id"),
        "arch": payload["arch"],
        "quantization": payload["quantization"],
        "layers": summaries,
        "meta": payload["meta"],
    }
    write_json(target.with_suffix(".json"), document)
    return document


def load_quantized_payload(path: str | Path) -> dict[str, Any]:
    payload = load_artifact(path)
    if payload.get("format") != "plankton-int8-v1":
        raise ValueError(f"not an int8 quantized artifact: {path}")
    return payload


def load_quantized_float_model(
    path: str | Path,
) -> tuple[PlanktonCNN, dict[str, Any]]:
    payload = load_quantized_payload(path)
    config = ModelConfig.from_dict(payload["arch"])
    model = build_model(config)
    model.load_state_dict(dequantized_state_dict(payload), strict=True)
    model.eval()
    return model, payload


def quantized_storage_summary(payload: dict[str, Any]) -> dict[str, Any]:
    layers = payload["layers"]
    weight_bytes = sum(layer["weight_int8"].numel() for layer in layers.values())
    scale_bytes = sum(layer["weight_scale"].numel() * 4 for layer in layers.values())
    bias_bytes = sum(
        (layer["bias"].numel() * 4 if layer.get("bias") is not None else 0)
        for layer in layers.values()
    )
    return {
        "layers": len(layers),
        "int8_weight_bytes": int(weight_bytes),
        "scale_bytes": int(scale_bytes),
        "bias_bytes": int(bias_bytes),
        "total_parameter_storage_bytes": int(weight_bytes + scale_bytes + bias_bytes),
    }
