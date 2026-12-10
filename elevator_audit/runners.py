"""全序列参考与窗口分段运行器。

关键不变量：
- 三种运行器共享同一份模型权重、同一份预处理输入；
- 窗口分段只是把时间维按任意切点拆开，把上一段末尾的 GRU 隐藏状态
  原样作为下一段的初始 carry，因此数学上与整段一次推演等价；
- 训练（梯度）运行器默认跨窗口保留 autograd 图，得到与全序列参考
  完全相同的梯度；``detach_carry=True`` 则为截断 BPTT，仅用于演示
  窗口续接错误会如何被审计捕获。
"""

from __future__ import annotations

from dataclasses import dataclass

import torch

from .data import TelemetryBatch, cached_preprocess, deterministic_targets
from .model import ElevatorGRU, clone_gradients, zero_gradients


@dataclass
class WindowRun:
    """一次分段推演的产物。"""

    preds: torch.Tensor                  # (B,T)，无效位置不参与比对
    boundaries: list[int]                # 窗口切点（切点 k 表示 k-1 与 k 相邻）
    snapshots: dict[int, torch.Tensor]   # 切点 -> 该位置之前的 carry


def window_schedule(max_steps: int, window_size: int) -> list[int]:
    """返回窗口切点列表，例如 T=20, w=8 -> [8, 16, 20]。"""
    if max_steps == 0 or window_size <= 0:
        return []
    cuts = list(range(window_size, max_steps, window_size))
    cuts.append(max_steps)
    return cuts


def irregular_window_schedule(max_steps: int, seed: int) -> list[int]:
    """非等长窗口切点，覆盖"长度不等的窗口"业务场景。"""
    g = torch.Generator().manual_seed(seed)
    cuts, cursor = [], 0
    while cursor < max_steps:
        step = int(torch.randint(3, 19, (1,), generator=g).item())
        cursor = min(cursor + step, max_steps)
        cuts.append(cursor)
        if cursor == max_steps:
            break
    return cuts


def reference_forward(model: ElevatorGRU, batch: TelemetryBatch):
    """整条序列一次推演（独立参考路径）。"""
    x = cached_preprocess(batch)
    carry = model.zero_carry(batch.batch_size)
    preds, final_carry = model(x, carry)
    return preds.detach(), final_carry.detach()


def prefix_carry_reference(model: ElevatorGRU, batch: TelemetryBatch, cut: int) -> torch.Tensor:
    """全序列路径在切点 cut 处的 carry（快照凭据的独立复核）。

    与窗口分段路径共用同一套有效位掩码混合规则，保证两条代码路径
    在切点上的 carry 逐元素可比。
    """
    x = cached_preprocess(batch)
    carry = model.zero_carry(batch.batch_size)
    if cut == 0:
        return carry
    valid = batch.valid[:, :cut]
    for step in range(cut):
        _, step_carry = model.gru(x[:, step: step + 1, :], carry)
        keep = valid[:, step].view(1, -1, 1).to(step_carry.dtype)
        carry = step_carry * keep + carry * (1.0 - keep)
    return carry.detach()


def _carry_at_window_end(model, x_window, carry_in, valid_window) -> torch.Tensor:
    """窗口末尾 carry = 每条序列在窗口内最后有效位置的多层隐藏状态。

    GRU 在零输入下仍会被偏置门更新，不能靠零输入冻结状态；这里逐时间步
    用有效位掩码混合：有效位置采用 GRU 推进后的新状态，无效位置保留上一
    位置 carry。路径与全序列参考共用同一个批量 GRU 内核，尚未开始的行
    保持零 carry，已结束的行停留在最后有效位置，跨窗口续接不产生台阶。
    """
    carry = carry_in
    for step in range(x_window.shape[1]):
        _, step_carry = model.gru(x_window[:, step: step + 1, :], carry)
        keep = valid_window[:, step].view(1, -1, 1).to(step_carry.dtype)
        carry = step_carry * keep + carry * (1.0 - keep)
    return carry


