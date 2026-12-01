from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class ModelParams:
    w1: np.ndarray
    b1: np.ndarray
    w2: np.ndarray
    b2: np.ndarray

    def copy(self) -> "ModelParams":
        return ModelParams(
            w1=self.w1.copy(),
            b1=self.b1.copy(),
            w2=self.w2.copy(),
            b2=self.b2.copy(),
        )

    @property
    def num_classes(self) -> int:
        return int(self.w2.shape[0])


@dataclass
class FeatureScaler:
    mean: np.ndarray
    std: np.ndarray

    def transform(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean[None, :]) / self.std[None, :]


@dataclass
class AdamState:
    m_w1: np.ndarray
    v_w1: np.ndarray
    m_b1: np.ndarray
    v_b1: np.ndarray
    m_w2: np.ndarray
    v_w2: np.ndarray
    m_b2: np.ndarray
    v_b2: np.ndarray
    step: int = 0

    @classmethod
    def zeros_like(cls, params: ModelParams) -> "AdamState":
        return cls(
            m_w1=np.zeros_like(params.w1),
            v_w1=np.zeros_like(params.w1),
            m_b1=np.zeros_like(params.b1),
            v_b1=np.zeros_like(params.b1),
            m_w2=np.zeros_like(params.w2),
            v_w2=np.zeros_like(params.w2),
            m_b2=np.zeros_like(params.b2),
            v_b2=np.zeros_like(params.b2),
        )


def fit_scaler(x: np.ndarray) -> FeatureScaler:
    mean = np.mean(x, axis=0)
    std = np.std(x, axis=0)
    std = np.where(std < 1e-8, 1.0, std)
    return FeatureScaler(mean=mean, std=std)


def init_params(rng: np.random.Generator, input_dim: int, hidden_dim: int, num_classes: int) -> ModelParams:
    w1 = rng.normal(0.0, np.sqrt(2.0 / input_dim), size=(hidden_dim, input_dim))
    b1 = np.zeros(hidden_dim, dtype=np.float64)
    w2 = rng.normal(0.0, np.sqrt(2.0 / hidden_dim), size=(num_classes, hidden_dim))
    b2 = np.zeros(num_classes, dtype=np.float64)
    return ModelParams(w1=w1, b1=b1, w2=w2, b2=b2)


def forward(params: ModelParams, x: np.ndarray) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    z1 = x @ params.w1.T + params.b1[None, :]
    h1 = np.maximum(z1, 0.0)
    logits = h1 @ params.w2.T + params.b2[None, :]
    return logits, {"x": x, "z1": z1, "h1": h1, "logits": logits}


def log_softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    scaled = logits / temperature
    shifted = scaled - np.max(scaled, axis=1, keepdims=True)
    return shifted - np.log(np.sum(np.exp(shifted), axis=1, keepdims=True))


def softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    return np.exp(log_softmax(logits, temperature))


def predict(params: ModelParams, x: np.ndarray) -> np.ndarray:
    logits, _ = forward(params, x)
    return np.argmax(logits, axis=1)


def accuracy(params: ModelParams, x: np.ndarray, labels: np.ndarray) -> float:
    return float(np.mean(predict(params, x) == labels))


def _backprop_from_logits(
    cache: dict[str, np.ndarray],
    params: ModelParams,
    dlogits: np.ndarray,
) -> ModelParams:
    x = cache["x"]
    z1 = cache["z1"]
    h1 = cache["h1"]
    dw2 = dlogits.T @ h1
    db2 = np.sum(dlogits, axis=0)
    dh1 = dlogits @ params.w2
    dz1 = dh1 * (z1 > 0.0)
    dw1 = dz1.T @ x
    db1 = np.sum(dz1, axis=0)
    return ModelParams(w1=dw1, b1=db1, w2=dw2, b2=db2)


def hard_cross_entropy(
    params: ModelParams,
    x: np.ndarray,
    labels: np.ndarray,
) -> tuple[float, ModelParams]:
    logits, cache = forward(params, x)
    log_probs = log_softmax(logits, 1.0)
    batch = x.shape[0]
    loss = float(-np.mean(log_probs[np.arange(batch), labels]))
    probs = np.exp(log_probs)
    dlogits = probs
    dlogits[np.arange(batch), labels] -= 1.0
    dlogits /= batch
    return loss, _backprop_from_logits(cache, params, dlogits)


def distillation_loss(
    params: ModelParams,
    x: np.ndarray,
    teacher_old_probs: np.ndarray,
    temperature: float,
) -> tuple[float, ModelParams]:
    logits, cache = forward(params, x)
    batch = x.shape[0]
    num_classes = params.num_classes
    old_classes = teacher_old_probs.shape[1]
    targets = np.zeros((batch, num_classes), dtype=np.float64)
    targets[:, :old_classes] = teacher_old_probs
    student_log_probs = log_softmax(logits, temperature)
    loss = float(-np.sum(targets * student_log_probs) / batch)
    student_probs = np.exp(student_log_probs)
    dlogits = (student_probs - targets) / temperature
    dlogits *= temperature * temperature
    dlogits /= batch
    return loss, _backprop_from_logits(cache, params, dlogits)


