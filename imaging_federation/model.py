from __future__ import annotations

from collections import OrderedDict
from typing import Mapping

import numpy as np


PARAMETER_ORDER = (
    "encoder1.weight",
    "encoder1.bias",
    "encoder2.weight",
    "encoder2.bias",
    "head.weight",
    "head.bias",
)


def _relu(values: np.ndarray) -> np.ndarray:
    return np.maximum(values, 0.0)


def _conv2d_forward(
    images: np.ndarray,
    weights: np.ndarray,
    bias: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int, int]:
    kernel_h, kernel_w = weights.shape[2], weights.shape[3]
    pad_h, pad_w = kernel_h // 2, kernel_w // 2
    padded = np.pad(images, ((0, 0), (0, 0), (pad_h, pad_h), (pad_w, pad_w)))
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, (kernel_h, kernel_w), axis=(2, 3)
    )
    output = np.einsum("nchwkl,ockl->nohw", windows, weights, optimize=True)
    output = output + bias.reshape(1, -1, 1, 1)
    return output, windows, pad_h, pad_w


def _conv2d_backward(
    output_gradient: np.ndarray,
    windows: np.ndarray,
    weights: np.ndarray,
    pad_h: int,
    pad_w: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    _, _, height, width = output_gradient.shape
    input_gradient_padded = np.zeros(
        (
            output_gradient.shape[0],
            windows.shape[1],
            height + 2 * pad_h,
            width + 2 * pad_w,
        ),
        dtype=np.float64,
    )
    kernel_h, kernel_w = weights.shape[2], weights.shape[3]
    for kernel_y in range(kernel_h):
        for kernel_x in range(kernel_w):
            input_gradient_padded[
                :, :, kernel_y : kernel_y + height, kernel_x : kernel_x + width
            ] += np.einsum(
                "nohw,oc->nchw",
                output_gradient,
                weights[:, :, kernel_y, kernel_x],
                optimize=True,
            )

    weight_gradient = np.einsum(
        "nohw,nchwkl->ockl", output_gradient, windows, optimize=True
    )
    bias_gradient = output_gradient.sum(axis=(0, 2, 3))
    if pad_h:
        input_gradient = input_gradient_padded[:, :, pad_h:-pad_h, :]
    else:
        input_gradient = input_gradient_padded
    if pad_w:
        input_gradient = input_gradient[:, :, :, pad_w:-pad_w]
    return weight_gradient, bias_gradient, input_gradient


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - logits.max(axis=1, keepdims=True)
    exponentials = np.exp(shifted)
    return exponentials / exponentials.sum(axis=1, keepdims=True)


def forward(
    parameters: Mapping[str, np.ndarray],
    images: np.ndarray,
) -> tuple[np.ndarray, dict[str, object]]:
    z1, windows1, pad_h1, pad_w1 = _conv2d_forward(
        images, parameters["encoder1.weight"], parameters["encoder1.bias"]
    )
    a1 = _relu(z1)
    z2, windows2, pad_h2, pad_w2 = _conv2d_forward(
        a1, parameters["encoder2.weight"], parameters["encoder2.bias"]
    )
    a2 = _relu(z2)
    logits, windows3, pad_h3, pad_w3 = _conv2d_forward(
        a2, parameters["head.weight"], parameters["head.bias"]
    )
    cache: dict[str, object] = {
        "images": images,
        "z1": z1,
        "a1": a1,
        "windows1": windows1,
        "pad_h1": pad_h1,
        "pad_w1": pad_w1,
        "z2": z2,
        "a2": a2,
        "windows2": windows2,
        "pad_h2": pad_h2,
        "pad_w2": pad_w2,
        "windows3": windows3,
        "pad_h3": pad_h3,
        "pad_w3": pad_w3,
    }
    return logits, cache


def loss_and_gradients(
    parameters: Mapping[str, np.ndarray],
    images: np.ndarray,
    labels: np.ndarray,
) -> tuple[float, OrderedDict[str, np.ndarray]]:
    logits, cache = forward(parameters, images)
    batch_size, classes, height, width = logits.shape
    flat_logits = logits.reshape(batch_size, classes, -1)
    probabilities = _softmax(flat_logits)

    flat_labels = labels.reshape(batch_size, -1).astype(np.int64, copy=False)
    valid = (flat_labels >= 0) & (flat_labels < classes)
    if not np.all(valid):
        raise ValueError("labels contain class indices outside the model output range")

    picked = np.take_along_axis(probabilities, flat_labels[:, None, :], axis=1)
    loss = float(-np.log(np.maximum(picked, 1e-15)).mean())

    logits_gradient = probabilities.copy()
    np.put_along_axis(
        logits_gradient,
        flat_labels[:, None, :],
        np.take_along_axis(logits_gradient, flat_labels[:, None, :], axis=1) - 1.0,
        axis=1,
    )
    logits_gradient = logits_gradient.reshape(batch_size, classes, height, width)
    logits_gradient /= images.shape[0] * height * width

    head_weight_gradient, head_bias_gradient, a2_gradient = _conv2d_backward(
        logits_gradient,
        cache["windows3"],
        parameters["head.weight"],
        cache["pad_h3"],
        cache["pad_w3"],
    )
    z2_gradient = a2_gradient * (cache["z2"] > 0.0)
    encoder2_weight_gradient, encoder2_bias_gradient, a1_gradient = _conv2d_backward(
        z2_gradient,
        cache["windows2"],
        parameters["encoder2.weight"],
        cache["pad_h2"],
        cache["pad_w2"],
    )
    z1_gradient = a1_gradient * (cache["z1"] > 0.0)
    encoder1_weight_gradient, encoder1_bias_gradient, _ = _conv2d_backward(
        z1_gradient,
        cache["windows1"],
        parameters["encoder1.weight"],
        cache["pad_h1"],
        cache["pad_w1"],
    )

    gradients: OrderedDict[str, np.ndarray] = OrderedDict(
        (
            ("encoder1.weight", encoder1_weight_gradient),
            ("encoder1.bias", encoder1_bias_gradient),
            ("encoder2.weight", encoder2_weight_gradient),
            ("encoder2.bias", encoder2_bias_gradient),
            ("head.weight", head_weight_gradient),
            ("head.bias", head_bias_gradient),
        )
    )
    return loss, gradients


def validation_loss(
    parameters: Mapping[str, np.ndarray],
    images: np.ndarray,
    labels: np.ndarray,
) -> float:
    loss, _ = loss_and_gradients(parameters, images, labels)
    return loss


def sgd_step(
    parameters: Mapping[str, np.ndarray],
    gradients: Mapping[str, np.ndarray],
    learning_rate: float,
) -> OrderedDict[str, np.ndarray]:
    updated: OrderedDict[str, np.ndarray] = OrderedDict()
    for name, value in parameters.items():
        gradient = np.asarray(gradients[name], dtype=np.float64)
        updated[name] = np.asarray(value, dtype=np.float64) - learning_rate * gradient
    return updated


def initialize_parameters(
    input_channels: int,
    hidden_channels: int,
    num_classes: int,
    rng: np.random.Generator,
) -> OrderedDict[str, np.ndarray]:
    parameters: OrderedDict[str, np.ndarray] = OrderedDict()
    parameters["encoder1.weight"] = (
        rng.standard_normal((hidden_channels, input_channels, 3, 3))
        * np.sqrt(2.0 / (input_channels * 9))
    ).astype(np.float32)
    parameters["encoder1.bias"] = np.zeros(hidden_channels, dtype=np.float32)
    parameters["encoder2.weight"] = (
        rng.standard_normal((hidden_channels, hidden_channels, 3, 3))
        * np.sqrt(2.0 / (hidden_channels * 9))
    ).astype(np.float32)
    parameters["encoder2.bias"] = np.zeros(hidden_channels, dtype=np.float32)
    parameters["head.weight"] = (
        rng.standard_normal((num_classes, hidden_channels, 1, 1))
        * np.sqrt(2.0 / hidden_channels)
    ).astype(np.float32)
    parameters["head.bias"] = np.zeros(num_classes, dtype=np.float32)
    return parameters


def copy_parameters(
    parameters: Mapping[str, np.ndarray],
) -> OrderedDict[str, np.ndarray]:
    return OrderedDict(
        (name, np.asarray(parameters[name], dtype=np.float64).copy())
        for name in PARAMETER_ORDER
    )
