from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any


@dataclasses.dataclass(frozen=True)
class RunConfig:
    seed: int = 20261212
    vocab_version: str = "field-vocab-v1"
    split_id: str = "fixed-sentence-split-v1"
    pack_length: int = 256
    param_tier: str = "cpu-small"
    d_model: int = 64
    n_layers: int = 2
    n_heads: int = 4
    d_ff: int = 128
    dropout: float = 0.0
    batch_windows: int = 16
    max_steps: int = 220
    lr: float = 2.2e-3
    train_backbone: bool = True
    new_loss_weight: float = 4.0
    new_row_lr_multiplier: float = 5.0
    backbone_weight_decay: float = 0.01
    grad_clip: float = 1.0
    warmup_steps: int = 24
    torch_threads: int = 4
    eval_batch_entries: int = 8
    holdout_ratio: float = 0.10

    new_acc_floor: float = 0.60
    old_drop_max: float = 0.03
    update_eps: float = 1e-6
    old_change_eps: float = 0.05
    old_changed_ratio_max: float = 0.05
    loss_rel_tol: float = 1e-4
    stability_delta_max: float = 0.02
    small_stratum_min_words: int = 20
    small_stratum_min_targets: int = 20

    time_limit_seconds: float = 11 * 60
    rss_limit_mib: float = 560.0
    fast_time_limit_seconds: float = 7 * 60
    relaxed_rss_limit_mib: float = 720.0
    low_rss_limit_mib: float = 380.0
    low_time_limit_seconds: float = 14 * 60

    pad_id: int = 0
    bos_id: int = 1
    eos_id: int = 2
    unk_id: int = 3

    def model_config(self) -> dict[str, Any]:
        return {
            "d_model": self.d_model,
            "n_layers": self.n_layers,
            "n_heads": self.n_heads,
            "d_ff": self.d_ff,
            "dropout": self.dropout,
            "max_seq_len": self.pack_length,
            "pad_id": self.pad_id,
            "bos_id": self.bos_id,
            "eos_id": self.eos_id,
            "unk_id": self.unk_id,
            "param_tier": self.param_tier,
        }

    def identity(self) -> dict[str, Any]:
        return {
            "vocab_version": self.vocab_version,
            "split_id": self.split_id,
            "pack_length": self.pack_length,
            "param_tier": self.param_tier,
            "seed": self.seed,
            "model_config": self.model_config(),
            "train_config": {
                "max_steps": self.max_steps,
                "lr": self.lr,
                "batch_windows": self.batch_windows,
                "warmup_steps": self.warmup_steps,
                "grad_clip": self.grad_clip,
            },
        }

    def hash(self) -> str:
        raw = json.dumps(self.identity(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def identity_key(self) -> str:
        return (
            f"{self.vocab_version}__{self.split_id[:24]}__p{self.pack_length}"
            f"__{self.param_tier}__cfg{self.hash()}"
        )

    @classmethod
    def from_json(cls, path: str | Path) -> "RunConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        allowed = {field.name for field in dataclasses.fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in allowed})

    def write_json(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(dataclasses.asdict(self), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
