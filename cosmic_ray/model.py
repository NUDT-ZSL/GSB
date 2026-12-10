from __future__ import annotations

import math

import torch
from torch import nn


class IntensityNet(nn.Module):
    """A small deterministic log-intensity regressor."""

    def __init__(self, feature_count: int = 16, hidden: int = 64) -> None:
        super().__init__()
        self.feature_count = feature_count
        self.hidden = hidden
        self.layers = nn.Sequential(
            nn.Linear(feature_count, hidden),
            nn.Tanh(),
            nn.Linear(hidden, max(8, hidden // 2)),
            nn.Tanh(),
            nn.Linear(max(8, hidden // 2), 1),
        )
        self.double()

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        return self.layers(features).squeeze(-1)


def build_model(seed: int, hidden: int = 64, feature_count: int = 16) -> IntensityNet:
    torch.manual_seed(seed)
    model = IntensityNet(feature_count=feature_count, hidden=hidden)
    model.double()
    return model


def poisson_nll_sum(
    model: IntensityNet,
    features: torch.Tensor,
    effective_events: torch.Tensor,
    effective_exposure: torch.Tensor,
    l2: float = 0.0,
) -> torch.Tensor:
    log_exposure = torch.log(
        torch.clamp(effective_exposure, min=torch.finfo(torch.float64).tiny)
    )
    eta = torch.clamp(model(features) + log_exposure, min=-40.0, max=40.0)
    event_term = (torch.exp(eta) - effective_events * eta).sum()
    if l2:
        regularization = sum(
            parameter.square().sum() for parameter in model.parameters()
        )
        event_term = event_term + l2 * regularization
    return event_term


def parameter_layout(model: nn.Module) -> tuple[list[str], list[int], int]:
    names: list[str] = []
    sizes: list[int] = []
    total = 0
    for name, parameter in model.state_dict().items():
        if not torch.is_floating_point(parameter):
            continue
        size = parameter.numel()
        names.append(name)
        sizes.append(size)
        total += size
    return names, sizes, total


def flatten_gradients(model: nn.Module) -> torch.Tensor:
    parts: list[torch.Tensor] = []
    for parameter in model.parameters():
        if parameter.grad is None:
            parts.append(torch.zeros_like(parameter).reshape(-1))
        else:
            parts.append(parameter.grad.detach().reshape(-1))
    return torch.cat(parts).detach().cpu()


def gradient_denominator(total_events: float, total_segments: int) -> float:
    if total_events > 0:
        return total_events
    return max(1.0, float(total_segments))


def relative_difference(reference: float, candidate: float) -> float:
    denominator = max(abs(reference), abs(candidate), 1e-15)
    return abs(reference - candidate) / denominator


def safe_log_ratio(reference: float, candidate: float) -> float:
    reference = max(abs(reference), 1e-30)
    candidate = max(abs(candidate), 1e-30)
    return abs(math.log(reference / candidate))
