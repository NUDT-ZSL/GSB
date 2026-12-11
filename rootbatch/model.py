"""株型判别模型的两套等价实现。

数学口径（两条路径完全一致）::

    xn   = (raw_features - mean) / std            # 逐位置标准化
    h    = ReLU(xn @ W_enc.T + b_enc)             # 逐位置编码
    u    = h @ w_score + b_score                  # 逐位置计权打分
    w    = softplus(u)                            # 逐有效位置计权中间量
    alpha= w / sum(w)                             # 序列内归一化注意力
    z    = sum_t alpha_t h_t                      # 掩码池化
    logits = z @ W_cls.T + b_cls                  # 株型类别 logits
    probs = softmax(logits)

零有效观测序列没有位置：使用参数束中的站点先验 ``empty_logits``，
不做零向量均值，因此不会出现“概率明显偏低/被静默剔除”。

Torch 窗口批算把每个窗口的序列堆成 ``(K, T, F)``，填充槽先写入
``pad_value`` 再乘以有效掩码：填充分量在进入编码器之前被清零，
且所有池化/计权只在有效位置上求和，故结果与 ``pad_value`` 取值无关。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .bundle import ModelBundle
from .schema import N_FEATURES, SequenceRecord


def softmax_np(logits: np.ndarray) -> np.ndarray:
    shifted = np.asarray(logits, dtype=np.float64) - float(np.max(logits))
    exp_values = np.exp(shifted)
    total = float(np.sum(exp_values))
    if total <= 0 or not np.isfinite(total):
        return np.full_like(exp_values, 1.0 / exp_values.shape[0])
    return exp_values / total


def softplus_np(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    return np.log1p(np.exp(-np.abs(values))) + np.maximum(values, 0.0)


@dataclass
class SequenceOutput:
    """单条序列的判别结果（内核与参照共用结构）。"""

    sequence_id: str
    class_code: int
    probs: np.ndarray
    confidence: float
    score: np.ndarray       # 每个有效位置的 u
    weight: np.ndarray      # 每个有效位置的 w = softplus(u)（计权中间量）
    attention: np.ndarray   # 每个有效位置的归一化权重 alpha
    weight_sum: float
    valid_count: int

    def to_reference_row(self) -> dict:
        return {
            "sequence_id": self.sequence_id,
            "class_code": int(self.class_code),
            "probabilities": [float(value) for value in self.probs],
            "confidence": float(self.confidence),
            "valid_positions": int(self.valid_count),
            "weight_sum": float(self.weight_sum),
        }


def forward_sequence_np(features_raw: np.ndarray, bundle: ModelBundle,
                        sequence_id: str = "") -> SequenceOutput:
    """逐条独立前向（NumPy 参照路径）：一次只处理一条序列的有效位置。"""
    raw = np.asarray(features_raw, dtype=np.float64)
    if raw.ndim != 2 or raw.shape[1] != N_FEATURES:
        raise ValueError(f"特征矩阵形状非法: {raw.shape}")
    length = int(raw.shape[0])
    if length == 0:
        probs = softmax_np(bundle.empty_logits)
        class_code = int(np.argmax(probs))
        return SequenceOutput(
            sequence_id=sequence_id,
            class_code=class_code,
            probs=probs,
            confidence=float(probs[class_code]),
            score=np.zeros(0, dtype=np.float64),
            weight=np.zeros(0, dtype=np.float64),
            attention=np.zeros(0, dtype=np.float64),
            weight_sum=0.0,
            valid_count=0,
        )

    normalized = (raw - bundle.mean) / bundle.std
    hidden = np.maximum(normalized @ bundle.enc_weight.T + bundle.enc_bias, 0.0)
    score = hidden @ bundle.score_weight + bundle.score_bias
    weight = softplus_np(score)
    weight_sum = float(np.sum(weight))
    attention = weight / weight_sum
    pooled = attention @ hidden
    logits = pooled @ bundle.cls_weight.T + bundle.cls_bias
    probs = softmax_np(logits)
    class_code = int(np.argmax(probs))
    return SequenceOutput(
        sequence_id=sequence_id,
        class_code=class_code,
        probs=probs,
        confidence=float(probs[class_code]),
        score=score,
        weight=weight,
        attention=attention,
        weight_sum=weight_sum,
        valid_count=length,
    )


class TorchDiscriminator:
    """持有已转换的 float64 权重，提供窗口批算与逐条 Torch 前向。"""

    def __init__(self, bundle: ModelBundle, threads: int = 4):
        import torch

        self.torch = torch
        torch.set_num_threads(max(1, int(threads)))
        self.bundle = bundle
        self.mean = torch.tensor(bundle.mean, dtype=torch.float64)
        self.std = torch.tensor(bundle.std, dtype=torch.float64)
        self.enc_weight = torch.tensor(bundle.enc_weight, dtype=torch.float64)
        self.enc_bias = torch.tensor(bundle.enc_bias, dtype=torch.float64)
        self.score_weight = torch.tensor(bundle.score_weight, dtype=torch.float64)
        self.score_bias = float(bundle.score_bias)
        self.cls_weight = torch.tensor(bundle.cls_weight, dtype=torch.float64)
        self.cls_bias = torch.tensor(bundle.cls_bias, dtype=torch.float64)
        self.empty_logits = torch.tensor(bundle.empty_logits, dtype=torch.float64)

    def discriminate(
        self, records: Sequence[SequenceRecord], pad_value: float = 0.0
    ) -> tuple[dict[str, SequenceOutput], dict[str, float]]:
        """对一组序列（通常是一个训练窗口）做掩码批算。

        返回 ``(sequence_id -> SequenceOutput, 窗口填充审计)``；
        审计含 ``pad_slots``、``pad_used_weight``（必须为 0）与
        ``pad_weighted_positions``（必须为 0）。
        """
        torch = self.torch
        records = list(records)
        audit = {"pad_slots": 0, "pad_used_weight": 0.0, "pad_weighted_positions": 0}
        if not records:
            return {}, audit

        lengths = [record.valid_count for record in records]
        width = max(lengths)
        count = len(records)
        if width == 0:
            outputs: dict[str, SequenceOutput] = {}
            for record in records:
                probs = self._softmax(self.empty_logits.detach().numpy())
                class_code = int(np.argmax(probs))
                outputs[record.sequence_id] = SequenceOutput(
                    sequence_id=record.sequence_id,
                    class_code=class_code,
                    probs=probs,
                    confidence=float(probs[class_code]),
                    score=np.zeros(0),
                    weight=np.zeros(0),
                    attention=np.zeros(0),
                    weight_sum=0.0,
                    valid_count=0,
                )
            audit["pad_slots"] = 0
            return outputs, audit

        padded = torch.full(
            (count, width, N_FEATURES), float(pad_value), dtype=torch.float64
        )
        mask = torch.zeros((count, width), dtype=torch.bool)
        for index, record in enumerate(records):
            matrix = record.feature_matrix()
            length = lengths[index]
            if length:
                padded[index, :length, :] = torch.tensor(matrix, dtype=torch.float64)
                mask[index, :length] = True

        mask_float = mask.to(torch.float64)
        normalized = ((padded - self.mean) / self.std) * mask_float.unsqueeze(-1)
        hidden = torch.relu(
            normalized @ self.enc_weight.T + self.enc_bias
        )
        score = hidden @ self.score_weight + self.score_bias
        weight_raw = torch.nn.functional.softplus(score)
        weight = weight_raw * mask_float
        denominator = weight.sum(dim=1)
        attention = torch.zeros_like(weight)
        nonempty = torch.tensor([length > 0 for length in lengths], dtype=torch.bool)
        attention[nonempty] = (
            weight[nonempty] / denominator[nonempty].unsqueeze(1)
        )
        pooled = (attention.unsqueeze(-1) * hidden).sum(dim=1)
        logits = pooled @ self.cls_weight.T + self.cls_bias
        empty_rows = ~nonempty
        if bool(empty_rows.any()):
            logits[empty_rows] = self.empty_logits
        probs_tensor = torch.softmax(logits, dim=1)
        probs = probs_tensor.detach().cpu().numpy().astype(np.float64)
        weight_np = weight.detach().cpu().numpy().astype(np.float64)
        score_np = score.detach().cpu().numpy().astype(np.float64)
        attention_np = attention.detach().cpu().numpy().astype(np.float64)

        valid_weight_total = 0.0
        pad_weight_used = 0.0
        pad_weighted_positions = 0
        for index, length in enumerate(lengths):
            valid_weight_total += float(weight_np[index, :length].sum())
            if length < width:
                pad_slice = weight_np[index, length:]
                pad_weight_used += float(pad_slice.sum())
                pad_weighted_positions += int(np.count_nonzero(pad_slice))
            audit["pad_slots"] += width - length
        audit["pad_used_weight"] = pad_weight_used
        audit["pad_weighted_positions"] = pad_weighted_positions

        outputs = {}
        for index, record in enumerate(records):
            length = lengths[index]
            row_probs = probs[index]
            class_code = int(np.argmax(row_probs))
            outputs[record.sequence_id] = SequenceOutput(
                sequence_id=record.sequence_id,
                class_code=class_code,
                probs=row_probs.copy(),
                confidence=float(row_probs[class_code]),
                score=score_np[index, :length].copy(),
                weight=weight_np[index, :length].copy(),
                attention=attention_np[index, :length].copy(),
                weight_sum=float(weight_np[index, :length].sum()),
                valid_count=length,
            )
        return outputs, audit

    @staticmethod
    def _softmax(logits: np.ndarray) -> np.ndarray:
        return softmax_np(logits)
