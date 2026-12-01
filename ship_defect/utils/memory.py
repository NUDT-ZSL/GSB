"""分层显存计量。

纯 NumPy 环境没有真实 GPU 显存，这里按 float32 张量的元素数做确定性的
显存记账：

* ``reserve``   登记一块在一段时间内持续占用的张量（如反向需保存的张量）；
* ``release``   释放该张量；
* ``note_temp`` 登记一块瞬时张量（前向/反向计算中的中间结果），瞬时张量
  与当前仍保留的张量之和更新峰值。

每一层各自持有一个 :class:`LayerMemoryTracker`，训练器再汇总全局峰值，
从而能输出“各层显存明细”。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

BYTES_PER_FLOAT32 = 4


def nbytes(shape) -> int:
    """给定形状的 float32 张量字节数。"""
    elements = 1
    for dim in shape:
        elements *= int(dim)
    return elements * BYTES_PER_FLOAT32


def shape_bytes(shape, itemsize: int = BYTES_PER_FLOAT32) -> int:
    elements = 1
    for dim in shape:
        elements *= int(dim)
    return elements * itemsize


@dataclass
class LayerMemoryTracker:
    layer: str
    _retained: dict = field(default_factory=dict)
    forward_peak: int = 0
    backward_peak: int = 0
    saved_bytes: int = 0
    saved_peak: int = 0
    _retained_bytes: int = 0

    def _snapshot_peak(self, phase: str, temp_bytes: int = 0) -> None:
        total = self._retained_bytes + temp_bytes
        if phase == "forward":
            self.forward_peak = max(self.forward_peak, total)
        else:
            self.backward_peak = max(self.backward_peak, total)

    def reserve(self, name: str, shape, phase: str = "forward",
                itemsize: int = BYTES_PER_FLOAT32) -> int:
        """登记一块需要跨阶段保留的张量（典型：反向保存张量）。"""
        size = shape_bytes(shape, itemsize)
        if name in self._retained:
            self._retained_bytes -= self._retained[name]
        self._retained[name] = size
        self._retained_bytes += size
        self.saved_bytes = self._retained_bytes
        self.saved_peak = max(self.saved_peak, self._retained_bytes)
        self._snapshot_peak(phase)
        return size

    def release(self, name: str) -> None:
        size = self._retained.pop(name, 0)
        self._retained_bytes -= size
        self.saved_bytes = self._retained_bytes

    def note_temp(self, shape, phase: str = "forward",
                  itemsize: int = BYTES_PER_FLOAT32) -> int:
        """登记一块瞬时张量并更新当前阶段峰值。"""
        size = shape_bytes(shape, itemsize)
        self._snapshot_peak(phase, size)
        return size

    def enter_phase(self, phase: str) -> None:
        """阶段切换：用当前仍保留的张量建立该阶段的峰值基线。"""
        self._snapshot_peak(phase)

    @property
    def peak_bytes(self) -> int:
        return max(self.forward_peak, self.backward_peak)

    def to_dict(self) -> dict:
        return {
            "layer": self.layer,
            "forward_peak_bytes": self.forward_peak,
            "backward_peak_bytes": self.backward_peak,
            "saved_tensors_peak_bytes": self.saved_peak,
            "saved_tensors_final_bytes": self.saved_bytes,
            "peak_bytes": self.peak_bytes,
        }


class MemoryBook:
    """汇总多层的显存账，并支持预算检查。"""

    def __init__(self):
        self.trackers: dict[str, LayerMemoryTracker] = {}

    def tracker(self, layer: str) -> LayerMemoryTracker:
        if layer not in self.trackers:
            self.trackers[layer] = LayerMemoryTracker(layer)
        return self.trackers[layer]

    def layer_report(self) -> list[dict]:
        return [self.trackers[name].to_dict() for name in sorted(self.trackers)]

    def total_peak(self) -> int:
        return sum(t.peak_bytes for t in self.trackers.values())

    def total_backward_peak(self) -> int:
        return sum(t.backward_peak for t in self.trackers.values())

    def total_saved_peak(self) -> int:
        return sum(t.saved_peak for t in self.trackers.values())


def estimate_attention_bytes(
    batch: int,
    seq_len: int,
    d_model: int,
    block_size: int,
    window_blocks: int,
    n_global: int,
    n_defect: int,
    mode: str,
) -> dict:
    """预估单个注意力层在给定 batch 下的显存需求（字节）。

    全注意力模式按完整 ``B x L x L`` 分数矩阵记账；稀疏模式只对实际连接
    的块对记账，因此随分块大小/窗口大小变化，可直接用于预算检查。
    """
    n_blocks = int(np.ceil(seq_len / block_size))
    global_blocks = int(np.ceil(max(n_global, 0) / block_size)) if n_global else 0
    defect_blocks = int(np.ceil(max(n_defect, 0) / block_size)) if n_defect else 0
    special_blocks = global_blocks + defect_blocks
    if mode == "full":
        connected_pairs = n_blocks * n_blocks
    else:
        connected_pairs = 0
        for qb in range(n_blocks):
            lo = max(0, qb - window_blocks)
            hi = min(n_blocks, qb + window_blocks + 1)
            connected_pairs += (hi - lo) + special_blocks
    # Q/K/V、分数块、权重块、输出：分数/权重是注意力的显存大头。
    qkv = 3 * nbytes((batch, seq_len, d_model))
    scores = connected_pairs * nbytes((batch, block_size, block_size))
    weights = scores
    out = nbytes((batch, seq_len, d_model))
    softmax_stats = 2 * nbytes((batch, seq_len))
    return {
        "connected_block_pairs": connected_pairs,
        "qkv_bytes": qkv,
        "score_bytes": scores,
        "weight_bytes": weights,
        "output_bytes": out,
        "stats_bytes": softmax_stats,
        "peak_bytes": qkv + scores + weights + out + softmax_stats,
    }
