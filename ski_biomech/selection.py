from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import KERNEL_COMPLEXITY_RANK, KERNEL_CN
from .kernels import KernelSpec, family_of


@dataclass
class ConfigMetrics:
    spec: KernelSpec
    fold_action_acc: np.ndarray
    fold_grade_acc: np.ndarray
    fold_combined: np.ndarray
    pooled_action_acc: float
    pooled_grade_acc: float
    mean_action_acc: float
    std_action_acc: float
    mean_grade_acc: float
    std_grade_acc: float
    mean_combined: float
    std_combined: float
    total_val: int

    @property
    def pooled_combined(self) -> float:
        return 0.5 * (self.pooled_action_acc + self.pooled_grade_acc)

    def as_selection_row(self, batch_id: str, tie_threshold: float) -> dict[str, Any]:
        return {
            "batch_id": batch_id,
            "config_id": self.spec.config_id,
            "family": self.spec.family,
            "params": self.spec.params,
            "mean_action_acc": self.mean_action_acc,
            "mean_grade_acc": self.mean_grade_acc,
            "pooled_action_acc": self.pooled_action_acc,
            "pooled_grade_acc": self.pooled_grade_acc,
            "mean_combined": self.mean_combined,
            "std_combined": self.std_combined,
            "std_action_acc": self.std_action_acc,
            "std_grade_acc": self.std_grade_acc,
            "tie_threshold": tie_threshold,
        }


def build_metrics(spec: KernelSpec, fold_records: list[dict[str, Any]]) -> ConfigMetrics:
    fold_action = np.asarray([r["action_acc"] for r in fold_records], dtype=float)
    fold_grade = np.asarray([r["grade_acc"] for r in fold_records], dtype=float)
    fold_combined = 0.5 * (fold_action + fold_grade)
    total_val = int(sum(r["n_val"] for r in fold_records))
    correct_action = int(sum(r["correct_action"] for r in fold_records))
    correct_grade = int(sum(r["correct_grade"] for r in fold_records))
    return ConfigMetrics(
        spec=spec,
        fold_action_acc=fold_action,
        fold_grade_acc=fold_grade,
        fold_combined=fold_combined,
        pooled_action_acc=correct_action / total_val,
        pooled_grade_acc=correct_grade / total_val,
        mean_action_acc=float(fold_action.mean()),
        std_action_acc=float(fold_action.std(ddof=0)),
        mean_grade_acc=float(fold_grade.mean()),
        std_grade_acc=float(fold_grade.std(ddof=0)),
        mean_combined=float(fold_combined.mean()),
        std_combined=float(fold_combined.std(ddof=0)),
        total_val=total_val,
    )


def choose_family_champions(metrics: dict[str, ConfigMetrics]) -> dict[str, ConfigMetrics]:
    champions: dict[str, ConfigMetrics] = {}
    families: dict[str, list[ConfigMetrics]] = {}
    for metric in metrics.values():
        families.setdefault(metric.spec.family, []).append(metric)
    for family, items in families.items():
        items.sort(
            key=lambda m: (
                -m.pooled_combined,
                m.std_combined,
                -m.pooled_grade_acc,
                m.spec.config_id,
            )
        )
        champions[family] = items[0]
    return champions


@dataclass
class SelectionOutcome:
    winner: ConfigMetrics
    champions: dict[str, ConfigMetrics]
    tie_threshold: float
    tie_pool: list[str]
    reason: str
    decision_steps: list[str] = field(default_factory=list)

    @property
    def winner_config_id(self) -> str:
        return self.winner.spec.config_id

    @property
    def winner_family(self) -> str:
        return self.winner.spec.family


def select_global_kernel(
    champions: dict[str, ConfigMetrics], tie_threshold: float
) -> SelectionOutcome:
    ordered = sorted(champions.values(), key=lambda m: -m.pooled_combined)
    best = ordered[0]
    best_score = best.pooled_combined
    tie_pool = [m.spec.config_id for m in ordered if best_score - m.pooled_combined <= tie_threshold + 1e-12]
    pool_metrics = [m for m in ordered if m.spec.config_id in tie_pool]
    pool_metrics.sort(
        key=lambda m: (
            m.std_combined,
            -m.pooled_grade_acc,
            KERNEL_COMPLEXITY_RANK[m.spec.family],
            m.spec.config_id,
        )
    )
    winner = pool_metrics[0]

    steps: list[str] = []
    steps.append(
        "各核族内先按汇总综合准确率（类别与档位准确率均值）最高、折间标准差最小选出参数冠军；"
        f"本次阈值 δ={tie_threshold:.3f}。"
    )
    score_lines = []
    for m in ordered:
        gap = best_score - m.pooled_combined
        in_pool = m.spec.config_id in tie_pool
        score_lines.append(
            f"- {KERNEL_CN[m.spec.family]} `{m.spec.config_id}`：汇总综合准确率 "
            f"{m.pooled_combined:.4f}（类别 {m.pooled_action_acc:.4f} / 档位 {m.pooled_grade_acc:.4f}），"
            f"折间综合标准差 {m.std_combined:.4f}，与最优差距 {gap:.4f}，"
            f"进入稳定性决胜池：{'是' if in_pool else '否'}"
        )
    steps.extend(score_lines)
    if len(tie_pool) > 1:
        steps.append(
            f"最优核与候选差距小于 δ={tie_threshold:.3f}，按规则在决胜池中优先选择折间标准差更小者；"
            "若标准差相同则比较档位汇总准确率，再相同则按线性<多项式<RBF 的复杂度顺序取简。"
        )
    else:
        runner_up = ordered[1] if len(ordered) > 1 else None
        if runner_up is not None and best_score - runner_up.pooled_combined >= tie_threshold:
            steps.append(
                f"最优核与次优差距 {best_score - runner_up.pooled_combined:.4f} ≥ δ={tie_threshold:.3f}，"
                "无需启动稳定性平局规则，直接取汇总准确率最高者。"
            )
    steps.append(
        f"最终选定 {KERNEL_CN[winner.spec.family]}（`{winner.spec.config_id}`）："
        f"汇总综合准确率 {winner.pooled_combined:.4f}，折间标准差 {winner.std_combined:.4f}。"
    )
    reason = "\n".join(steps)
    return SelectionOutcome(
        winner=winner,
        champions=champions,
        tie_threshold=tie_threshold,
        tie_pool=tie_pool,
        reason=reason,
        decision_steps=steps,
    )


def family_champion_config_ids(metrics: dict[str, ConfigMetrics]) -> dict[str, str]:
    return {family: m.spec.config_id for family, m in choose_family_champions(metrics).items()}


def parse_config_id(config_id: str) -> tuple[str, str]:
    return family_of(config_id), config_id
