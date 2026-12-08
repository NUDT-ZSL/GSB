from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F


@dataclass
class ModelOutput:
    scores: torch.Tensor          # (B,)
    tile_logits: torch.Tensor     # (B, L)
    mask: torch.Tensor            # (B, L) bool


class DefectScorer(nn.Module):
    """Small CNN whose eval-mode path is sample-static.

    BatchNorm is used with fixed running statistics in eval mode. Padding is
    removed from the score by masked reduction. Both choices are explicit so
    the audit can reproduce and quantify the usual batch-dependent failure
    modes.
    """

    def __init__(self, weights: dict[str, np.ndarray], eps: float = 1e-5) -> None:
        super().__init__()
        self.eps = float(eps)
        self.conv1 = nn.Conv2d(1, 8, kernel_size=3, padding=1, bias=True)
        self.bn1 = nn.BatchNorm2d(8, eps=self.eps)
        self.conv2 = nn.Conv2d(8, 16, kernel_size=3, stride=2, padding=1, bias=True)
        self.bn2 = nn.BatchNorm2d(16, eps=self.eps)
        self.fc1 = nn.Linear(16, 16)
        self.fc2 = nn.Linear(16, 1)

        with torch.no_grad():
            self.conv1.weight.copy_(torch.from_numpy(weights["conv1_w"]))
            self.conv1.bias.copy_(torch.from_numpy(weights["conv1_b"]))
            self.conv2.weight.copy_(torch.from_numpy(weights["conv2_w"]))
            self.conv2.bias.copy_(torch.from_numpy(weights["conv2_b"]))
            self.fc1.weight.copy_(torch.from_numpy(weights["fc1_w"]))
            self.fc1.bias.copy_(torch.from_numpy(weights["fc1_b"]))
            self.fc2.weight.copy_(torch.from_numpy(weights["fc2_w"]))
            self.fc2.bias.copy_(torch.from_numpy(weights["fc2_b"]))
            self.bn1.weight.copy_(torch.from_numpy(weights["bn1_gamma"]))
            self.bn1.bias.copy_(torch.from_numpy(weights["bn1_beta"]))
            self.bn2.weight.copy_(torch.from_numpy(weights["bn2_gamma"]))
            self.bn2.bias.copy_(torch.from_numpy(weights["bn2_beta"]))
            self.bn1.running_mean.copy_(torch.from_numpy(weights["bn1_mean"]))
            self.bn2.running_mean.copy_(torch.from_numpy(weights["bn2_mean"]))
            self.bn1.running_var.copy_(torch.from_numpy(weights["bn1_var"]))
            self.bn2.running_var.copy_(torch.from_numpy(weights["bn2_var"]))

    def set_norm_mode(self, mode: str) -> None:
        if mode == "eval":
            self.eval()
        elif mode == "batch":
            # Training mode makes BatchNorm consume the current batch
            # (including padding) as its statistics.
            self.train()
        else:
            raise ValueError("norm_mode must be eval or batch")

    def encode_tiles(self, tiles: torch.Tensor) -> torch.Tensor:
        """tiles: (M, 1, H, W) -> per-tile logits (M,)."""

        x = self.conv1(tiles)
        x = self.bn1(x)
        x = F.relu(x)
        x = self.conv2(x)
        x = self.bn2(x)
        x = F.relu(x)
        x = x.mean(dim=(2, 3))
        x = self.fc1(x)
        x = F.relu(x)
        return self.fc2(x).squeeze(-1)

    def forward(
        self,
        tiles: torch.Tensor,
        mask: torch.Tensor,
        pooling: str = "masked",
    ) -> ModelOutput:
        if tiles.ndim == 3:
            tiles = tiles.unsqueeze(0)
        if tiles.ndim != 4:
            raise ValueError("tiles must be (B, L, H, W)")
        batch, length = tiles.shape[0], tiles.shape[1]
        if mask.shape != (batch, length):
            raise ValueError("mask must be (B, L)")

        if pooling == "masked":
            if self.training:
                # Diagnostic failure mode: batch-statistics BatchNorm sees
                # every padded tile as well as every valid tile. The mask
                # still keeps pads out of the score, but not out of the
                # normalization statistic.
                flat = tiles.reshape(batch * length, 1, tiles.shape[2], tiles.shape[3])
                tile_logits = self.encode_tiles(flat).reshape(batch, length)
            else:
                # Production path: do not spend inference work on padded
                # positions at all. Valid tiles are encoded and pad logits
                # stay explicitly inert (zero), outside the reduction.
                valid_tiles = tiles[mask].unsqueeze(1)
                tile_logits = tiles.new_zeros((batch, length))
                if valid_tiles.numel() > 0:
                    valid_logits = self.encode_tiles(valid_tiles)
                    tile_logits[mask] = valid_logits
            mask_f = mask.to(dtype=tile_logits.dtype)
            denom = mask_f.sum(dim=1).clamp_min(1.0)
            pooled = (tile_logits * mask_f).sum(dim=1) / denom
        elif pooling == "mean":
            # Deliberately wrong for variable length batches: padded positions
            # take part in the defect score.
            flat = tiles.reshape(batch * length, 1, tiles.shape[2], tiles.shape[3])
            tile_logits = self.encode_tiles(flat).reshape(batch, length)
            pooled = tile_logits.mean(dim=1)
        else:
            raise ValueError("pooling must be masked or mean")

        return ModelOutput(
            scores=torch.sigmoid(pooled),
            tile_logits=tile_logits,
            mask=mask,
        )


def make_model(weights: dict[str, np.ndarray]) -> DefectScorer:
    return DefectScorer(weights)

