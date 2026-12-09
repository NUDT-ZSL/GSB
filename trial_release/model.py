from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import torch
from torch import nn


SHARED_MODULE_PREFIXES = (
    "shared_core.value_proj",
    "shared_core.gru",
    "shared_core.shared_proj",
)


class SharedParameterCore(nn.Module):
    """Sequence core shared by every parameter fragment and every worker replica."""

    def __init__(self, feature_dim: int = 4, hidden_dim: int = 16) -> None:
        super().__init__()
        self.value_proj = nn.Linear(feature_dim, hidden_dim)
        self.gru = nn.GRU(hidden_dim, hidden_dim, num_layers=1, batch_first=True)
        self.shared_proj = nn.Linear(hidden_dim, hidden_dim)

    def forward(self, features: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        projected = self.value_proj(features)
        projected = projected * mask.unsqueeze(-1).to(projected.dtype)
        encoded, _ = self.gru(projected)
        encoded = encoded * mask.unsqueeze(-1).to(encoded.dtype)
        return torch.tanh(self.shared_proj(encoded))


class TrialStepSequenceModel(nn.Module):
    def __init__(self, feature_dim: int = 4, hidden_dim: int = 16) -> None:
        super().__init__()
        self.shared_core = SharedParameterCore(feature_dim, hidden_dim)
        self.position_head = nn.Linear(hidden_dim, 1)
        self.step_head = nn.Linear(hidden_dim, 1)

    def forward(
        self,
        features: torch.Tensor,
        mask: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        encoded = self.shared_core(features, mask)
        position_logits = self.position_head(encoded).squeeze(-1)
        valid_mask = mask.to(encoded.dtype)
        denominator = valid_mask.sum(dim=1).clamp_min(1.0)
        pooled = (encoded * valid_mask.unsqueeze(-1)).sum(dim=1) / denominator.unsqueeze(1)
        step_logit = self.step_head(pooled).squeeze(-1)
        return position_logits, step_logit


def build_model(seed: int = 20261210, feature_dim: int = 4, hidden_dim: int = 16) -> TrialStepSequenceModel:
    torch.manual_seed(seed)
    model = TrialStepSequenceModel(feature_dim=feature_dim, hidden_dim=hidden_dim)
    model.to(torch.float32)
    for parameter in model.parameters():
        parameter.requires_grad_(True)
    return model


def set_cpu_deterministic_threads() -> None:
    torch.set_num_threads(1)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass


def shared_parameter_names(model: TrialStepSequenceModel) -> list[str]:
    return [
        name
        for name, _ in model.named_parameters()
        if name.startswith(SHARED_MODULE_PREFIXES)
    ]


def parameter_digest(parameter: torch.Tensor) -> str:
    import hashlib

    contiguous = parameter.detach().cpu().contiguous().view(-1)
    if contiguous.dtype != torch.float32:
        contiguous = contiguous.to(torch.float32)
    return hashlib.sha256(contiguous.numpy().tobytes()).hexdigest()


def state_digest(model: TrialStepSequenceModel, names: list[str] | None = None) -> dict[str, str]:
    state = dict(model.named_parameters())
    selected = names or list(state)
    return {name: parameter_digest(state[name]) for name in selected}
