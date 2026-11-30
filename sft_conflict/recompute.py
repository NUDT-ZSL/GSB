"""由运行清单独立复算冲突矩阵与采样权重。

不依赖训练现场，只读取清单里保存的逐轮梯度向量、损失与采样器配置，
重新执行 :mod:`sft_conflict.conflict` 与 :mod:`sft_conflict.sampler`
中的确定性公式，并与清单记录逐项比对。
"""

from __future__ import annotations

from .conflict import recompute_conflict
from .sampler import DynamicTaskSampler

TOL = 1e-5


def _approx_equal(left: list[list[float]], right: list[list[float]], tol: float) -> bool:
    if len(left) != len(right):
        return False
    for row_a, row_b in zip(left, right):
        if len(row_a) != len(row_b):
            return False
        if any(abs(a - b) > tol for a, b in zip(row_a, row_b)):
            return False
    return True


def recompute_manifest(manifest: dict) -> dict:
    config = manifest["train_config"]
    round_logs = manifest["results"]["round_logs"]
    if not round_logs:
        return {"verified": False, "failures": ["清单中没有任何训练轮次记录"], "rounds": []}

    sampler = DynamicTaskSampler(
        task_names=list(round_logs[0]["conflict"]["task_names"]),
        conflict_threshold=config["conflict_threshold"],
        patience=config["patience"],
        restore_after=config["restore_after"],
        penalty_floor=config["penalty_floor"],
        uniform=bool(config["uniform"]),
    )

    failures: list[str] = []
    round_reports: list[dict] = []
    for log in round_logs:
        round_index = log["round_index"]
        conflict_record = log["conflict"]
        recomputed = recompute_conflict(
            conflict_record["gradient_vectors"],
            conflict_record["task_names"],
            round_index,
        )
        for matrix_name in ("cosine_matrix", "projection_matrix", "conflict_matrix"):
            if not _approx_equal(
                recomputed.to_dict()[matrix_name], conflict_record[matrix_name], TOL
            ):
                failures.append(f"第 {round_index} 轮 {matrix_name} 复算不一致")

        losses = log["losses"]
        pair_pool = conflict_record["pair_conflicts"]
        conflict_scores = {
            name: (
                sum(
                    float(pair["conflict"])
                    for pair in pair_pool
                    if name in (pair["task_a"], pair["task_b"])
                )
                / max(
                    sum(1 for pair in pair_pool if name in (pair["task_a"], pair["task_b"])),
                    1,
                )
            )
            for name in conflict_record["task_names"]
        }
        pair_values = {
            tuple(sorted((pair["task_a"], pair["task_b"]))): float(pair["conflict"])
            for pair in conflict_record["pair_conflicts"]
        }
        weights = sampler.update(
            round_index,
            losses,
            conflict_scores,
            pair_conflict_values=pair_values,
        )
        recorded = log["post_update_weights"]
        for name, value in weights.items():
            if abs(value - recorded[name]) > TOL:
                failures.append(
                    f"第 {round_index} 轮任务 {name} 权重复算 {value:.6f} 与清单 {recorded[name]:.6f} 不一致"
                )
        round_reports.append(
            {
                "round_index": round_index,
                "recomputed_conflict_matrix": recomputed.conflict_matrix,
                "recomputed_weights": {name: round(value, 8) for name, value in weights.items()},
                "recorded_weights": recorded,
            }
        )

    return {
        "verified": not failures,
        "tolerance": TOL,
        "failures": failures,
        "rounds": round_reports,
        "recomputed_sampler_state": sampler.state_snapshot(),
    }