def teacher_soft_labels(old_params: ModelParams, x: np.ndarray, temperature: float) -> np.ndarray:
    logits, _ = forward(old_params, x)
    return softmax(logits, temperature)


def expand_to_total_classes(old_params: ModelParams, total_classes: int) -> ModelParams:
    old_classes = old_params.num_classes
    if total_classes < old_classes:
        raise ValueError("total_classes must not be smaller than old model classes")
    w2 = np.zeros((total_classes, old_params.w2.shape[1]), dtype=np.float64)
    b2 = np.zeros(total_classes, dtype=np.float64)
    w2[:old_classes] = old_params.w2
    b2[:old_classes] = old_params.b2
    return ModelParams(w1=old_params.w1.copy(), b1=old_params.b1.copy(), w2=w2, b2=b2)


def flatten_params(params: ModelParams) -> np.ndarray:
    return np.concatenate(
        [
            params.w1.ravel(),
            params.b1.ravel(),
            params.w2.ravel(),
            params.b2.ravel(),
        ]
    )


def unflatten_params(template: ModelParams, flat: np.ndarray) -> ModelParams:
    offset = 0
    w1_size = template.w1.size
    b1_size = template.b1.size
    w2_size = template.w2.size
    b2_size = template.b2.size
    w1 = flat[offset : offset + w1_size].reshape(template.w1.shape).copy()
    offset += w1_size
    b1 = flat[offset : offset + b1_size].reshape(template.b1.shape).copy()
    offset += b1_size
    w2 = flat[offset : offset + w2_size].reshape(template.w2.shape).copy()
    offset += w2_size
    b2 = flat[offset : offset + b2_size].reshape(template.b2.shape).copy()
    return ModelParams(w1=w1, b1=b1, w2=w2, b2=b2)


def add_weighted_gradients(
    first: ModelParams,
    first_weight: float,
    second: ModelParams,
    second_weight: float,
) -> ModelParams:
    return ModelParams(
        w1=first_weight * first.w1 + second_weight * second.w1,
        b1=first_weight * first.b1 + second_weight * second.b1,
        w2=first_weight * first.w2 + second_weight * second.w2,
        b2=first_weight * first.b2 + second_weight * second.b2,
    )


def _global_gradient_norm(gradients: ModelParams) -> float:
    flat = flatten_params(gradients)
    return float(np.sqrt(np.sum(flat * flat)))


def _clip_gradients(gradients: ModelParams, clip_norm: float | None) -> ModelParams:
    if clip_norm is None or clip_norm <= 0.0:
        return gradients
    norm = _global_gradient_norm(gradients)
    if norm <= clip_norm or norm == 0.0:
        return gradients
    scale = clip_norm / norm
    return ModelParams(
        w1=gradients.w1 * scale,
        b1=gradients.b1 * scale,
        w2=gradients.w2 * scale,
        b2=gradients.b2 * scale,
    )


def adam_step(
    params: ModelParams,
    gradients: ModelParams,
    state: AdamState,
    learning_rate: float,
    beta1: float = 0.9,
    beta2: float = 0.999,
    epsilon: float = 1e-8,
    clip_norm: float | None = 5.0,
) -> ModelParams:
    state.step += 1
    clipped = _clip_gradients(gradients, clip_norm)
    bias_correction1 = 1.0 - beta1**state.step
    bias_correction2 = 1.0 - beta2**state.step

    def update(parameter: np.ndarray, gradient: np.ndarray, m: np.ndarray, v: np.ndarray) -> np.ndarray:
        m *= beta1
        m += (1.0 - beta1) * gradient
        v *= beta2
        v += (1.0 - beta2) * gradient * gradient
        m_hat = m / bias_correction1
        v_hat = v / bias_correction2
        return parameter - learning_rate * m_hat / (np.sqrt(v_hat) + epsilon)

    return ModelParams(
        w1=update(params.w1, clipped.w1, state.m_w1, state.v_w1),
        b1=update(params.b1, clipped.b1, state.m_b1, state.v_b1),
        w2=update(params.w2, clipped.w2, state.m_w2, state.v_w2),
        b2=update(params.b2, clipped.b2, state.m_b2, state.v_b2),
    )


def params_to_npz_dict(prefix: str, params: ModelParams) -> dict[str, np.ndarray]:
    return {
        f"{prefix}_w1": params.w1,
        f"{prefix}_b1": params.b1,
        f"{prefix}_w2": params.w2,
        f"{prefix}_b2": params.b2,
    }


def params_from_npz_dict(prefix: str, data: Any) -> ModelParams:
    return ModelParams(
        w1=np.asarray(data[f"{prefix}_w1"], dtype=np.float64).copy(),
        b1=np.asarray(data[f"{prefix}_b1"], dtype=np.float64).copy(),
        w2=np.asarray(data[f"{prefix}_w2"], dtype=np.float64).copy(),
        b2=np.asarray(data[f"{prefix}_b2"], dtype=np.float64).copy(),
    )


def params_hash(params: ModelParams) -> str:
    import hashlib

    digest = hashlib.sha256()
    for array in (params.w1, params.b1, params.w2, params.b2):
        digest.update(np.round(array, 12).tobytes(order="C"))
    return digest.hexdigest()
