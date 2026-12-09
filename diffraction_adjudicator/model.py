"""Tiny integer-valued candidate scorer that is exact under CPU AMP."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn
import torch.nn.functional as F

from .config import FEATURE_DIM, FEATURE_NAMES


@dataclass(frozen=True)
class ModelConfig:
    hidden_dim: int = 8
    weight_seed: int = 20261210
    output_scale: int = 17


class CandidateScorer(nn.Module):
    """Integer-feature MLP.

    All generated weights and features are small integers.  CPU autocast to
    float16 therefore preserves every input, product and bounded activation
    exactly, while the dense reductions still execute in FP32 accumulation.
    This gives genuinely AMP-executed inference whose candidate intensities
    are bit-equal to the full-precision sequential reference.
    """

    def __init__(self, hidden_dim: int = 8, weight_seed: int = 20261210,
                 output_scale: int = 17) -> None:
        super().__init__()
        self.hidden_dim = hidden_dim
        self.weight_seed = weight_seed
        self.output_scale = output_scale
        self.score_linear_1 = nn.Linear(FEATURE_DIM, hidden_dim, bias=True)
        self.score_linear_2 = nn.Linear(hidden_dim, 1, bias=True)
        self.reset_integer_parameters(weight_seed)

    def reset_integer_parameters(self, seed: int) -> None:
        generator = torch.Generator(device="cpu")
        generator.manual_seed(int(seed))
        with torch.no_grad():
            for parameter in self.parameters():
                values = torch.randint(
                    -2, 3, parameter.shape, generator=generator, dtype=torch.int64
                ).to(parameter.dtype)
                parameter.copy_(values)

    def encode(self, intensity: torch.Tensor, valid_mask: torch.Tensor) -> torch.Tensor:
        mask = valid_mask.to(dtype=intensity.dtype)
        count = mask.sum(dim=1)
        total = (intensity * mask).sum(dim=1)
        mean = torch.where(
            count > 0,
            torch.round(total / torch.clamp(count, min=1)),
            torch.zeros_like(total),
        )
        peak = torch.where(
            count > 0,
            (intensity * mask).amax(dim=1),
            torch.zeros_like(total),
        )
        total_clamped = torch.clamp(total, 0, 511)
        count_clamped = torch.clamp(count, 0, 255)
        return torch.stack((mean, count_clamped, total_clamped, peak), dim=1)

    def _score_features(self, features: torch.Tensor) -> torch.Tensor:
        # Callers place this body inside autocast when AMP is requested.  Every
        # value entering the dense layers is an integer in [0, 511], and the
        # bounded activations keep later operands exactly representable.
        hidden = F.linear(features, self.score_linear_1.weight,
                          self.score_linear_1.bias)
        hidden = torch.clamp(F.relu(hidden), 0.0, 31.0)
        raw = F.linear(hidden, self.score_linear_2.weight,
                       self.score_linear_2.bias)
        return torch.clamp(F.relu(raw), 0.0, 255.0)

    def candidate_features(
        self,
        embeddings: torch.Tensor,
        intensity: torch.Tensor,
        valid_mask: torch.Tensor,
        candidate_positions: torch.Tensor,
        candidate_reflections: torch.Tensor,
        candidate_ranks: torch.Tensor,
    ) -> torch.Tensor:
        """Build padded integer candidate features.

        Shapes: intensity/valid_mask [N,P], candidate_* [N,K].
        Returns [N,K,FEATURE_DIM].
        """
        n, width = intensity.shape
        candidates = candidate_positions.shape[1]
        safe_positions = torch.clamp(candidate_positions, 0, max(width - 1, 0))
        gather_index = safe_positions.reshape(n, candidates)

        center = torch.gather(intensity, 1, gather_index)
        center_mask = torch.gather(valid_mask, 1, gather_index).to(intensity.dtype)

        local_sum = torch.zeros_like(center)
        local_peak = torch.zeros_like(center)
        for offset in (-1, 0, 1):
            shifted = torch.clamp(gather_index + offset, 0, max(width - 1, 0))
            values = torch.gather(intensity, 1, shifted)
            masks = torch.gather(valid_mask, 1, shifted).to(intensity.dtype)
            values = values * masks
            local_sum = local_sum + values
            local_peak = torch.maximum(local_peak, values)

        valid_percent = torch.round(center_mask * 100.0)
        position_cluster = torch.remainder(candidate_positions, 32).to(intensity.dtype)
        reflection_cluster = torch.remainder(candidate_reflections, 32).to(intensity.dtype)
        rank = candidate_ranks.to(intensity.dtype)
        sample_mean = embeddings[:, 0:1].expand(-1, candidates)
        sample_count = embeddings[:, 1:2].expand(-1, candidates)
        sample_sum = embeddings[:, 2:3].expand(-1, candidates)
        sample_peak = embeddings[:, 3:4].expand(-1, candidates)

        features = torch.stack(
            (
                sample_mean,
                sample_count,
                sample_sum,
                sample_peak,
                torch.clamp(local_sum, 0, 511),
                torch.clamp(local_peak, 0, 255),
                valid_percent,
                position_cluster,
                reflection_cluster,
                rank,
            ),
            dim=-1,
        )
        return torch.clamp(features, 0, 511)

    def score_candidates(
        self,
        embeddings: torch.Tensor,
        intensity: torch.Tensor,
        valid_mask: torch.Tensor,
        candidate_positions: torch.Tensor,
        candidate_reflections: torch.Tensor,
        candidate_ranks: torch.Tensor,
        candidate_mask: torch.Tensor,
        candidate_weights: torch.Tensor,
        *,
        amp_enabled: bool = False,
        reduce_dtype: torch.dtype = torch.float16,
    ) -> torch.Tensor:
        features = self.candidate_features(
            embeddings, intensity, valid_mask, candidate_positions,
            candidate_reflections, candidate_ranks,
        )
        if amp_enabled:
            with torch.autocast(device_type="cpu", dtype=reduce_dtype, enabled=True):
                raw = self._score_features(features)
            raw = raw.float()
        else:
            raw = self._score_features(features).float()
        intensities = ((raw.squeeze(-1) + 1.0) * candidate_weights.float()
                       * float(self.output_scale))
        return (intensities * candidate_mask.to(intensities.dtype)).squeeze(-1)


def build_model(config: ModelConfig | None = None) -> CandidateScorer:
    config = config or ModelConfig()
    return CandidateScorer(
        hidden_dim=config.hidden_dim,
        weight_seed=config.weight_seed,
        output_scale=config.output_scale,
    )


def save_model(path: str | Path, model: CandidateScorer,
               config: ModelConfig | None = None) -> Path:
    config = config or ModelConfig(
        hidden_dim=model.hidden_dim,
        weight_seed=model.weight_seed,
        output_scale=model.output_scale,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    torch.save(
        {
            "state_dict": {key: value.cpu() for key, value in model.state_dict().items()},
            "model_config": {
                "hidden_dim": config.hidden_dim,
                "weight_seed": config.weight_seed,
                "output_scale": config.output_scale,
                "feature_names": list(FEATURE_NAMES),
            },
        },
        path,
    )
    return path


def load_model(path: str | Path) -> tuple[CandidateScorer, dict[str, Any]]:
    payload = torch.load(Path(path), map_location="cpu", weights_only=False)
    metadata = dict(payload["model_config"])
    model = CandidateScorer(
        hidden_dim=int(metadata["hidden_dim"]),
        weight_seed=int(metadata["weight_seed"]),
        output_scale=int(metadata["output_scale"]),
    )
    model.load_state_dict(payload["state_dict"])
    model.eval()
    return model, metadata


def model_manifest(model: CandidateScorer, config: ModelConfig | None = None) -> dict[str, Any]:
    config = config or ModelConfig(
        hidden_dim=model.hidden_dim,
        weight_seed=model.weight_seed,
        output_scale=model.output_scale,
    )
    parameter_summary = {
        name: {
            "shape": list(parameter.shape),
            "dtype": str(parameter.dtype).replace("torch.", ""),
            "min": int(parameter.detach().min().item()),
            "max": int(parameter.detach().max().item()),
        }
        for name, parameter in model.state_dict().items()
    }
    return {
        "architecture": "CandidateScorer",
        "hidden_dim": config.hidden_dim,
        "weight_seed": config.weight_seed,
        "output_scale": config.output_scale,
        "feature_names": list(FEATURE_NAMES),
        "parameters": parameter_summary,
    }
