"""可携带隐藏状态跨窗口续接的 GRU 推演模型。"""

from __future__ import annotations

import hashlib

import torch
from torch import nn

from .config import AuditConfig


class ElevatorGRU(nn.Module):
    """双层 GRU + 线性输出头，逐位置输出一个标量健康度推演值。

    全序列参考与窗口分段运行器共用同一结构与同一份权重，
    差异只在调用方式（一次整段 vs. 携带 carry 分段）。
    """

    def __init__(self, cfg: AuditConfig):
        super().__init__()
        self.cfg = cfg
        model_input = cfg.input_channels * 2  # 原始通道 + 观测指示位
        self.gru = nn.GRU(
            input_size=model_input,
            hidden_size=cfg.hidden_size,
            num_layers=cfg.num_layers,
            batch_first=True,
        )
        self.head = nn.Linear(cfg.hidden_size, 1)

    def forward(self, x: torch.Tensor, carry: torch.Tensor | None = None):
        seq_out, new_carry = self.gru(x, carry)
        preds = self.head(seq_out).squeeze(-1)
        return preds, new_carry

    def zero_carry(self, batch_size: int, device=None, dtype=torch.float64) -> torch.Tensor:
        return torch.zeros(
            self.cfg.num_layers,
            batch_size,
            self.cfg.hidden_size,
            device=device or self.head.weight.device,
            dtype=dtype,
        )


def build_model(cfg: AuditConfig) -> ElevatorGRU:
    """按固定种子确定性构建模型，保证参考与各次审计可重复。"""
    generator = torch.Generator().manual_seed(cfg.seed)
    model = ElevatorGRU(cfg).double()
    for param in model.parameters():
        param.data = torch.randn(
            param.shape, generator=generator, dtype=torch.float64
        ) * (1.0 / max(param.shape[-1], 1) ** 0.5)
    model.eval()
    return model


def fingerprint_model(model: ElevatorGRU) -> str:
    """对权重做 SHA-256 指纹，写入审计报告与快照凭据。"""
    hasher = hashlib.sha256()
    for name, param in model.state_dict().items():
        hasher.update(name.encode())
        hasher.update(param.detach().cpu().numpy().tobytes())
    return hasher.hexdigest()


def clone_gradients(model: ElevatorGRU) -> dict[str, torch.Tensor]:
    return {
        name: (p.grad.detach().clone() if p.grad is not None
               else torch.zeros_like(p))
        for name, p in model.named_parameters()
    }


def zero_gradients(model: ElevatorGRU) -> None:
    model.zero_grad(set_to_none=True)
