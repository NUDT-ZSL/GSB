from __future__ import annotations

import math
from dataclasses import dataclass, asdict
from pathlib import Path

import torch
from torch import nn
from torch import distributed as dist
from torch.nn import functional as F

from .config import ensure_dir, read_json, write_json
from .deterministic import tensor_state_hash


@dataclass(frozen=True)
class TransformerConfig:
    vocab_size: int
    max_seq_len: int
    d_model: int
    n_heads: int
    n_layers: int
    d_ff: int
    dropout: float = 0.0

    @classmethod
    def from_dict(cls, value: dict) -> "TransformerConfig":
        return cls(**value)

    def to_dict(self) -> dict:
        return asdict(self)

    def validate_tensor_parallel(self, world_size: int) -> None:
        if self.d_model % world_size != 0:
            raise ValueError("d_model must be divisible by tensor-parallel world size")
        if self.n_heads % world_size != 0:
            raise ValueError("n_heads must be divisible by tensor-parallel world size")
        if self.d_ff % world_size != 0:
            raise ValueError("d_ff must be divisible by tensor-parallel world size")


def _distributed() -> bool:
    return dist.is_available() and dist.is_initialized()


TP_COMM_STATS = {
    "row_parallel_forward_all_reduce": 0,
    "column_parallel_input_grad_all_reduce": 0,
}


def reset_tp_comm_stats() -> None:
    for key in TP_COMM_STATS:
        TP_COMM_STATS[key] = 0


class _AllReduceForwardSum(torch.autograd.Function):
    @staticmethod
    def forward(ctx, value: torch.Tensor) -> torch.Tensor:
        output = value.clone()
        if _distributed():
            dist.all_reduce(output, op=dist.ReduceOp.SUM)
            TP_COMM_STATS["row_parallel_forward_all_reduce"] += 1
        return output

    @staticmethod
    def backward(ctx, grad_output: torch.Tensor) -> torch.Tensor:
        return grad_output


class _AllReduceBackwardSum(torch.autograd.Function):
    @staticmethod
    def forward(ctx, value: torch.Tensor) -> torch.Tensor:
        return value.view_as(value)

    @staticmethod
    def backward(ctx, grad_output: torch.Tensor) -> torch.Tensor:
        output = grad_output.clone()
        if _distributed():
            dist.all_reduce(output, op=dist.ReduceOp.SUM)
            TP_COMM_STATS["column_parallel_input_grad_all_reduce"] += 1
        return output


class ColumnParallelLinear(nn.Module):
    """Linear layer whose output rows (weight rows) are sharded."""

    def __init__(
        self,
        in_features: int,
        out_features: int,
        rank: int,
        world_size: int,
        bias: bool = True,
    ) -> None:
        super().__init__()
        if out_features % world_size != 0:
            raise ValueError("column-parallel output size must be divisible by world size")
        self.in_features = in_features
        self.out_features = out_features
        self.out_features_per_partition = out_features // world_size
        self.rank = rank
        self.world_size = world_size
        self.weight = nn.Parameter(torch.empty(self.out_features_per_partition, in_features))
        if bias:
            self.bias = nn.Parameter(torch.empty(self.out_features_per_partition))
        else:
            self.register_parameter("bias", None)
        nn.init.normal_(self.weight, mean=0.0, std=0.02)
        if self.bias is not None:
            nn.init.zeros_(self.bias)

    def forward(self, value: torch.Tensor) -> torch.Tensor:
        value = _AllReduceBackwardSum.apply(value)
        return F.linear(value, self.weight, self.bias)


class RowParallelLinear(nn.Module):
    """Linear layer whose input columns (weight columns) are sharded."""

    def __init__(
        self,
        in_features: int,
        out_features: int,
        rank: int,
        world_size: int,
        bias: bool = True,
    ) -> None:
        super().__init__()
        if in_features % world_size != 0:
            raise ValueError("row-parallel input size must be divisible by world size")
        self.in_features = in_features
        self.out_features = out_features
        self.in_features_per_partition = in_features // world_size
        self.rank = rank
        self.world_size = world_size
        self.weight = nn.Parameter(torch.empty(out_features, self.in_features_per_partition))
        if bias:
            # The bias is replicated because the row-parallel output is already reduced.
            self.bias = nn.Parameter(torch.empty(out_features))
        else:
            self.register_parameter("bias", None)
        nn.init.normal_(self.weight, mean=0.0, std=0.02)
        if self.bias is not None:
            nn.init.zeros_(self.bias)

    def forward(self, value: torch.Tensor) -> torch.Tensor:
        output = _AllReduceForwardSum.apply(F.linear(value, self.weight, None))
        if self.bias is not None:
            output = output + self.bias
        return output


