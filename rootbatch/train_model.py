"""确定性训练出的小型株型判别模型。

训练使用与推理完全相同的掩码计权池化结构（见 ``model.py`` 公式），
固定种子、CPU float64、全批量 Adam；训练结果保存为 ``ModelBundle``，
Torch 窗口内核与 NumPy 逐条参照加载同一组权重。
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .bundle import CLASS_CODES, ModelBundle
from .generate import (
    CLASS_CENTROIDS,
    GENERATOR_SEED,
    RAW_MEAN,
    RAW_STD,
    build_record,
)
from .schema import FEATURE_NAMES

TRAIN_SEED = GENERATOR_SEED + 77
TRAIN_STEPS = 420
TRAIN_LR = 0.03
TRAIN_N_PER_CLASS = 170
MODEL_HIDDEN = 32


def build_training_corpus(seed: int = TRAIN_SEED) -> list[tuple[np.ndarray, int]]:
    """构造类条件训练语料：返回 (原始特征矩阵 (L,F), 类别)。"""
    import random

    rng = np.random.default_rng(seed)
    py_rng = random.Random(seed + 13)
    corpus: list[tuple[np.ndarray, int]] = []
    for cls in range(len(CLASS_CODES)):
        for index in range(TRAIN_N_PER_CLASS):
            # 大部分为常规长度，少量单观测与超长，覆盖池化边界。
            draw = rng.random()
            if draw < 0.06:
                length = 1
            elif draw < 0.12:
                length = int(rng.integers(180, 300))
            else:
                length = int(rng.integers(6, 150))
            record = build_record(
                rng, py_rng,
                sequence_id=f"TRAIN-{cls}-{index:04d}",
                box_id=f"RHIZO-B{(index % 6) + 1:02d}",
                plant_id=f"P-TRAIN-{cls}-{index}",
                cls=cls,
                valid_length=length,
                invalid_count=int(rng.integers(0, 2)) if rng.random() < 0.25 else 0,
            )
            features = np.asarray(
                [
                    [observation[name] for name in FEATURE_NAMES]
                    for observation in record["observations"]
                    if observation.get("valid", True)
                ],
                dtype=np.float64,
            )
            corpus.append((features, cls))
    rng.shuffle(corpus)
    return corpus


def train_bundle(
    *,
    seed: int = TRAIN_SEED,
    steps: int = TRAIN_STEPS,
    lr: float = TRAIN_LR,
    verbose: bool = False,
) -> tuple[ModelBundle, dict[str, Any]]:
    import torch

    torch.manual_seed(seed)
    np.random.seed(seed)
    corpus = build_training_corpus(seed)
    feature_count = len(FEATURE_NAMES)
    hidden = MODEL_HIDDEN
    class_count = len(CLASS_CODES)

    enc_weight = torch.tensor(
        np.random.default_rng(seed).normal(0.0, np.sqrt(2.0 / feature_count),
                                            size=(hidden, feature_count)),
        dtype=torch.float64, requires_grad=True,
    )
    enc_bias = torch.zeros(hidden, dtype=torch.float64, requires_grad=True)
    score_weight = torch.tensor(
        np.random.default_rng(seed + 1).normal(0.0, 0.3, size=hidden),
        dtype=torch.float64, requires_grad=True,
    )
    score_bias = torch.zeros(1, dtype=torch.float64, requires_grad=True)
    cls_weight = torch.tensor(
        np.random.default_rng(seed + 2).normal(0.0, 0.15, size=(class_count, hidden)),
        dtype=torch.float64, requires_grad=True,
    )
    cls_bias = torch.zeros(class_count, dtype=torch.float64, requires_grad=True)
    params = [enc_weight, enc_bias, score_weight, score_bias, cls_weight, cls_bias]
    optimizer = torch.optim.Adam(params, lr=lr)
    loss_fn = torch.nn.CrossEntropyLoss()

    lengths = [features.shape[0] for features, _ in corpus]
    width = max(lengths)
    batch_size = len(corpus)
    padded = torch.zeros((batch_size, width, feature_count), dtype=torch.float64)
    mask = torch.zeros((batch_size, width), dtype=torch.float64)
    labels = torch.zeros(batch_size, dtype=torch.long)
    for index, (features, cls) in enumerate(corpus):
        length = features.shape[0]
        padded[index, :length, :] = torch.tensor(features, dtype=torch.float64)
        mask[index, :length] = 1.0
        labels[index] = cls
    mean_t = torch.tensor(RAW_MEAN, dtype=torch.float64)
    std_t = torch.tensor(RAW_STD, dtype=torch.float64)

    last_loss = float("nan")
    for step in range(steps):
        optimizer.zero_grad()
        normalized = ((padded - mean_t) / std_t) * mask.unsqueeze(-1)
        hidden_state = torch.relu(normalized @ enc_weight.T + enc_bias)
        score = hidden_state @ score_weight + score_bias
        weight = torch.nn.functional.softplus(score) * mask
        denominator = weight.sum(dim=1, keepdim=True).clamp_min(1e-12)
        attention = weight / denominator
        pooled = (attention.unsqueeze(-1) * hidden_state).sum(dim=1)
        logits = pooled @ cls_weight.T + cls_bias
        loss = loss_fn(logits, labels)
        loss.backward()
        optimizer.step()
        last_loss = float(loss.detach())
        if verbose and (step % 60 == 0 or step == steps - 1):
            with torch.no_grad():
                predicted = torch.argmax(logits, dim=1)
                accuracy = float((predicted == labels).float().mean())
            print(f"[train_model] step={step:04d} loss={last_loss:.5f} train_acc={accuracy:.4f}")

    with torch.no_grad():
        normalized = ((padded - mean_t) / std_t) * mask.unsqueeze(-1)
        hidden_state = torch.relu(normalized @ enc_weight.T + enc_bias)
        score = hidden_state @ score_weight + score_bias
        weight = torch.nn.functional.softplus(score) * mask
        attention = weight / weight.sum(dim=1, keepdim=True).clamp_min(1e-12)
        pooled = (attention.unsqueeze(-1) * hidden_state).sum(dim=1)
        logits = pooled @ cls_weight.T + cls_bias
        predicted = torch.argmax(logits, dim=1)
        train_accuracy = float((predicted == labels).float().mean())
        probs = torch.softmax(logits, dim=1)
        min_confidence = float(probs.max(dim=1).values.min())

    empty_logits = np.array([0.90, 0.35, 0.15, 0.05], dtype=np.float64)
    bundle = ModelBundle(
        mean=RAW_MEAN.copy(),
        std=RAW_STD.copy(),
        enc_weight=enc_weight.detach().numpy().astype(np.float64).copy(),
        enc_bias=enc_bias.detach().numpy().astype(np.float64).copy(),
        score_weight=score_weight.detach().numpy().astype(np.float64).copy(),
        score_bias=float(score_bias.detach().numpy().reshape(-1)[0]),
        cls_weight=cls_weight.detach().numpy().astype(np.float64).copy(),
        cls_bias=cls_bias.detach().numpy().astype(np.float64).copy(),
        empty_logits=empty_logits,
        hidden=MODEL_HIDDEN,
    )
    info = {
        "seed": seed,
        "steps": steps,
        "lr": lr,
        "corpus_size": len(corpus),
        "last_loss": last_loss,
        "train_accuracy": train_accuracy,
        "min_train_confidence": min_confidence,
        "class_centroids_normalized": CLASS_CENTROIDS.tolist(),
    }
    return bundle, info
