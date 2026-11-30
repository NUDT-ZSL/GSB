"""参数量受控的小型指令微调基座模型（纯 CPU）。

结构：嵌入表 -> 位置嵌入 -> 前馈瓶颈层 -> 均值池化 -> 任务头。
``freeze_base=True`` 时嵌入与前馈（基座）冻结，仅任务头参与更新；
冻结状态会写入运行清单，复跑时按清单恢复同一冻结集合。
"""

from __future__ import annotations

import torch
from torch import nn


class SmallInstructionModel(nn.Module):
    def __init__(
        self,
        vocab_size: int,
        hidden_size: int = 64,
        bottleneck: int = 32,
        max_length: int = 48,
        num_classes: int = 6,
        dropout: float = 0.0,
    ):
        super().__init__()
        self.max_length = max_length
        self.hidden_size = hidden_size
        self.num_classes = num_classes

        self.token_embedding = nn.Embedding(vocab_size, hidden_size, padding_idx=0)
        self.position_embedding = nn.Embedding(max_length, hidden_size)
        self.feed_forward = nn.Sequential(
            nn.Linear(hidden_size, bottleneck),
            nn.Tanh(),
            nn.Linear(bottleneck, hidden_size),
        )
        self.dropout = nn.Dropout(dropout)
        self.task_head = nn.Linear(hidden_size, num_classes)

        for module in self.modules():
            if isinstance(module, nn.Linear):
                nn.init.xavier_uniform_(module.weight)
                nn.init.zeros_(module.bias)

    def base_parameters(self) -> list[nn.Parameter]:
        return [
            *self.token_embedding.parameters(),
            *self.position_embedding.parameters(),
            *self.feed_forward.parameters(),
        ]

    def head_parameters(self) -> list[nn.Parameter]:
        return list(self.task_head.parameters())

    def set_freeze(self, freeze_base: bool) -> list[str]:
        """配置基座冻结策略，返回参与训练的参数名。"""

        for param in self.base_parameters():
            param.requires_grad_(not freeze_base)
        for param in self.head_parameters():
            param.requires_grad_(True)
        return [name for name, param in self.named_parameters() if param.requires_grad]

    def encode(self, token_ids: torch.Tensor) -> torch.Tensor:
        batch_size, seq_len = token_ids.shape
        positions = torch.arange(seq_len, device=token_ids.device).unsqueeze(0).expand(batch_size, -1)
        mask = (token_ids != self.token_embedding.padding_idx).float().unsqueeze(-1)
        hidden = self.token_embedding(token_ids) + self.position_embedding(positions)
        hidden = self.feed_forward(hidden)
        pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1.0)
        return self.dropout(pooled)

    def forward(self, token_ids: torch.Tensor) -> torch.Tensor:
        return self.task_head(self.encode(token_ids))

    def trainable_parameter_names(self) -> list[str]:
        return [name for name, param in self.named_parameters() if param.requires_grad]


def count_parameters(model: nn.Module) -> dict[str, int]:
    total = sum(param.numel() for param in model.parameters())
    trainable = sum(param.numel() for param in model.parameters() if param.requires_grad)
    return {"total": total, "trainable": trainable, "frozen": total - trainable}
