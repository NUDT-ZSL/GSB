"""伸缩上界配置与稳定的整数业务码。"""

from __future__ import annotations

from dataclasses import dataclass, asdict


# 业务码: 0 成功, 非 0 为错误, 全部为稳定整数
OK = 0
E_ALIGN = 1001      # 语音与词标注无法对齐 (越界 / 倒序 / 交叉 / 首尾缺失)
E_LIMIT = 1002      # 伸缩比例超出配置上界 (只标记, 不阻断)
E_SEG = 1003        # 查询的段号不存在
E_PARAM = 1004      # 入参非法
E_INTERNAL = 1500


@dataclass(frozen=True)
class StretchConfig:
    """伸缩上界与各项容差配置。

    ratio 统一约定为 目标时长 / 原始时长:
    ratio > 1 拉长, ratio < 1 压缩。
    """

    sample_rate: int = 16000
    # 段级伸缩比例上下界
    max_stretch_ratio: float = 2.0
    min_stretch_ratio: float = 0.5
    # 词级伸缩比例上下界 (可单独收紧, 默认与段级一致)
    max_word_ratio: float = 2.0
    min_word_ratio: float = 0.5
    # 基音保持容差: 词级中位基频相对偏差不得超过该比例
    pitch_tol: float = 0.03
    # 能量起点对齐误差容差, 单位采样点
    align_tol_samples: int = 320
    # 能量起点搜索窗: 重映射起点前后样本数
    onset_search_before: int = 400
    onset_search_after: int = 800

    def check_segment_ratio(self, ratio: float) -> float:
        """返回段级比例超界方向: 1 上界, -1 下界, 0 正常。"""
        if ratio > self.max_stretch_ratio:
            return 1
        if ratio < self.min_stretch_ratio:
            return -1
        return 0

    def clamp_segment_ratio(self, ratio: float) -> float:
        return min(self.max_stretch_ratio, max(self.min_stretch_ratio, ratio))

    def check_word_ratio(self, ratio: float) -> float:
        if ratio > self.max_word_ratio:
            return 1
        if ratio < self.min_word_ratio:
            return -1
        return 0

    def clamp_word_ratio(self, ratio: float) -> float:
        return min(self.max_word_ratio, max(self.min_word_ratio, ratio))

    def to_dict(self) -> dict:
        return asdict(self)
