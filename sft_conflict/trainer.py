"""监督微调训练循环、逐任务梯度采集与验证。"""

from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np
import torch
from torch import nn

from .conflict import analyze_conflicts, flatten_grads, task_conflict_scores
from .errors import NonFiniteLossError
from .sampler import DynamicTaskSampler
from .schemas import Sample, TaskStratum
from .synthdata import CLASS_LABELS, GENERAL_TASK, LABEL_TO_ID


def set_seed(seed: int) -> np.random.Generator:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    return np.random.default_rng(seed)


def encode_samples(samples: list[Sample], tokenizer, max_length: int) -> tuple[torch.Tensor, torch.Tensor]:
    encoded = [tokenizer.encode(sample.text())[:max_length] for sample in samples]
    targets = torch.tensor([LABEL_TO_ID[sample.output_text] for sample in samples], dtype=torch.long)
    batch_size = len(encoded)
    token_ids = torch.full((batch_size, max_length), tokenizer.pad_id, dtype=torch.long)
    for row, seq in enumerate(encoded):
        token_ids[row, : len(seq)] = torch.tensor(seq, dtype=torch.long)
    return token_ids, targets


@dataclass
class TrainConfig:
    rounds: int = 18
    batch_size: int = 8
    learning_rate: float = 0.05
    seed: int = 2026
    freeze_base: bool = False
    uniform: bool = False
    warmstart_rounds: int = 6
    warmstart_learning_rate: float = 0.2
    anchor_weight: float = 0.5
    conflict_threshold: float = 0.55
    patience: int = 2
    restore_after: int = 2
    penalty_floor: float = 0.05
    grad_clip: float = 5.0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


