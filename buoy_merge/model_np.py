"""NumPy implementation of the tiny four-layer buoy language model.

The architecture mirrors the PyTorch reference in
``scripts/build_local_env.py``.  Keeping the inference path in NumPy makes the
merge/evaluation process cheap (well below the 384 MiB tier) and deterministic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Mapping

import numpy as np


@dataclass
class ModelConfig:
    vocab_size: int = 256
    hidden_size: int = 64
    num_hidden_layers: int = 4
    num_attention_heads: int = 4
    intermediate_size: int = 128
    max_position_embeddings: int = 128
    layer_norm_eps: float = 1e-5

    @classmethod
    def from_dict(cls, obj: Mapping) -> "ModelConfig":
        return cls(
            vocab_size=int(obj["vocab_size"]),
            hidden_size=int(obj["hidden_size"]),
            num_hidden_layers=int(obj["num_hidden_layers"]),
            num_attention_heads=int(obj["num_attention_heads"]),
            intermediate_size=int(obj["intermediate_size"]),
            max_position_embeddings=int(obj.get("max_position_embeddings", 128)),
            layer_norm_eps=float(obj.get("layer_norm_eps", 1e-5)),
        )

    def as_dict(self) -> dict:
        return {
            "model_type": "tiny_buoy_lm",
            "vocab_size": self.vocab_size,
            "hidden_size": self.hidden_size,
            "num_hidden_layers": self.num_hidden_layers,
            "num_attention_heads": self.num_attention_heads,
            "intermediate_size": self.intermediate_size,
            "max_position_embeddings": self.max_position_embeddings,
            "layer_norm_eps": self.layer_norm_eps,
        }


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))


def _silu(x: np.ndarray) -> np.ndarray:
    return x * _sigmoid(x)


def layer_norm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray, eps: float) -> np.ndarray:
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    return (x - mean) / np.sqrt(var + eps) * weight + bias


def _linear(x: np.ndarray, weight: np.ndarray, bias: np.ndarray) -> np.ndarray:
    return x @ weight.T + bias


class TinyBuoyModel:
    def __init__(self, config: ModelConfig, weights: Mapping[str, np.ndarray]):
        self.config = config
        self.weights = {k: np.asarray(v, dtype=np.float32) for k, v in weights.items()}
        self._validate()

    def _validate(self) -> None:
        c = self.config
        required = ["token_emb.weight", "pos_emb.weight", "ln_f.weight", "ln_f.bias"]
        for i in range(c.num_hidden_layers):
            for name in (
                "ln1.weight",
                "ln1.bias",
                "q_proj.weight",
                "q_proj.bias",
                "k_proj.weight",
                "k_proj.bias",
                "v_proj.weight",
                "v_proj.bias",
                "o_proj.weight",
                "o_proj.bias",
                "ln2.weight",
                "ln2.bias",
                "gate_proj.weight",
                "gate_proj.bias",
                "up_proj.weight",
                "up_proj.bias",
                "down_proj.weight",
                "down_proj.bias",
            ):
                required.append(f"blocks.{i}.{name}")
        for task in ("sea_state", "sensor", "repair"):
            required.extend([f"head.{task}.weight", f"head.{task}.bias"])
        missing = [key for key in required if key not in self.weights]
        if missing:
            raise KeyError(f"base weights missing keys: {missing[:8]}")

    def forward_hidden(self, input_ids: np.ndarray, attention_mask: np.ndarray | None = None) -> np.ndarray:
        c = self.config
        w = self.weights
        if attention_mask is None:
            attention_mask = (input_ids != 0).astype(np.float32)
        else:
            attention_mask = attention_mask.astype(np.float32)
        bsz, seq_len = input_ids.shape
        if seq_len > c.max_position_embeddings:
            input_ids = input_ids[:, : c.max_position_embeddings]
            attention_mask = attention_mask[:, : c.max_position_embeddings]
            seq_len = c.max_position_embeddings
        x = w["token_emb.weight"][input_ids] + w["pos_emb.weight"][:seq_len][None, :, :]
        n_heads = c.num_attention_heads
        head_dim = c.hidden_size // n_heads
        scale = 1.0 / math.sqrt(head_dim)
        mask = attention_mask[:, None, None, :]
        mask_bias = (1.0 - mask) * -1e9
        for i in range(c.num_hidden_layers):
            prefix = f"blocks.{i}."
            h = layer_norm(x, w[prefix + "ln1.weight"], w[prefix + "ln1.bias"], c.layer_norm_eps)
            q = _linear(h, w[prefix + "q_proj.weight"], w[prefix + "q_proj.bias"])
            k = _linear(h, w[prefix + "k_proj.weight"], w[prefix + "k_proj.bias"])
            v = _linear(h, w[prefix + "v_proj.weight"], w[prefix + "v_proj.bias"])
            q = q.reshape(bsz, seq_len, n_heads, head_dim).transpose(0, 2, 1, 3)
            k = k.reshape(bsz, seq_len, n_heads, head_dim).transpose(0, 2, 1, 3)
            v = v.reshape(bsz, seq_len, n_heads, head_dim).transpose(0, 2, 1, 3)
            scores = np.matmul(q, k.transpose(0, 1, 3, 2)) * scale + mask_bias
            scores = scores - scores.max(axis=-1, keepdims=True)
            probs = np.exp(scores)
            probs = probs / probs.sum(axis=-1, keepdims=True)
            attn = np.matmul(probs, v).transpose(0, 2, 1, 3).reshape(bsz, seq_len, c.hidden_size)
            x = x + _linear(attn, w[prefix + "o_proj.weight"], w[prefix + "o_proj.bias"])

            h = layer_norm(x, w[prefix + "ln2.weight"], w[prefix + "ln2.bias"], c.layer_norm_eps)
            gate = _silu(_linear(h, w[prefix + "gate_proj.weight"], w[prefix + "gate_proj.bias"]))
            up = _linear(h, w[prefix + "up_proj.weight"], w[prefix + "up_proj.bias"])
            x = x + _linear(gate * up, w[prefix + "down_proj.weight"], w[prefix + "down_proj.bias"])
        x = layer_norm(x, w["ln_f.weight"], w["ln_f.bias"], c.layer_norm_eps)
        denom = np.clip(attention_mask.sum(axis=1, keepdims=True), 1.0, None)
        pooled = (x * attention_mask[:, :, None]).sum(axis=1) / denom
        return pooled

    def logits(self, pooled: np.ndarray, task: str) -> np.ndarray:
        return _linear(
            pooled,
            self.weights[f"head.{task}.weight"],
            self.weights[f"head.{task}.bias"],
        )

    def predict_logits(
        self,
        input_ids: np.ndarray,
        task: str,
        attention_mask: np.ndarray | None = None,
        batch_size: int = 64,
    ) -> np.ndarray:
        outputs = []
        for start in range(0, input_ids.shape[0], batch_size):
            ids = input_ids[start : start + batch_size]
            mask = None if attention_mask is None else attention_mask[start : start + batch_size]
            pooled = self.forward_hidden(ids, mask)
            outputs.append(self.logits(pooled, task))
        return np.concatenate(outputs, axis=0)


def softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


def base_parameter_names(config: ModelConfig) -> list[str]:
    names = ["token_emb.weight", "pos_emb.weight", "ln_f.weight", "ln_f.bias"]
    for i in range(config.num_hidden_layers):
        for name in (
            "ln1.weight",
            "ln1.bias",
            "q_proj.weight",
            "q_proj.bias",
            "k_proj.weight",
            "k_proj.bias",
            "v_proj.weight",
            "v_proj.bias",
            "o_proj.weight",
            "o_proj.bias",
            "ln2.weight",
            "ln2.bias",
            "gate_proj.weight",
            "gate_proj.bias",
            "up_proj.weight",
            "up_proj.bias",
            "down_proj.weight",
            "down_proj.bias",
        ):
            names.append(f"blocks.{i}.{name}")
    for task in ("sea_state", "sensor", "repair"):
        names.extend([f"head.{task}.weight", f"head.{task}.bias"])
    return names


def base_shape_errors(
    config: ModelConfig,
    weights: Mapping[str, np.ndarray],
) -> list[str]:
    """Return human-readable shape violations against the declared base config."""

    expected: dict[str, tuple[int, ...]] = {
        "token_emb.weight": (config.vocab_size, config.hidden_size),
        "pos_emb.weight": (config.max_position_embeddings, config.hidden_size),
        "ln_f.weight": (config.hidden_size,),
        "ln_f.bias": (config.hidden_size,),
    }
    h = config.hidden_size
    inter = config.intermediate_size
    for i in range(config.num_hidden_layers):
        p = f"blocks.{i}."
        expected.update(
            {
                p + "ln1.weight": (h,),
                p + "ln1.bias": (h,),
                p + "q_proj.weight": (h, h),
                p + "q_proj.bias": (h,),
                p + "k_proj.weight": (h, h),
                p + "k_proj.bias": (h,),
                p + "v_proj.weight": (h, h),
                p + "v_proj.bias": (h,),
                p + "o_proj.weight": (h, h),
                p + "o_proj.bias": (h,),
                p + "ln2.weight": (h,),
                p + "ln2.bias": (h,),
                p + "gate_proj.weight": (inter, h),
                p + "gate_proj.bias": (inter,),
                p + "up_proj.weight": (inter, h),
                p + "up_proj.bias": (inter,),
                p + "down_proj.weight": (h, inter),
                p + "down_proj.bias": (h,),
            }
        )
    expected.update(
        {
            "head.sea_state.weight": (4, h),
            "head.sea_state.bias": (4,),
            "head.sensor.weight": (2, h),
            "head.sensor.bias": (2,),
            "head.repair.weight": (5, h),
            "head.repair.bias": (5,),
        }
    )
    errors = []
    for name, shape in expected.items():
        if name not in weights:
            errors.append(f"{name}: missing, expected {shape}")
        elif tuple(np.asarray(weights[name]).shape) != shape:
            errors.append(f"{name}: {tuple(np.asarray(weights[name]).shape)} != {shape}")
    return errors

