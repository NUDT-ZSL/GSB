from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class RunConfig:
    """Configuration for one deterministic scoring run."""

    seed: int = 20261209
    weight_seed: int = 4107
    n_parts: int = 128
    max_tiles: int = 12
    tile_size: int = 12
    micro_batch_size: int = 16
    order: str = "original"          # original | shuffle
    shuffle_seed: int = 9001
    tolerance: float = 1e-4
    norm_mode: str = "eval"          # eval (sample-static) | batch (batch statistics)
    pooling: str = "masked"          # masked | mean
    fallback: str = "surgical"       # none | surgical
    pad_fill: str = "zeros"          # zeros | noise | extreme
    scenario: str = "normal"         # normal | duplicate_extreme

    def validate(self) -> None:
        if self.n_parts <= 0:
            raise ValueError("n_parts must be positive")
        if not 1 <= self.max_tiles <= 4096:
            raise ValueError("max_tiles out of range")
        if not 1 <= self.micro_batch_size <= 4096:
            raise ValueError("micro_batch_size out of range")
        if self.order not in {"original", "shuffle"}:
            raise ValueError("order must be original or shuffle")
        if self.norm_mode not in {"eval", "batch"}:
            raise ValueError("norm_mode must be eval or batch")
        if self.pooling not in {"masked", "mean"}:
            raise ValueError("pooling must be masked or mean")
        if self.fallback not in {"none", "surgical"}:
            raise ValueError("fallback must be none or surgical")
        if self.pad_fill not in {"zeros", "noise", "extreme"}:
            raise ValueError("pad_fill must be zeros, noise or extreme")
        if self.scenario not in {"normal", "duplicate_extreme"}:
            raise ValueError("unknown scenario")
        if self.tolerance <= 0:
            raise ValueError("tolerance must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()[:16]

