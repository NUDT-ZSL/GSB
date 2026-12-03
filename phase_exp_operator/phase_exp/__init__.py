"""分块相位复指数近似算子包。

流水线:
    生成器 (generator) -> 读取/校验 (validation) -> Cody-Waite 归约 (reduction)
    -> sin 查表 + 多项式修正分块近似 (lut/operator) -> float64 参考 (reference)
    -> 误差统计 (metrics) -> 网格基准与推荐 (benchmark) -> 误差账本 (ledger)
"""

__version__ = "1.0.0"
