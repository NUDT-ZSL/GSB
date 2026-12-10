from __future__ import annotations

import copy
from typing import Any

import numpy as np

from .parameters import ParameterBundle

PARAMETER_ORDER = ("embedding.weight", "classifier.weight", "classifier.bias")


def adam_update(
    bundle: ParameterBundle,
    gradients: dict[str, np.ndarray],
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], int]:
    try:
        import torch
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Adam 更新需要 PyTorch") from exc

    config = bundle.optimizer_config or {}
    learning_rate = float(config.get("lr", 1e-3))
    betas = tuple(config.get("betas", (0.9, 0.999)))
    eps = float(config.get("eps", 1e-8))
    weight_decay = float(config.get("weight_decay", 0.0))

    torch_parameters: list[Any] = []
    for name in PARAMETER_ORDER:
        parameter = torch.tensor(bundle.parameters[name], dtype=torch.float64, requires_grad=True)
        torch_parameters.append(parameter)

    optimizer = torch.optim.Adam(
        torch_parameters,
        lr=learning_rate,
        betas=(float(betas[0]), float(betas[1])),
        eps=eps,
        weight_decay=weight_decay,
    )

    if bundle.optimizer_state_dict is not None:
        optimizer.load_state_dict(copy.deepcopy(bundle.optimizer_state_dict))

    for parameter, name in zip(torch_parameters, PARAMETER_ORDER):
        parameter.grad = torch.tensor(gradients[name], dtype=torch.float64)

    optimizer.step()

    updated_parameters: dict[str, np.ndarray] = {}
    optimizer_state_arrays: dict[str, np.ndarray] = {}
    optimizer_step = 0

    for parameter, name in zip(torch_parameters, PARAMETER_ORDER):
        updated_parameters[name] = parameter.detach().cpu().numpy().copy()
        state = optimizer.state.get(parameter, {})
        if "exp_avg" in state:
            optimizer_state_arrays[f"momentum::{name}"] = state["exp_avg"].detach().cpu().numpy().copy()
        if "exp_avg_sq" in state:
            optimizer_state_arrays[f"variance::{name}"] = state["exp_avg_sq"].detach().cpu().numpy().copy()
        step_value = state.get("step", 0)
        optimizer_step = int(step_value.detach().cpu().item() if hasattr(step_value, "detach") else step_value)

    optimizer_state_arrays["step"] = np.asarray(optimizer_step, dtype=np.int64)
    return updated_parameters, optimizer_state_arrays, optimizer_step
