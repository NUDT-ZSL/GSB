"""任务梯度向量化与两两冲突量化。

每个任务在同一组当前参数上独立反向传播，得到一份训练参数梯度，
拉平成同一形状的向量后计算：

* ``cosine``      两两余弦相似度，负值即方向冲突
* ``projection``  带符号投影 ``(g_i . g_j) / ||g_j||``，负号表示
                  g_i 沿 g_j 反方向作用、会抵消该任务的下降方向
* ``conflict``    归一化冲突强度，映射到 [0, 1]：
                  ``0.5 * (1 - cosine)``

所有量都在同一共享训练参数空间定义，天然可比较，且仅凭清单中
保存的梯度向量即可独立复算（见 :mod:`sft_conflict.recompute`）。
"""

from __future__ import annotations

from dataclasses import dataclass

import torch

from .errors import NonFiniteGradientError


def flatten_grads(parameters: list[torch.Tensor]) -> torch.Tensor:
    grads = []
    for param in parameters:
        if param.grad is None:
            # 任务梯度采集阶段所有训练参数都应有梯度；锚定正则只作用于部分
            # 参数时，未触及的参数返回同形状零向量，由调用方保证语义正确。
            grads.append(torch.zeros_like(param).reshape(-1).float())
        else:
            grads.append(param.grad.detach().reshape(-1).float())
    return torch.cat(grads)


def check_finite(grad_vector: torch.Tensor, task: str, round_index: int) -> None:
    if not torch.isfinite(grad_vector).all():
        bad = int((~torch.isfinite(grad_vector)).sum().item())
        raise NonFiniteGradientError(
            f"第 {round_index} 轮任务 {task} 梯度出现 {bad} 个非有限值（NaN/Inf），"
            "已拦截，本次参数更新未执行"
        )


@dataclass
class ConflictRound:
    """单轮冲突分析结果。"""

    round_index: int
    task_names: list[str]
    gradient_vectors: list[list[float]]
    gradient_norms: list[float]
    cosine_matrix: list[list[float]]
    projection_matrix: list[list[float]]
    conflict_matrix: list[list[float]]
    pair_conflicts: list[dict[str, object]]

    def to_dict(self) -> dict:
        return {
            "round_index": self.round_index,
            "task_names": list(self.task_names),
            "gradient_vectors": self.gradient_vectors,
            "gradient_norms": self.gradient_norms,
            "cosine_matrix": self.cosine_matrix,
            "projection_matrix": self.projection_matrix,
            "conflict_matrix": self.conflict_matrix,
            "pair_conflicts": self.pair_conflicts,
        }


def _safe_normalize(vector: torch.Tensor, eps: float) -> torch.Tensor:
    norm = torch.linalg.vector_norm(vector)
    if float(norm) < eps:
        return torch.zeros_like(vector)
    return vector / norm


def analyze_conflicts(
    grads_by_task: dict[str, torch.Tensor],
    round_index: int,
    *,
    eps: float = 1e-12,
) -> ConflictRound:
    task_names = sorted(grads_by_task)
    vectors = [grads_by_task[name].detach().float() for name in task_names]
    for name, vector in zip(task_names, vectors):
        check_finite(vector, name, round_index)

    stacked = torch.stack(vectors, dim=0)
    norms = torch.linalg.vector_norm(stacked, dim=1)
    unit = torch.stack([_safe_normalize(vector, eps) for vector in vectors], dim=0)

    cosine = unit @ unit.t()
    # 带符号投影：行 i 任务梯度在列 j 任务方向上的投影长度。
    projection = stacked @ unit.t()
    conflict = (1.0 - cosine) * 0.5

    eye = torch.eye(len(task_names), dtype=torch.bool)
    cosine = torch.where(eye, torch.ones_like(cosine), cosine)
    projection = torch.where(eye, norms.unsqueeze(0).expand(len(task_names), -1), projection)
    conflict = torch.where(eye, torch.zeros_like(conflict), conflict)

    pair_conflicts: list[dict[str, object]] = []
    for i in range(len(task_names)):
        for j in range(i + 1, len(task_names)):
            pair_conflicts.append(
                {
                    "task_a": task_names[i],
                    "task_b": task_names[j],
                    "cosine": round(float(cosine[i, j]), 8),
                    "projection_a_on_b": round(float(projection[i, j]), 8),
                    "projection_b_on_a": round(float(projection[j, i]), 8),
                    "conflict": round(float(conflict[i, j]), 8),
                }
            )
    pair_conflicts.sort(key=lambda item: item["conflict"], reverse=True)

    return ConflictRound(
        round_index=round_index,
        task_names=task_names,
        gradient_vectors=[vector.tolist() for vector in vectors],
        gradient_norms=[round(float(norm), 8) for norm in norms],
        cosine_matrix=[[round(float(value), 8) for value in row] for row in cosine.tolist()],
        projection_matrix=[[round(float(value), 8) for value in row] for row in projection.tolist()],
        conflict_matrix=[[round(float(value), 8) for value in row] for row in conflict.tolist()],
        pair_conflicts=pair_conflicts,
    )


def task_conflict_scores(round_result: ConflictRound) -> dict[str, float]:
    """每个任务与其它任务的平均冲突强度，作为降权依据。

    使用均值而非最大值，避免单个高冲突对把无关任务一并降权；
    两任务场景下均值与最大值等价。
    """

    totals = {name: 0.0 for name in round_result.task_names}
    counts = {name: 0 for name in round_result.task_names}
    for pair in round_result.pair_conflicts:
        value = float(pair["conflict"])
        totals[pair["task_a"]] += value
        totals[pair["task_b"]] += value
        counts[pair["task_a"]] += 1
        counts[pair["task_b"]] += 1
    return {
        name: (totals[name] / counts[name] if counts[name] else 0.0)
        for name in round_result.task_names
    }


def recompute_conflict(
    gradient_vectors: list[list[float]],
    task_names: list[str],
    round_index: int,
    *,
    eps: float = 1e-12,
) -> ConflictRound:
    tensors = {name: torch.tensor(vector, dtype=torch.float32) for name, vector in zip(task_names, gradient_vectors)}
    return analyze_conflicts(tensors, round_index, eps=eps)
