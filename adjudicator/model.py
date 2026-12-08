"""Small deterministic sequence scoring model used by every path.

The model maps each朗读片段's ordered foot steps (有效音步) through a
per-step projection and a masked recurrent state, then masked-mean-pools the
foot-step hidden states and emits one scalar score per clip.  Padding steps
(补齐步) are structural: they are counted and ownership-audited but never
enter the recurrence or the pooling, so high padding ratios cannot dilute or
shift scores across micro-batch configurations.

All parameters are fp32 master weights.  The audited training/gradient chain
computes in fp32 (matching the full-precision reference within 1e-4); the
float16 role is the scaling/overflow gate in :mod:`adjudicator.scaler`.
"""

from __future__ import annotations

import torch
from torch import nn

from .config import FEATURE_DIM, HIDDEN_DIM


def init_scorer(seed: int, n_features: int = FEATURE_DIM,
                hidden: int = HIDDEN_DIM) -> "SequenceScorer":
    """Construct a scorer with a deterministic seed-derived initial state."""
    torch.manual_seed(int(seed))
    return SequenceScorer(n_features=n_features, hidden=hidden)


class SequenceScorer(nn.Module):
    def __init__(self, n_features: int = FEATURE_DIM, hidden: int = HIDDEN_DIM):
        super().__init__()
        self.n_features = n_features
        self.hidden = hidden
        self.step_proj = nn.Linear(n_features, hidden)
        self.recurrent = nn.Linear(hidden, hidden)
        self.score_head = nn.Linear(hidden, 1)
        self._reset_parameters()

    def _reset_parameters(self) -> None:
        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.xavier_uniform_(module.weight)
                if module.bias is not None:
                    nn.init.zeros_(module.bias)

    def forward_foot(self, x: torch.Tensor, efoot: torch.Tensor) -> torch.Tensor:
        """Batched masked recurrence over foot steps.

        Args:
            x: ``(N, T, D)`` foot-step features; rows at time ``t >= efoot[n]``
               are dummy zeros (the batch is padded to the longest foot count).
            efoot: ``(N,)`` integer number of real foot steps per clip.
        Returns:
            ``(N,)`` scalar scores.
        """
        n_batch, _, _ = x.shape
        h = x.new_zeros((n_batch, self.hidden))
        h_sum = x.new_zeros((n_batch, self.hidden))
        valid_count = x.new_zeros((n_batch, 1))
        t_max = int(efoot.max().item()) if efoot.numel() else 0
        for t in range(t_max):
            mask = (t < efoot).to(x.dtype).unsqueeze(1)  # (N,1)
            h_next = torch.tanh(self.step_proj(x[:, t, :]) + self.recurrent(h))
            h = mask * h_next + (1.0 - mask) * h
            h_sum = h_sum + mask * h
            valid_count = valid_count + mask
        pool = h_sum / valid_count.clamp_min(1.0)
        return self.score_head(pool).squeeze(-1)

    def score_clip(self, foot_features: torch.Tensor) -> torch.Tensor:
        """Single-clip full-precision scoring (the replay reference primitive).

        ``foot_features`` is ``(E, D)`` for the clip's effective foot steps in
        the order to score (a permutation is passed for the step-shuffle scheme).
        """
        pool = self.encode_clip(foot_features)
        return self.score_head(pool).squeeze(0).squeeze(0)

    def encode_clip(self, foot_features: torch.Tensor) -> torch.Tensor:
        """Masked-mean pooled foot-state vector of shape ``(1, hidden)``."""
        e_steps = int(foot_features.shape[0])
        h = foot_features.new_zeros((1, self.hidden))
        h_sum = foot_features.new_zeros((1, self.hidden))
        for t in range(e_steps):
            h = torch.tanh(
                self.step_proj(foot_features[t:t + 1, :]) + self.recurrent(h)
            )
            h_sum = h_sum + h
        pool = h_sum / max(e_steps, 1)
        return pool

    def param_names(self) -> list[str]:
        return [name for name, _ in self.named_parameters()]

    def flatten_params(self) -> torch.Tensor:
        return torch.cat([p.detach().reshape(-1) for p in self.parameters()])

    def grad_vector(self, grads: dict[str, torch.Tensor]) -> torch.Tensor:
        return torch.cat([grads[name].detach().reshape(-1) for name in self.param_names()])