class Trainer:
    def __init__(
        self,
        model: nn.Module,
        tokenizer,
        strata: dict[str, TaskStratum],
        validation: dict[str, TaskStratum],
        config: TrainConfig,
        task_names: list[str],
    ):
        self.model = model
        self.tokenizer = tokenizer
        self.strata = strata
        self.validation = validation
        self.config = config
        self.task_names = task_names
        self.max_length = model.max_length
        self.trainable_params = [param for param in model.parameters() if param.requires_grad]
        self.sampler = DynamicTaskSampler(
            task_names=task_names,
            conflict_threshold=config.conflict_threshold,
            patience=config.patience,
            restore_after=config.restore_after,
            penalty_floor=config.penalty_floor,
            uniform=config.uniform,
        )
        self.criterion = nn.CrossEntropyLoss()
        self.optimizer = torch.optim.SGD(self.trainable_params, lr=config.learning_rate)
        self.rng = set_seed(config.seed)
        self.round_logs: list[dict] = []
        self.anchor_params: dict[str, torch.Tensor] = {}
        self.general_label_ids: list[int] = [
            LABEL_TO_ID[label] for label in CLASS_LABELS[GENERAL_TASK]
        ]

    def warmstart_general_qa(self, rounds: int) -> list[dict]:
        """多任务训练前在通用问答头上做少量 SGD，建立保持率基线。

        基座保持冻结；若任务头也未参与训练则直接跳过。该阶段不参与
        冲突重加权，但完整记录到运行清单以便复现。
        """

        if rounds <= 0 or not any(p.requires_grad for p in self.model.task_head.parameters()):
            return []
        general_stratum = self.validation.get("general_qa")
        if general_stratum is None or not general_stratum.samples:
            return []
        logs = []
        original_lrs = [group["lr"] for group in self.optimizer.param_groups]
        for group in self.optimizer.param_groups:
            group["lr"] = self.config.warmstart_learning_rate
        for round_index in range(1, rounds + 1):
            self.optimizer.zero_grad(set_to_none=True)
            token_ids, targets = encode_samples(
                general_stratum.samples, self.tokenizer, self.max_length
            )
            loss = self.criterion(self.model(token_ids), targets)
            if not torch.isfinite(loss):
                raise NonFiniteLossError("通用问答保持率校准阶段损失非有限值")
            loss.backward()
            grad_norm = float(
                torch.linalg.vector_norm(flatten_grads(self.trainable_params))
            )
            self.optimizer.step()
            self.optimizer.zero_grad(set_to_none=True)
            logs.append(
                {
                    "warmstart_round": round_index,
                    "task": "general_qa",
                    "loss": round(float(loss.detach()), 8),
                    "gradient_norm": round(grad_norm, 8),
                }
            )
        if logs:
            # 校准结束后冻结一份任务头参数作为通用能力锚点。
            self.anchor_params = {
                name: param.detach().clone()
                for name, param in self.model.task_head.named_parameters()
            }
        for group, lr_value in zip(self.optimizer.param_groups, original_lrs):
            group["lr"] = lr_value
        return logs

    def _anchor_penalty(self) -> torch.Tensor:
        if not self.anchor_params or self.config.anchor_weight <= 0:
            return torch.zeros((), dtype=torch.float32)
        penalty = torch.zeros((), dtype=torch.float32)
        for name, param in self.model.task_head.named_parameters():
            anchor = self.anchor_params.get(name)
            if anchor is None:
                continue
            if name == "weight":
                # 只锚定通用问答标签对应的头行，业务标签行不受约束。
                rows = torch.tensor(self.general_label_ids, dtype=torch.long)
                delta = param.index_select(0, rows) - anchor.index_select(0, rows)
                penalty = penalty + (delta ** 2).sum()
        return self.config.anchor_weight * penalty

    def _task_batch(self, samples: list[Sample]) -> tuple[torch.Tensor, torch.Tensor]:
        return encode_samples(samples, self.tokenizer, self.max_length)

    def _task_gradient(self, samples: list[Sample]) -> tuple[torch.Tensor, float, float]:
        self.optimizer.zero_grad(set_to_none=True)
        token_ids, targets = self._task_batch(samples)
        logits = self.model(token_ids)
        loss = self.criterion(logits, targets)
        if not torch.isfinite(loss):
            raise NonFiniteLossError(f"任务批次损失非有限值: {loss.item()}")
        loss.backward()
        grad_vector = flatten_grads(self.trainable_params)
        loss_value = float(loss.detach())
        grad_norm = float(torch.linalg.vector_norm(grad_vector))
        return grad_vector, loss_value, grad_norm

    def _draw_batches(self) -> dict[str, list[Sample]]:
        batch: dict[str, list[Sample]] = {}
        take = self.config.batch_size
        for name in self.task_names:
            pool = self.strata[name].samples
            rng = random.Random(int(self.rng.integers(0, 2**31 - 1)))
            batch[name] = rng.sample(pool, min(take, len(pool)))
        return batch

    def run_round(self, round_index: int) -> dict:
        batches = self._draw_batches()
        batch_ids = {name: [sample.sample_id for sample in samples] for name, samples in batches.items()}

        grads_by_task: dict[str, torch.Tensor] = {}
        losses: dict[str, float] = {}
        grad_norms: dict[str, float] = {}
        for name in self.task_names:
            grad_vector, loss_value, grad_norm = self._task_gradient(batches[name])
            grads_by_task[name] = grad_vector
            losses[name] = loss_value
            grad_norms[name] = grad_norm

        conflict_round = analyze_conflicts(grads_by_task, round_index)
        conflict_scores = task_conflict_scores(conflict_round)
        pair_values = {
            tuple(sorted((pair["task_a"], pair["task_b"]))): float(pair["conflict"])
            for pair in conflict_round.pair_conflicts
        }

        # 权重在本轮更新前由上一轮信息决定（首轮均匀），更新后再写入新一轮权重。
        pre_update_weights = self.sampler.current_weights()
        # 软降权：被暂存任务仍以其（已被压低的）权重参与更新，避免任务完全停学。
        active = list(self.task_names)
        weight_total = sum(pre_update_weights[item] for item in active)
        active_weights = {
            name: pre_update_weights[name] / weight_total
            for name in active
        }
        merged = torch.zeros_like(next(iter(grads_by_task.values())))
        for name in active:
            merged.add_(grads_by_task[name], alpha=active_weights[name])

        # 通用能力锚定：在合并梯度上叠加任务头相对锚点的拉回梯度。
        self.optimizer.zero_grad(set_to_none=True)
        penalty = self._anchor_penalty()
        anchor_grad_norm = 0.0
        if float(penalty.detach()) > 0.0:
            penalty.backward()
            anchor_vector = flatten_grads(self.trainable_params)
            anchor_grad_norm = float(torch.linalg.vector_norm(anchor_vector))
            merged.add_(anchor_vector)

        if not torch.isfinite(merged).all():
            raise NonFiniteLossError("锚定正则后的合并梯度出现非有限值，已拦截参数更新")
        clipped_norm = float(torch.linalg.vector_norm(merged))
        if clipped_norm > self.config.grad_clip:
            merged.mul_(self.config.grad_clip / clipped_norm)
            clipped_norm = self.config.grad_clip
        offset = 0
        for param in self.trainable_params:
            size = param.numel()
            param.grad = merged[offset : offset + size].view_as(param).clone()
            offset += size
        self.optimizer.step()
        self.optimizer.zero_grad(set_to_none=True)
        merged_norm = float(torch.linalg.vector_norm(merged))

        post_weights = self.sampler.update(
            round_index,
            losses,
            conflict_scores,
            batch_sample_ids=batch_ids,
            pair_conflict_values=pair_values,
        )

        log = {
            "round_index": round_index,
            "losses": {name: round(losses[name], 8) for name in self.task_names},
            "gradient_norms": {name: round(grad_norms[name], 8) for name in self.task_names},
            "pre_update_weights": {name: round(pre_update_weights[name], 8) for name in self.task_names},
            "post_update_weights": {name: round(post_weights[name], 8) for name in self.task_names},
            "active_weights": {name: round(weight, 8) for name, weight in active_weights.items()},
            "merged_gradient_norm": round(merged_norm, 8),
            "anchor_penalty": round(float(penalty.detach()), 8),
            "anchor_grad_norm": round(anchor_grad_norm, 8),
            "batch_sample_ids": batch_ids,
            "conflict": conflict_round.to_dict(),
            "shelved_tasks": [
                name for name in self.task_names if self.sampler.states[name].shelved
            ],
        }
        self.round_logs.append(log)
        return log

    @torch.no_grad()
    def evaluate(self) -> dict:
        self.model.eval()
        metrics: dict[str, dict] = {}
        for task_name, stratum in self.validation.items():
            if not stratum.samples:
                continue
            token_ids, targets = encode_samples(
                stratum.samples, self.tokenizer, self.max_length
            )
            logits = self.model(token_ids)
            loss = float(self.criterion(logits, targets))
            predictions = logits.argmax(dim=1)
            accuracy = float((predictions == targets).float().mean())
            metrics[task_name] = {
                "loss": round(loss, 8),
                "accuracy": round(accuracy, 8),
                "count": len(stratum.samples),
            }
        self.model.train()
        return metrics

    def fit(self, validation_every: int = 2) -> dict:
        warmstart_logs = self.warmstart_general_qa(self.config.warmstart_rounds)
        initial_metrics = self.evaluate()
        validation_trace = [{"round_index": 0, "metrics": initial_metrics}]
        for round_index in range(1, self.config.rounds + 1):
            self.run_round(round_index)
            if round_index % validation_every == 0 or round_index == self.config.rounds:
                validation_trace.append({"round_index": round_index, "metrics": self.evaluate()})
        final_metrics = self.evaluate()
        return {
            "warmstart_logs": warmstart_logs,
            "initial_validation": initial_metrics,
            "validation_trace": validation_trace,
            "final_validation": final_metrics,
            "round_logs": self.round_logs,
            "sampler_state": self.sampler.state_snapshot(),
        }
