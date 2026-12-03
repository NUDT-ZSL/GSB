from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config
from .constants import SOURCE_CHANNEL_SLICES, SOURCE_IN_DIMS, SOURCE_ORDER


def normalize_rows(z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    norms = np.sqrt(np.sum(z * z, axis=1, keepdims=True))
    norms = np.maximum(norms, 1e-12)
    return z / norms, norms


def normalize_backward(d_normalized: np.ndarray, normalized: np.ndarray, norms: np.ndarray) -> np.ndarray:
    projection = np.sum(d_normalized * normalized, axis=1, keepdims=True)
    return (d_normalized - normalized * projection) / norms


def dense_forward(x: np.ndarray, weight: np.ndarray, bias: np.ndarray) -> tuple[np.ndarray, tuple]:
    return x @ weight + bias, (x, weight)


def dense_backward(
    dout: np.ndarray, cache: tuple[np.ndarray, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x, weight = cache
    dx = dout @ weight.T
    d_weight = x.T @ dout
    d_bias = dout.sum(axis=0)
    return dx, d_weight, d_bias


def relu_forward(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mask = x > 0.0
    return x * mask, mask


def relu_backward(dout: np.ndarray, mask: np.ndarray) -> np.ndarray:
    return dout * mask


def conv1d_forward(
    x: np.ndarray, weight: np.ndarray, bias: np.ndarray
) -> tuple[np.ndarray, dict[str, Any]]:
    kernel = int(weight.shape[-1])
    pad = kernel // 2
    x_padded = np.pad(x, ((0, 0), (0, 0), (pad, pad)), mode="constant")
    windows = np.lib.stride_tricks.sliding_window_view(x_padded, kernel, axis=2)
    output = np.einsum("nclk,ock->nol", windows, weight, optimize=True) + bias[None, :, None]
    cache = {"x_padded": x_padded, "windows": windows, "weight": weight, "pad": pad}
    return output, cache


def conv1d_backward(
    dout: np.ndarray, cache: dict[str, Any]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    windows = cache["windows"]
    weight = cache["weight"]
    pad = int(cache["pad"])
    kernel = int(weight.shape[-1])
    length = dout.shape[2]

    d_weight = np.einsum("nol,nclk->ock", dout, windows, optimize=True)
    d_bias = dout.sum(axis=(0, 2))
    d_windows = np.einsum("nol,ock->nclk", dout, weight, optimize=True)

    d_x_padded = np.zeros_like(cache["x_padded"])
    for kernel_index in range(kernel):
        d_x_padded[:, :, kernel_index : kernel_index + length] += d_windows[:, :, :, kernel_index]
    d_x = d_x_padded[:, :, pad : pad + length]
    return d_x, d_weight, d_bias


def initialize_parameters(cfg: Config, rng: np.random.Generator) -> dict[str, np.ndarray]:
    params: dict[str, np.ndarray] = {}
    c1, c2 = cfg.branch_conv_channels
    kernel = cfg.conv_kernel

    for source in SOURCE_ORDER:
        in_dim = SOURCE_IN_DIMS[source]
        params[f"enc_{source}_conv1_w"] = rng.normal(
            0.0, np.sqrt(2.0 / (in_dim * kernel)), size=(c1, in_dim, kernel)
        )
        params[f"enc_{source}_conv1_b"] = np.zeros(c1, dtype=float)
        params[f"enc_{source}_conv2_w"] = rng.normal(
            0.0, np.sqrt(2.0 / (c1 * kernel)), size=(c2, c1, kernel)
        )
        params[f"enc_{source}_conv2_b"] = np.zeros(c2, dtype=float)
        params[f"enc_{source}_fc_w"] = rng.normal(
            0.0, np.sqrt(2.0 / c2), size=(c2, cfg.branch_dim)
        )
        params[f"enc_{source}_fc_b"] = np.zeros(cfg.branch_dim, dtype=float)

    fusion_in = 3 * cfg.branch_dim
    params["fusion_w"] = rng.normal(0.0, np.sqrt(2.0 / fusion_in), size=(fusion_in, cfg.fusion_dim))
    params["fusion_b"] = np.zeros(cfg.fusion_dim, dtype=float)
    params["proj1_w"] = rng.normal(
        0.0, np.sqrt(2.0 / cfg.fusion_dim), size=(cfg.fusion_dim, cfg.projection_hidden)
    )
    params["proj1_b"] = np.zeros(cfg.projection_hidden, dtype=float)
    params["proj2_w"] = rng.normal(
        0.0, np.sqrt(2.0 / cfg.projection_hidden), size=(cfg.projection_hidden, cfg.embedding_dim)
    )
    params["proj2_b"] = np.zeros(cfg.embedding_dim, dtype=float)
    return params


def forward_encoder(
    params: dict[str, np.ndarray], x: np.ndarray, cfg: Config
) -> tuple[np.ndarray, dict[str, Any]]:
    branch_outputs: list[np.ndarray] = []
    branch_caches: list[dict[str, Any]] = []
    sequence_length = int(x.shape[2])

    for source in SOURCE_ORDER:
        channel_start, channel_end = SOURCE_CHANNEL_SLICES[source]
        source_x = x[:, channel_start:channel_end, :]

        conv1_out, conv1_cache = conv1d_forward(
            source_x, params[f"enc_{source}_conv1_w"], params[f"enc_{source}_conv1_b"]
        )
        relu1_out, relu1_mask = relu_forward(conv1_out)

        conv2_out, conv2_cache = conv1d_forward(
            relu1_out, params[f"enc_{source}_conv2_w"], params[f"enc_{source}_conv2_b"]
        )
        relu2_out, relu2_mask = relu_forward(conv2_out)

        pooled = relu2_out.mean(axis=2)
        fc_out, fc_cache = dense_forward(
            pooled, params[f"enc_{source}_fc_w"], params[f"enc_{source}_fc_b"]
        )
        branch_out, fc_mask = relu_forward(fc_out)
        branch_outputs.append(branch_out)
        branch_caches.append(
            {
                "conv1_cache": conv1_cache,
                "relu1_mask": relu1_mask,
                "conv2_cache": conv2_cache,
                "relu2_mask": relu2_mask,
                "fc_cache": fc_cache,
                "fc_mask": fc_mask,
            }
        )

    fused_input = np.concatenate(branch_outputs, axis=1)
    fused_out, fusion_cache = dense_forward(
        fused_input, params["fusion_w"], params["fusion_b"]
    )
    fused_relu, fusion_mask = relu_forward(fused_out)

    proj1_out, proj1_cache = dense_forward(
        fused_relu, params["proj1_w"], params["proj1_b"]
    )
    proj1_relu, proj1_mask = relu_forward(proj1_out)

    z_raw, proj2_cache = dense_forward(
        proj1_relu, params["proj2_w"], params["proj2_b"]
    )
    embedding, norms = normalize_rows(z_raw)

    cache = {
        "branch_caches": branch_caches,
        "fusion_cache": fusion_cache,
        "fusion_mask": fusion_mask,
        "proj1_cache": proj1_cache,
        "proj1_mask": proj1_mask,
        "proj2_cache": proj2_cache,
        "z_raw": z_raw,
        "embedding": embedding,
        "norms": norms,
        "sequence_length": sequence_length,
    }
    return embedding, cache


def encode(
    params: dict[str, np.ndarray], x: np.ndarray, cfg: Config, batch_size: int = 128
) -> np.ndarray:
    outputs: list[np.ndarray] = []
    for start in range(0, x.shape[0], batch_size):
        embedding, _ = forward_encoder(params, x[start : start + batch_size], cfg)
        outputs.append(embedding)
    return np.concatenate(outputs, axis=0)


def backward_encoder(
    params: dict[str, np.ndarray], cache: dict[str, Any], d_embedding: np.ndarray
) -> dict[str, np.ndarray]:
    grads = {key: np.zeros_like(value) for key, value in params.items()}

    d_z_raw = normalize_backward(d_embedding, cache["embedding"], cache["norms"])

    d_proj1_relu, d_proj2_w, d_proj2_b = dense_backward(d_z_raw, cache["proj2_cache"])
    grads["proj2_w"] = d_proj2_w
    grads["proj2_b"] = d_proj2_b

    d_proj1_out = relu_backward(d_proj1_relu, cache["proj1_mask"])
    d_fused_relu, d_proj1_w, d_proj1_b = dense_backward(d_proj1_out, cache["proj1_cache"])
    grads["proj1_w"] = d_proj1_w
    grads["proj1_b"] = d_proj1_b

    d_fused_out = relu_backward(d_fused_relu, cache["fusion_mask"])
    d_concat, d_fusion_w, d_fusion_b = dense_backward(d_fused_out, cache["fusion_cache"])
    grads["fusion_w"] = d_fusion_w
    grads["fusion_b"] = d_fusion_b

    branch_width = cache["branch_caches"][0]["fc_cache"][1].shape[1]
    for branch_index, source in enumerate(SOURCE_ORDER):
        branch_start = branch_index * branch_width
        d_branch_out = d_concat[:, branch_start : branch_start + branch_width]
        branch_cache = cache["branch_caches"][branch_index]

        d_fc_out = relu_backward(d_branch_out, branch_cache["fc_mask"])
        d_pooled, d_fc_w, d_fc_b = dense_backward(d_fc_out, branch_cache["fc_cache"])
        grads[f"enc_{source}_fc_w"] = d_fc_w
        grads[f"enc_{source}_fc_b"] = d_fc_b

        d_relu2_out = d_pooled[:, :, None] / float(cache["sequence_length"])
        d_conv2_out = relu_backward(d_relu2_out, branch_cache["relu2_mask"])
        d_relu1_out, d_conv2_w, d_conv2_b = conv1d_backward(
            d_conv2_out, branch_cache["conv2_cache"]
        )
        grads[f"enc_{source}_conv2_w"] = d_conv2_w
        grads[f"enc_{source}_conv2_b"] = d_conv2_b

        d_conv1_out = relu_backward(d_relu1_out, branch_cache["relu1_mask"])
        _, d_conv1_w, d_conv1_b = conv1d_backward(
            d_conv1_out, branch_cache["conv1_cache"]
        )
        grads[f"enc_{source}_conv1_w"] = d_conv1_w
        grads[f"enc_{source}_conv1_b"] = d_conv1_b

    return grads


def clip_gradients(grads: dict[str, np.ndarray], max_norm: float) -> float:
    total_squared = sum(float(np.sum(gradient * gradient)) for gradient in grads.values())
    total_norm = float(np.sqrt(total_squared))
    if total_norm > max_norm and total_norm > 0:
        scale = max_norm / total_norm
        for key in grads:
            grads[key] *= scale
    return total_norm


class AdamOptimizer:
    def __init__(self, params: dict[str, np.ndarray], cfg: Config) -> None:
        self.cfg = cfg
        self.step_count = 0
        self.moment = {key: np.zeros_like(value) for key, value in params.items()}
        self.variance = {key: np.zeros_like(value) for key, value in params.items()}

    def step(self, params: dict[str, np.ndarray], grads: dict[str, np.ndarray]) -> None:
        self.step_count += 1
        beta1 = self.cfg.adam_beta1
        beta2 = self.cfg.adam_beta2
        bias_correction1 = 1.0 - beta1**self.step_count
        bias_correction2 = 1.0 - beta2**self.step_count
        for key, parameter in params.items():
            gradient = grads[key]
            self.moment[key] = beta1 * self.moment[key] + (1.0 - beta1) * gradient
            self.variance[key] = beta2 * self.variance[key] + (1.0 - beta2) * gradient * gradient
            m_hat = self.moment[key] / bias_correction1
            v_hat = self.variance[key] / bias_correction2
            parameter -= self.cfg.learning_rate * m_hat / (np.sqrt(v_hat) + self.cfg.adam_epsilon)

    def state_dict(self) -> dict[str, Any]:
        return {"step_count": self.step_count, "moment": self.moment, "variance": self.variance}

    def load_state_dict(self, state: dict[str, Any]) -> None:
        self.step_count = int(state["step_count"])
        for key, value in state["moment"].items():
            self.moment[key] = np.array(value, copy=True)
        for key, value in state["variance"].items():
            self.variance[key] = np.array(value, copy=True)
