"""动态任务采样权重与冲突驱动的课程暂存。

每轮更新后根据：

1. 任务近期损失变化（相对首轮的下降比例，下降越慢越需要多采样）；
2. 与其它任务的最大冲突强度（冲突越高越降权）；

重新计算并归一化权重。若某任务连续 ``patience`` 轮冲突超过
``conflict_threshold``，则把它的采样概率压到 ``penalty_floor``，
同时把该任务当前轮样本 id 暂存；连续 ``restore_after`` 轮冲突
回落到阈值以下后自动恢复，暂存样本重新进入后续课程采样。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TaskState:
    conflict_streak: int = 0
    calm_streak: int = 0
    shelved: bool = False
    times_shelved: int = 0


@dataclass
class PairState:
    high_streak: int = 0
    calm_streak: int = 0
    flagged: bool = False


@dataclass
class DynamicTaskSampler:
    task_names: list[str]
    conflict_threshold: float = 0.565
    patience: int = 2
    restore_after: int = 2
    penalty_floor: float = 0.45
    min_weight: float = 0.12
    max_weight: float = 0.6
    uniform: bool = False
    loss_weight_gamma: float = 1.0
    conflict_weight_gamma: float = 1.25
    initial_losses: dict[str, float] = field(default_factory=dict)
    states: dict[str, TaskState] = field(default_factory=dict)
    history: list[dict[str, object]] = field(default_factory=list)
    shelved_sample_ids: dict[str, list[str]] = field(default_factory=dict)
    pair_states: dict[tuple[str, str], PairState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.task_names:
            raise ValueError("至少需要一个训练任务")
        self.states = {name: TaskState() for name in self.task_names}
        self.shelved_sample_ids = {name: [] for name in self.task_names}
        self.pair_states = {
            tuple(sorted((a, b))): PairState()
            for index, a in enumerate(self.task_names)
            for b in self.task_names[index + 1 :]
        }

    def uniform_weights(self) -> dict[str, float]:
        value = 1.0 / len(self.task_names)
        return {name: value for name in self.task_names}

    def current_weights(self) -> dict[str, float]:
        if not self.history:
            return self.uniform_weights()
        return dict(self.history[-1]["weights"])

    def _normalize(self, raw: dict[str, float]) -> dict[str, float]:
        floor = 1e-6
        clipped = {name: max(value, floor) for name, value in raw.items()}
        total = sum(clipped.values())
        normalized = {name: value / total for name, value in clipped.items()}
        # 温和上下限：避免任何任务被饿死或独占更新，随后重新归一化。
        bounded = {
            name: min(max(value, self.min_weight), self.max_weight)
            for name, value in normalized.items()
        }
        bounded_total = sum(bounded.values())
        return {name: value / bounded_total for name, value in bounded.items()}

    def update(
        self,
        round_index: int,
        losses: dict[str, float],
        conflict_scores: dict[str, float],
        batch_sample_ids: dict[str, list[str]] | None = None,
        pair_conflict_values: dict[tuple[str, str], float] | None = None,
    ) -> dict[str, float]:
        if self.uniform:
            weights = self.uniform_weights()
            self.history.append(
                {
                    "round_index": round_index,
                    "weights": weights,
                    "conflict_scores": dict(conflict_scores),
                    "losses": dict(losses),
                    "shelved": [],
                    "restored": [],
                    "mode": "uniform",
                }
            )
            return weights

        for name, value in losses.items():
            self.initial_losses.setdefault(name, value)

        restored: list[str] = []
        newly_shelved: list[str] = []
        flagged_pairs: list[list[str]] = []
        implicated = {name: 0 for name in self.task_names}

        # 逐任务对追踪：只有持续超阈的任务对才被标记，再据此对相关任务降权。
        pair_conflicts = pair_conflict_values or {}
        for pair, state in self.pair_states.items():
            value = float(pair_conflicts.get(pair, conflict_scores.get(pair[0], 0.0)))
            if value > self.conflict_threshold:
                state.high_streak += 1
                state.calm_streak = 0
            else:
                state.calm_streak += 1
                state.high_streak = 0
            if not state.flagged and state.high_streak >= self.patience:
                state.flagged = True
            elif state.flagged and state.calm_streak >= self.restore_after:
                state.flagged = False
                state.calm_streak = 0
            if state.flagged:
                flagged_pairs.append(list(pair))
                implicated[pair[0]] += 1
                implicated[pair[1]] += 1

        for name in self.task_names:
            state = self.states[name]
            if implicated[name] > 0:
                state.conflict_streak += 1
                state.calm_streak = 0
            else:
                state.calm_streak += 1
                state.conflict_streak = 0
            if not state.shelved and state.conflict_streak >= self.patience:
                state.shelved = True
                state.times_shelved += 1
                newly_shelved.append(name)
            elif state.shelved and state.calm_streak >= self.restore_after:
                state.shelved = False
                state.calm_streak = 0
                restored.append(name)

            if state.shelved and batch_sample_ids:
                for sample_id in batch_sample_ids.get(name, []):
                    if sample_id not in self.shelved_sample_ids[name]:
                        self.shelved_sample_ids[name].append(sample_id)

        # 损失停滞分：相对首轮下降越少，分数越高（取值 [0,1]）。
        loss_factor: dict[str, float] = {}
        for name in self.task_names:
            baseline = self.initial_losses.get(name, losses.get(name, 1.0))
            current = losses.get(name, baseline)
            ratio = current / baseline if baseline > 1e-12 else 1.0
            loss_factor[name] = min(max(ratio, 0.0), 1.0)

        # 每个任务取其当前最严重任务对的冲突值作为连续降权依据，
        # 再叠加“持续超阈被标记”的离散软惩罚，避免误伤低冲突任务。
        task_max_pair_conflict = {name: 0.0 for name in self.task_names}
        for pair, value in pair_conflicts.items():
            task_max_pair_conflict[pair[0]] = max(task_max_pair_conflict[pair[0]], float(value))
            task_max_pair_conflict[pair[1]] = max(task_max_pair_conflict[pair[1]], float(value))

        raw_weights: dict[str, float] = {}
        for name in self.task_names:
            score = task_max_pair_conflict.get(name, float(conflict_scores.get(name, 0.0)))
            factor = (1.0 + self.loss_weight_gamma * loss_factor[name])
            factor *= max(1.0 - score, 1e-3) ** self.conflict_weight_gamma
            # 被持续超阈任务对标记的任务额外软降权，但保留持续学习信号。
            if implicated[name] > 0:
                factor *= self.penalty_floor
            if self.states[name].shelved:
                factor *= self.penalty_floor
            raw_weights[name] = factor

        weights = self._normalize(raw_weights)
        self.history.append(
            {
                "round_index": round_index,
                "weights": weights,
                "raw_weights": raw_weights,
                "conflict_scores": dict(conflict_scores),
                "loss_factor": loss_factor,
                "losses": dict(losses),
                "shelved": [name for name in self.task_names if self.states[name].shelved],
                "newly_shelved": newly_shelved,
                "restored": restored,
                "flagged_pairs": flagged_pairs,
                "implicated_counts": implicated,
                "mode": "dynamic",
            }
        )
        return weights

    def active_tasks(self) -> list[str]:
        if self.uniform:
            return list(self.task_names)
        active = [name for name in self.task_names if not self.states[name].shelved]
        return active or list(self.task_names)

    def state_snapshot(self) -> dict:
        return {
            "uniform": self.uniform,
            "conflict_threshold": self.conflict_threshold,
            "patience": self.patience,
            "restore_after": self.restore_after,
            "penalty_floor": self.penalty_floor,
            "loss_weight_gamma": self.loss_weight_gamma,
            "conflict_weight_gamma": self.conflict_weight_gamma,
            "task_states": {
                name: {
                    "conflict_streak": state.conflict_streak,
                    "calm_streak": state.calm_streak,
                    "shelved": state.shelved,
                    "times_shelved": state.times_shelved,
                }
                for name, state in self.states.items()
            },
            "shelved_sample_ids": {name: list(ids) for name, ids in self.shelved_sample_ids.items()},
            "pair_states": {
                f"{a}|{b}": {
                    "high_streak": state.high_streak,
                    "calm_streak": state.calm_streak,
                    "flagged": state.flagged,
                }
                for (a, b), state in self.pair_states.items()
            },
            "weight_history": self.history,
        }
