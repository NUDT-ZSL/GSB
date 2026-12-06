"""分析参数与治理权重声明。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AnalysisConfig:
    """全部阈值集中声明，保证同一输入 + 同一配置得到同一结论。"""

    window_seconds: int = 3600
    overlap_threshold: float = 0.6
    max_trigger_frequency: int = 8
    completeness_threshold: float = 0.8
    valid_ratio_threshold: float = 0.8
    weight_coverage_gap: float = 0.30
    weight_false_alarm: float = 0.20
    weight_redundancy: float = 0.20
    weight_over_trigger: float = 0.20
    weight_dead: float = 0.10

    def weight_sum(self) -> float:
        return (
            self.weight_coverage_gap
            + self.weight_false_alarm
            + self.weight_redundancy
            + self.weight_over_trigger
            + self.weight_dead
        )

