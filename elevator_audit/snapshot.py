"""跨窗口隐藏状态快照与稳定续推凭据。"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import torch

from .data import TelemetryBatch, cached_preprocess
from .model import ElevatorGRU, fingerprint_model


def input_fingerprint(batch: TelemetryBatch) -> str:
    hasher = hashlib.sha256()
    hasher.update(cached_preprocess(batch).numpy().tobytes())
    hasher.update(batch.valid.numpy().tobytes())
    return hasher.hexdigest()


def tensor_fingerprint(tensor: torch.Tensor) -> str:
    return hashlib.sha256(tensor.detach().contiguous().numpy().tobytes()).hexdigest()


@dataclass
class StateSnapshot:
    """可作为后续批次推演起点的隐藏状态凭据。"""

    cut: int
    carry: torch.Tensor
    model_fingerprint: str
    input_fingerprint: str
    carry_fingerprint: str
    seq_ids: list

    def as_metadata(self) -> dict:
        return {
            "cut": self.cut,
            "shape": list(self.carry.shape),
            "dtype": str(self.carry.dtype),
            "model_fingerprint": self.model_fingerprint,
            "input_fingerprint": self.input_fingerprint,
            "carry_fingerprint": self.carry_fingerprint,
            "seq_ids": self.seq_ids,
        }


def take_snapshot(model: ElevatorGRU, batch: TelemetryBatch,
                  cut: int, carry: torch.Tensor) -> StateSnapshot:
    return StateSnapshot(
        cut=cut,
        carry=carry.detach().clone(),
        model_fingerprint=fingerprint_model(model),
        input_fingerprint=input_fingerprint(batch),
        carry_fingerprint=tensor_fingerprint(carry),
        seq_ids=list(batch.seq_ids),
    )


def snapshots_elementwise_stable(first: StateSnapshot, second: StateSnapshot) -> bool:
    """同一输入上重复取得的快照须逐元素稳定（精确相等，不设容忍）。"""
    return (
        first.cut == second.cut
        and first.carry_fingerprint == second.carry_fingerprint
        and torch.equal(first.carry, second.carry)
    )


def save_snapshot(snapshot: StateSnapshot, path: str) -> None:
    torch.save(
        {
            "metadata": snapshot.as_metadata(),
            "carry": snapshot.carry,
        },
        path,
    )


def load_snapshot(path: str) -> StateSnapshot:
    blob = torch.load(path, map_location="cpu", weights_only=False)
    meta = blob["metadata"]
    return StateSnapshot(
        cut=meta["cut"],
        carry=blob["carry"],
        model_fingerprint=meta["model_fingerprint"],
        input_fingerprint=meta["input_fingerprint"],
        carry_fingerprint=meta["carry_fingerprint"],
        seq_ids=meta["seq_ids"],
    )
