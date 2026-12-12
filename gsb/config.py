from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class GraphConfig:
    tokens: int = 6
    views: int = 2
    input_dim: int = 12
    hidden_dim: int = 32
    num_routes: int = 8
    num_classes: int = 8
    norm_chunk: int = 8
    eps: float = 1e-5
    dtype: str = "float32"

    def __post_init__(self) -> None:
        if min(
            self.tokens,
            self.views,
            self.input_dim,
            self.hidden_dim,
            self.num_routes,
            self.num_classes,
            self.norm_chunk,
        ) <= 0:
            raise ValueError("all graph dimensions must be positive")
        if self.hidden_dim % self.norm_chunk:
            raise ValueError("hidden_dim must be divisible by norm_chunk")
        if self.eps <= 0:
            raise ValueError("eps must be positive")
        if self.dtype not in {"float32", "float64"}:
            raise ValueError("dtype must be float32 or float64")

    @property
    def norm_chunks(self) -> int:
        return self.hidden_dim // self.norm_chunk

    @property
    def classifier_input_dim(self) -> int:
        return self.num_routes * self.hidden_dim

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "GraphConfig":
        aliases = {
            "tokens": ("tokens", "num_tokens", "L"),
            "views": ("views", "num_views", "V"),
            "input_dim": ("input_dim", "feature_dim", "token_dim", "D"),
            "hidden_dim": ("hidden_dim", "hidden", "H"),
            "num_routes": ("num_routes", "num_material_routes", "K"),
            "num_classes": ("num_classes", "classes", "C"),
            "norm_chunk": ("norm_chunk", "chunk_norm_size", "normalization_chunk"),
            "eps": ("eps", "epsilon"),
            "dtype": ("dtype",),
        }
        values: dict[str, Any] = {}
        for field, names in aliases.items():
            for name in names:
                if name in raw:
                    values[field] = raw[name]
                    break
        graph = raw.get("graph", raw)
        if isinstance(graph, Mapping):
            for field, names in aliases.items():
                if field in values:
                    continue
                for name in names:
                    if name in graph:
                        values[field] = graph[name]
                        break
        return cls(**values)

    @classmethod
    def from_json(cls, path: str | Path) -> "GraphConfig":
        with Path(path).open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
        return cls.from_mapping(raw)

    @classmethod
    def from_npz_metadata(cls, metadata: Mapping[str, Any]) -> "GraphConfig":
        return cls.from_mapping(metadata)


@dataclass(frozen=True)
class TrainingConfig:
    steps: int = 600
    batch_size: int = 256
    chunk_size: int = 64
    learning_rate: float = 3e-3
    weight_decay: float = 1e-4
    beta1: float = 0.9
    beta2: float = 0.999
    adam_eps: float = 1e-8
    balance_power: float = 1.0
    eval_every: int = 25
    seed: int = 7
    warmup_steps: int = 10
    grad_spike_factor: float = 12.0
    log_every: int = 1

    def __post_init__(self) -> None:
        if self.steps <= 0:
            raise ValueError("steps must be positive")
        if self.batch_size <= 0 or self.chunk_size <= 0:
            raise ValueError("batch_size and chunk_size must be positive")
        if self.chunk_size > self.batch_size:
            raise ValueError("chunk_size cannot exceed batch_size")
        if self.learning_rate <= 0:
            raise ValueError("learning_rate must be positive")
        if self.balance_power < 0:
            raise ValueError("balance_power must be non-negative")
        if self.eval_every <= 0:
            raise ValueError("eval_every must be positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "TrainingConfig":
        keys = set(cls.__dataclass_fields__)
        values = {key: raw[key] for key in keys if key in raw}
        train = raw.get("training")
        if isinstance(train, Mapping):
            for key in keys:
                if key in train:
                    values[key] = train[key]
        return cls(**values)

    @classmethod
    def from_json(cls, path: str | Path) -> "TrainingConfig":
        with Path(path).open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
        return cls.from_mapping(raw)


def load_config(path: str | Path | None) -> tuple[GraphConfig, TrainingConfig]:
    if path is None:
        return GraphConfig(), TrainingConfig()
    with Path(path).open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return GraphConfig.from_mapping(raw), TrainingConfig.from_mapping(raw)
