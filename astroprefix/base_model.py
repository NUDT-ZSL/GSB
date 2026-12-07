"""A small frozen Transformer base model with deterministic initialization."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import torch
from torch import nn

from .config import (
    MAX_PREFIX_LENGTH,
    read_json,
    results_dir,
    sha256_json,
    write_json,
)
from .tokenizer import CharTokenizer

BASE_VERSION = "1.0.0"


@dataclass(frozen=True)
class BaseConfig:
    hidden_size: int = 64
    num_layers: int = 2
    num_heads: int = 4
    feedforward_size: int = 128
    max_positions: int = MAX_PREFIX_LENGTH + 96
    vocab_size: int = 0
    initialization_seed: int = 8675309


class TinyBaseLM(nn.Module):
    def __init__(self, config: BaseConfig):
        super().__init__()
        self.config = config
        self.token_embedding = nn.Embedding(config.vocab_size, config.hidden_size)
        self.position_embedding = nn.Embedding(config.max_positions, config.hidden_size)
        layer = nn.TransformerEncoderLayer(
            d_model=config.hidden_size,
            nhead=config.num_heads,
            dim_feedforward=config.feedforward_size,
            dropout=0.0,
            activation="gelu",
            batch_first=True,
            norm_first=True,
        )
        self.encoder = nn.TransformerEncoder(
            layer,
            num_layers=config.num_layers,
            enable_nested_tensor=False,
        )
        self.final_norm = nn.LayerNorm(config.hidden_size)

    def forward(
        self,
        inputs_embeds: torch.Tensor,
        position_ids: torch.Tensor,
        padding_mask: torch.Tensor,
    ) -> torch.Tensor:
        hidden = inputs_embeds + self.position_embedding(position_ids)
        hidden = self.encoder(hidden, src_key_padding_mask=padding_mask)
        return self.final_norm(hidden)


def freeze_base(model: nn.Module) -> None:
    for parameter in model.parameters():
        parameter.requires_grad_(False)
    model.eval()


def parameter_arrays(model: nn.Module) -> dict[str, torch.Tensor]:
    return {
        name: parameter.detach().to(device="cpu").clone()
        for name, parameter in model.named_parameters()
    }


def parameter_fingerprint(model: nn.Module) -> str:
    digest = hashlib.sha256()
    for name, parameter in sorted(model.named_parameters()):
        tensor = parameter.detach().to(device="cpu", dtype=torch.float32).contiguous()
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(tuple(tensor.shape)).encode("ascii"))
        digest.update(b"\0")
        digest.update(tensor.numpy().tobytes(order="C"))
        digest.update(b"\0")
    return digest.hexdigest()


def maximum_parameter_delta(
    snapshot: dict[str, torch.Tensor],
    model: nn.Module,
) -> float:
    maximum = 0.0
    for name, parameter in model.named_parameters():
        current = parameter.detach().to(device="cpu")
        delta = (current - snapshot[name]).abs().max().item()
        maximum = max(maximum, float(delta))
    return maximum


def count_changed_elements(
    snapshot: dict[str, torch.Tensor],
    model: nn.Module,
) -> int:
    changed = 0
    for name, parameter in model.named_parameters():
        current = parameter.detach().to(device="cpu")
        changed += int((current != snapshot[name]).sum().item())
    return changed


def base_artifact_paths(seed: int, workspace: Path | None = None) -> tuple[Path, Path]:
    root = results_dir(workspace) / "base_models"
    return (
        root / f"base_model.seed-{seed}.pt",
        root / f"base_manifest.seed-{seed}.json",
    )


def ensure_base_model(
    seed: int,
    tokenizer: CharTokenizer,
    workspace: Path | None = None,
) -> tuple[TinyBaseLM, dict[str, Any]]:
    checkpoint_path, manifest_path = base_artifact_paths(seed, workspace)
    config = BaseConfig(vocab_size=tokenizer.vocab_size)
    config_payload = asdict(config)
    tokenizer_fingerprint = tokenizer.fingerprint
    manifest_core = {
        "base_version": BASE_VERSION,
        "seed": seed,
        "config": config_payload,
        "tokenizer_fingerprint": tokenizer_fingerprint,
    }
    expected_manifest_fingerprint = sha256_json(manifest_core)

    if checkpoint_path.exists() and manifest_path.exists():
        manifest = read_json(manifest_path)
        if manifest.get("manifest_sha256") != expected_manifest_fingerprint:
            raise RuntimeError(
                "Base model manifest does not match the current tokenizer or seed; "
                "delete the base model artifacts to rebuild them."
            )
        state = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
        model = TinyBaseLM(config)
        model.load_state_dict(state)
        freeze_base(model)
        fingerprint = parameter_fingerprint(model)
        if fingerprint != manifest["parameter_fingerprint"]:
            raise RuntimeError("Frozen base model checkpoint fingerprint mismatch")
        return model, manifest

    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(seed + config.initialization_seed)
    model = TinyBaseLM(config)
    freeze_base(model)
    fingerprint = parameter_fingerprint(model)
    torch.save(model.state_dict(), checkpoint_path)
    manifest = {
        **manifest_core,
        "parameter_fingerprint": fingerprint,
        "parameter_count": sum(
            parameter.numel() for parameter in model.parameters()
        ),
        "requires_grad_any": any(
            parameter.requires_grad for parameter in model.parameters()
        ),
        "checkpoint_path": str(
            checkpoint_path.relative_to(checkpoint_path.parent.parent.parent)
        ),
    }
    manifest["manifest_sha256"] = expected_manifest_fingerprint
    write_json(manifest_path, manifest)
    return model, manifest

