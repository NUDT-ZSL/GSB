"""配置模型：全部随机行为由 ``seed`` 决定，配置摘要用于快照版本标识。"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TierConfig:
    """长度档位：名称、对应任务类型、样本数与 token 长度闭区间。"""

    name: str
    task_type: str
    count: int
    length_min: int
    length_max: int

    def validate(self, task_types: tuple[str, ...]) -> None:
        if self.count < 0:
            raise ValueError(f"tier {self.name!r} count must be >= 0")
        if self.length_min <= 0 or self.length_max < self.length_min:
            raise ValueError(f"tier {self.name!r} has invalid length range")
        if self.task_type not in task_types:
            raise ValueError(
                f"tier {self.name!r} task_type {self.task_type!r} not in {task_types}"
            )


@dataclass(frozen=True)
class BudgetKind:
    """一类批预算：数量与预算闭区间。"""

    kind: str
    count: int
    min: int
    max: int

    def validate(self) -> None:
        if self.count < 0:
            raise ValueError(f"budget kind {self.kind!r} count must be >= 0")
        if self.min > self.max:
            raise ValueError(f"budget kind {self.kind!r} range inverted")


@dataclass(frozen=True)
class Config:
    seed: int = 20261202
    n_source_batches: int = 8
    task_types: tuple[str, ...] = ("appearance_diff", "handover_qa")
    task_type_labels: dict[str, str] = field(
        default_factory=lambda: {
            "appearance_diff": "借展外观变化判别（短影像指令）",
            "handover_qa": "交接记录问答（中等问答/超长记录）",
        }
    )
    target_ratio: dict[str, float] = field(
        default_factory=lambda: {"appearance_diff": 0.42, "handover_qa": 0.58}
    )
    tiers: tuple[TierConfig, ...] = field(
        default_factory=lambda: (
            TierConfig("short_discrim", "appearance_diff", 26, 12, 56),
            TierConfig("medium_qa", "handover_qa", 22, 64, 176),
            TierConfig("long_record", "handover_qa", 12, 300, 2400),
        )
    )
    budget_plan: tuple[BudgetKind, ...] = field(
        default_factory=lambda: (
            BudgetKind("tiny", 3, 48, 120),
            BudgetKind("small", 4, 160, 320),
            BudgetKind("medium", 5, 420, 820),
            BudgetKind("large", 4, 1200, 2200),
        )
    )
    shuffle_budget_order: bool = True
    max_retries: int = 20
    include_illegal_probes: bool = True
    model_dim: int = 6
    output_tol: float = 1e-10

    @property
    def n_samples(self) -> int:
        return sum(t.count for t in self.tiers)

    @property
    def n_batches(self) -> int:
        return sum(b.count for b in self.budget_plan)

    @property
    def max_attempts(self) -> int:
        """首次尝试 + ``max_retries`` 次重试。"""
        return self.max_retries + 1

    def validate(self) -> None:
        if not self.task_types:
            raise ValueError("task_types must not be empty")
        if self.n_source_batches < 1:
            raise ValueError("n_source_batches must be >= 1")
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.model_dim < 2:
            raise ValueError("model_dim must be >= 2")
        missing = set(self.task_types) - set(self.target_ratio)
        if missing:
            raise ValueError(f"target_ratio missing task types: {sorted(missing)}")
        ratio_sum = sum(float(v) for v in self.target_ratio.values())
        if abs(ratio_sum - 1.0) > 1e-6:
            raise ValueError(f"target_ratio must sum to 1, got {ratio_sum}")
        for tier in self.tiers:
            tier.validate(self.task_types)
        for kind in self.budget_plan:
            kind.validate()

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "n_source_batches": self.n_source_batches,
            "task_types": list(self.task_types),
            "task_type_labels": dict(self.task_type_labels),
            "target_ratio": dict(self.target_ratio),
            "tiers": [t.__dict__ for t in self.tiers],
            "budget_plan": [b.__dict__ for b in self.budget_plan],
            "shuffle_budget_order": self.shuffle_budget_order,
            "max_retries": self.max_retries,
            "include_illegal_probes": self.include_illegal_probes,
            "model_dim": self.model_dim,
            "output_tol": self.output_tol,
        }

    def canonical_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @property
    def version_id(self) -> str:
        return "v_" + self.digest()[:16]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        tiers = tuple(TierConfig(**t) for t in data.get("tiers", ()))
        budget_plan = tuple(BudgetKind(**b) for b in data.get("budget_plan", ()))
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if key not in known:
                continue
            if key == "tiers":
                kwargs[key] = tiers
            elif key == "budget_plan":
                kwargs[key] = budget_plan
            elif key == "task_types":
                kwargs[key] = tuple(value)
            else:
                kwargs[key] = value
        config = cls(**kwargs)
        config.validate()
        return config

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def dump(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=False) + "\n",
            encoding="utf-8",
        )