class MultiHeadSelfAttention(nn.Module):
    def __init__(
        self,
        config: TransformerConfig,
        *,
        rank: int = 0,
        world_size: int = 1,
        tensor_parallel: bool = False,
    ) -> None:
        super().__init__()
        if config.d_model % config.n_heads != 0:
            raise ValueError("d_model must be divisible by n_heads")
        self.n_heads = config.n_heads
        self.head_dim = config.d_model // config.n_heads
        self.d_model = config.d_model
        self.rank = rank
        self.world_size = world_size
        self.tensor_parallel = tensor_parallel
        linear = ColumnParallelLinear if tensor_parallel else nn.Linear
        out_linear = RowParallelLinear if tensor_parallel else nn.Linear
        if tensor_parallel:
            self.q_proj = linear(config.d_model, config.d_model, rank, world_size, bias=False)
            self.k_proj = linear(config.d_model, config.d_model, rank, world_size, bias=False)
            self.v_proj = linear(config.d_model, config.d_model, rank, world_size, bias=False)
            self.out_proj = out_linear(config.d_model, config.d_model, rank, world_size, bias=False)
            self.local_heads = config.n_heads // world_size
        else:
            self.q_proj = linear(config.d_model, config.d_model, bias=False)
            self.k_proj = linear(config.d_model, config.d_model, bias=False)
            self.v_proj = linear(config.d_model, config.d_model, bias=False)
            self.out_proj = out_linear(config.d_model, config.d_model, bias=False)
            self.local_heads = config.n_heads
        self.dropout = nn.Dropout(config.dropout)

    def forward(self, hidden: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        batch, seq_len, _ = hidden.shape
        query = self.q_proj(hidden).view(batch, seq_len, self.local_heads, self.head_dim).transpose(1, 2)
        key = self.k_proj(hidden).view(batch, seq_len, self.local_heads, self.head_dim).transpose(1, 2)
        value = self.v_proj(hidden).view(batch, seq_len, self.local_heads, self.head_dim).transpose(1, 2)
        scores = torch.matmul(query, key.transpose(-2, -1)) / math.sqrt(self.head_dim)
        scores = scores.masked_fill(~attention_mask, torch.finfo(scores.dtype).min)
        probabilities = F.softmax(scores, dim=-1)
        probabilities = self.dropout(probabilities)
        context = torch.matmul(probabilities, value)
        context = context.transpose(1, 2).contiguous().view(batch, seq_len, self.local_heads * self.head_dim)
        return self.out_proj(context)


class FeedForward(nn.Module):
    def __init__(
        self,
        config: TransformerConfig,
        *,
        rank: int = 0,
        world_size: int = 1,
        tensor_parallel: bool = False,
    ) -> None:
        super().__init__()
        if tensor_parallel:
            self.fc1 = ColumnParallelLinear(config.d_model, config.d_ff, rank, world_size, bias=True)
            self.fc2 = RowParallelLinear(config.d_ff, config.d_model, rank, world_size, bias=True)
        else:
            self.fc1 = nn.Linear(config.d_model, config.d_ff)
            self.fc2 = nn.Linear(config.d_ff, config.d_model)
        self.dropout = nn.Dropout(config.dropout)

    def forward(self, hidden: torch.Tensor) -> torch.Tensor:
        hidden = F.gelu(self.fc1(hidden))
        return self.dropout(self.fc2(hidden))


class TransformerBlock(nn.Module):
    def __init__(
        self,
        config: TransformerConfig,
        *,
        rank: int = 0,
        world_size: int = 1,
        tensor_parallel: bool = False,
    ) -> None:
        super().__init__()
        self.norm1 = nn.LayerNorm(config.d_model)
        self.attention = MultiHeadSelfAttention(
            config,
            rank=rank,
            world_size=world_size,
            tensor_parallel=tensor_parallel,
        )
        self.norm2 = nn.LayerNorm(config.d_model)
        self.feed_forward = FeedForward(
            config,
            rank=rank,
            world_size=world_size,
            tensor_parallel=tensor_parallel,
        )

    def forward(self, hidden: torch.Tensor, attention_mask: torch.Tensor) -> torch.Tensor:
        hidden = hidden + self.attention(self.norm1(hidden), attention_mask)
        hidden = hidden + self.feed_forward(self.norm2(hidden))
        return hidden


class TransformerLM(nn.Module):
    def __init__(
        self,
        config: TransformerConfig,
        *,
        rank: int = 0,
        world_size: int = 1,
        tensor_parallel: bool = False,
    ) -> None:
        super().__init__()
        self.config = config
        self.tensor_parallel = tensor_parallel
        self.world_size = world_size
        self.rank = rank
        self.token_embedding = nn.Embedding(config.vocab_size, config.d_model)
        self.position_embedding = nn.Embedding(config.max_seq_len, config.d_model)
        self.blocks = nn.ModuleList(
            [
                TransformerBlock(
                    config,
                    rank=rank,
                    world_size=world_size,
                    tensor_parallel=tensor_parallel,
                )
                for _ in range(config.n_layers)
            ]
        )
        self.norm = nn.LayerNorm(config.d_model)
        self.lm_head = nn.Linear(config.d_model, config.vocab_size, bias=False)
        self.dropout = nn.Dropout(config.dropout)
        self.apply(self._init_weights)

    @staticmethod
    def _init_weights(module: nn.Module) -> None:
        if isinstance(module, (ColumnParallelLinear, RowParallelLinear)):
            return
        if isinstance(module, nn.Linear):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
            if module.bias is not None:
                nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            nn.init.normal_(module.weight, mean=0.0, std=0.02)
        elif isinstance(module, nn.LayerNorm):
            nn.init.ones_(module.weight)
            nn.init.zeros_(module.bias)

    def forward(self, input_ids: torch.Tensor) -> torch.Tensor:
        _, seq_len = input_ids.shape
        if seq_len > self.config.max_seq_len:
            raise ValueError("sequence length exceeds configured maximum")
        positions = torch.arange(seq_len, device=input_ids.device).unsqueeze(0)
        hidden = self.token_embedding(input_ids) + self.position_embedding(positions)
        hidden = self.dropout(hidden)
        causal = torch.ones(seq_len, seq_len, dtype=torch.bool, device=input_ids.device).tril()
        key_padding = input_ids.ne(0)
        attention_mask = causal.unsqueeze(0).unsqueeze(0) & key_padding[:, None, None, :]
        for block in self.blocks:
            hidden = block(hidden, attention_mask)
        hidden = self.norm(hidden)
        return self.lm_head(hidden)


@dataclass
class ShardedStateSummary:
    tensor_ranked_keys: set[str]
    row_parallel_keys: set[str]
    column_parallel_keys: set[str]
    replicated_keys: set[str]


def sharding_summary(state: dict[str, torch.Tensor], tensor_parallel: bool) -> ShardedStateSummary:
    if not tensor_parallel:
        return ShardedStateSummary(set(), set(), set(), set(state))
    column: set[str] = set()
    row: set[str] = set()
    for key in state:
        if key.endswith(("q_proj.weight", "k_proj.weight", "v_proj.weight", "fc1.weight", "fc1.bias")):
            column.add(key)
        elif key.endswith(("out_proj.weight", "fc2.weight")):
            row.add(key)
    sharded = column | row
    replicated = set(state) - sharded
    return ShardedStateSummary(sharded, row, column, replicated)


def load_full_state_into_model(
    model: TransformerLM,
    full_state: dict[str, torch.Tensor],
    *,
    rank: int = 0,
    world_size: int = 1,
    tensor_parallel: bool = False,
) -> None:
    target = model.state_dict()
    summary = sharding_summary(full_state, tensor_parallel)
    converted: dict[str, torch.Tensor] = {}
    for key, full_value in full_state.items():
        if key not in target:
            raise KeyError(f"unexpected state key {key}")
        expected_shape = tuple(target[key].shape)
        if key in summary.column_parallel_keys:
            per_partition = full_value.shape[0] // world_size
            start = rank * per_partition
            value = full_value[start : start + per_partition]
        elif key in summary.row_parallel_keys:
            per_partition = full_value.shape[1] // world_size
            start = rank * per_partition
            value = full_value[:, start : start + per_partition]
        else:
            value = full_value
        if tuple(value.shape) != expected_shape:
            raise ValueError(f"shape mismatch for {key}: {tuple(value.shape)} != {expected_shape}")
        converted[key] = value.detach().clone()
    model.load_state_dict(converted, strict=True)


def build_model(
    config: TransformerConfig,
    *,
    seed: int | None = None,
    rank: int = 0,
    world_size: int = 1,
    tensor_parallel: bool = False,
) -> TransformerLM:
    if tensor_parallel:
        config.validate_tensor_parallel(world_size)
    if seed is not None:
        torch.manual_seed(seed)
    return TransformerLM(
        config,
        rank=rank,
        world_size=world_size,
        tensor_parallel=tensor_parallel,
    )


def masked_lm_loss(
    logits: torch.Tensor,
    labels: torch.Tensor,
    reduction: str = "mean",
) -> torch.Tensor:
    return F.cross_entropy(
        logits.reshape(-1, logits.shape[-1]),
        labels.reshape(-1),
        ignore_index=-100,
        reduction=reduction,
    )


def create_initial_snapshot(
    model_config: dict,
    output_dir: str | Path,
    seed: int,
) -> dict:
    output_dir = Path(output_dir)
    ensure_dir(output_dir)
    config = TransformerConfig.from_dict(model_config["architecture"])
    model = build_model(config, seed=seed)
    state = {key: value.detach().clone() for key, value in model.state_dict().items()}
    state_hash = tensor_state_hash(state)
    checkpoint = {
        "format_version": 1,
        "seed": seed,
        "model_config": model_config,
        "state_dict": state,
        "state_hash": state_hash,
    }
    torch.save(checkpoint, output_dir / "initial_model.pt")
    write_json(
        output_dir / "initial_model.json",
        {
            "seed": seed,
            "state_hash": state_hash,
            "model_config": model_config,
            "checkpoint": str(output_dir / "initial_model.pt"),
        },
    )
    return checkpoint


def load_initial_snapshot(path: str | Path) -> dict:
    checkpoint = torch.load(path, map_location="cpu", weights_only=False)
    actual_hash = tensor_state_hash(checkpoint["state_dict"])
    if actual_hash != checkpoint["state_hash"]:
        raise ValueError("initial parameter snapshot hash mismatch")
    return checkpoint


def load_model_config(data_dir: str | Path) -> dict:
    return read_json(Path(data_dir) / "configs" / "model_config.json")