def windowed_forward(
    model: ElevatorGRU,
    batch: TelemetryBatch,
    cuts: list[int],
    *,
    snapshots: bool = True,
    corrupt_carry: bool = False,
) -> WindowRun:
    """携带隐藏状态按给定切点分段推演。

    corrupt_carry=True 时在每个边界注入零状态，模拟平台上窗口续接
    丢失隐藏状态的故障，供审计能力做"能发现错位"的反向验证。
    """
    x = cached_preprocess(batch)
    batch_size, max_steps, _ = x.shape
    preds = torch.zeros(batch_size, max_steps, dtype=torch.float64)
    carry = model.zero_carry(batch_size)
    snapshot_map: dict[int, torch.Tensor] = {0: carry.detach().clone()}
    start = 0
    for cut in cuts:
        x_window = x[:, start:cut, :]
        valid_window = batch.valid[:, start:cut]
        if corrupt_carry and start > 0:
            carry = model.zero_carry(batch_size)
        window_preds, final_carry = model(x_window, carry)
        preds[:, start:cut] = window_preds.detach()
        carry = _carry_at_window_end(model, x_window, carry, valid_window)
        start = cut
        if snapshots:
            snapshot_map[cut] = carry.detach().clone()
    return WindowRun(preds=preds, boundaries=list(cuts), snapshots=snapshot_map)


def resume_from_snapshot(model: ElevatorGRU, batch: TelemetryBatch, cut: int, carry: torch.Tensor):
    """从快照 carry 恢复，仅推演 cut 之后的位置，返回完整长度的预测张量。"""
    x = cached_preprocess(batch)
    batch_size, max_steps, _ = x.shape
    preds = torch.zeros(batch_size, max_steps, dtype=torch.float64)
    if cut < max_steps:
        later_preds, _ = model(x[:, cut:, :], carry)
        preds[:, cut:] = later_preds.detach()
    return preds


def _masked_scaled_loss(preds, targets, valid) -> torch.Tensor:
    """有效位置均方误差；无效位置（含空序列填充）不参与。"""
    valid_count = int(valid.sum().item())
    if valid_count == 0:
        return preds.sum() * 0.0
    sq_err = ((preds - targets) ** 2).where(valid, torch.zeros_like(preds))
    return sq_err.sum() / valid_count


def reference_gradients(model: ElevatorGRU, batch: TelemetryBatch) -> dict[str, torch.Tensor]:
    """全序列一次前向 + 反向得到的参考梯度。"""
    model.train()
    zero_gradients(model)
    x = cached_preprocess(batch)
    carry = model.zero_carry(batch.batch_size)
    preds, _ = model(x, carry)
    loss = _masked_scaled_loss(preds, deterministic_targets(batch), batch.valid)
    loss.backward()
    grads = clone_gradients(model)
    model.eval()
    return grads


def windowed_gradients(
    model: ElevatorGRU,
    batch: TelemetryBatch,
    cuts: list[int],
    microbatch_rows: int | None = None,
    *,
    detach_carry: bool = False,
) -> dict[str, torch.Tensor]:
    """分段训练：窗口间携带 carry，微批次按行切分并按有效步数加权累积。

    默认保留跨窗口 autograd 图（detach_carry=False），梯度与全序列参考
    数学等价；微批次损失按各自有效步数占比缩放，保证求和后等于整批损失。
    """
    model.train()
    zero_gradients(model)
    targets = deterministic_targets(batch)
    total_valid = max(batch.valid_step_count(), 1)
    rows = batch.batch_size
    micro = microbatch_rows or rows
    row_groups = [slice(i, min(i + micro, rows)) for i in range(0, rows, micro)]

    for group in row_groups:
        sub = TelemetryBatch(
            values=batch.values[group],
            valid=batch.valid[group],
            missing=batch.missing[group],
            lengths=batch.lengths[group],
            seq_ids=batch.seq_ids[group],
        )
        if sub.valid_step_count() == 0:
            # 空序列批次没有有效损失，不产生梯度贡献
            continue
        x = cached_preprocess(sub)
        carry = model.zero_carry(sub.batch_size)
        start = 0
        group_loss = x.new_zeros(())
        for cut in cuts:
            window_preds, final_carry = model(x[:, start:cut, :], carry)
            target_window = targets[group, start:cut]
            valid_window = sub.valid[:, start:cut]
            valid_count = int(valid_window.sum().item())
            if valid_count:
                window_loss = (
                    ((window_preds - target_window) ** 2)
                    .where(valid_window, torch.zeros_like(window_preds))
                    .sum()
                )
                group_loss = group_loss + window_loss / total_valid
            carry = final_carry
            if detach_carry:
                carry = carry.detach()
            start = cut
        group_loss.backward()

    grads = clone_gradients(model)
    model.eval()
    return grads
