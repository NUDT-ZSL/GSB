"""可配置计算参数。所有阈值/权重集中在此，样本 config.json 可覆盖。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Config:
    snapshot_id: str = "SNAPSHOT"
    version_label: str = "本地快照"
    min_support: int = 5
    low_support_discount: float = 0.5
    isolated_single_count: int = 1
    mastery_level_threshold: int = 3
    proficiency_scale_max: int = 5
    prereq_cap: int = 4
    severity_weights: dict = field(
        default_factory=lambda: {"demand": 0.5, "proficiency_gap": 0.25, "prereq_pressure": 0.25}
    )
    confidence_weights: dict = field(
        default_factory=lambda: {"prereq": 0.35, "history": 0.30, "demand": 0.35}
    )
    history_saturation_k: int = 3
    confidence_threshold_default: float = 0.6
    include_cross_job_cases: bool = True
    cycle_policy: str = "break"  # "break" | "error"
    source_trust: dict = field(
        default_factory=lambda: {
            "curriculum_standard": 3,
            "expert_review": 2,
            "history_mining": 1,
        }
    )

    @classmethod
    def load(cls, samples_dir: str | Path) -> "Config":
        path = Path(samples_dir) / "config.json"
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        known = set(cls.__dataclass_fields__)  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in raw.items() if k in known}
        return cls(**kwargs)

    def trust_of(self, source: str) -> int:
        return int(self.source_trust.get(source, 0))

    def validate_weights(self) -> None:
        sw = self.severity_weights
        total_s = sum(float(sw[k]) for k in ("demand", "proficiency_gap", "prereq_pressure"))
        cw = self.confidence_weights
        total_c = sum(float(cw[k]) for k in ("prereq", "history", "demand"))
        if abs(total_s - 1.0) > 1e-9 or abs(total_c - 1.0) > 1e-9:
            raise ValueError(
                f"权重之和必须为 1：severity={total_s:.6f}, confidence={total_c:.6f}"
            )
