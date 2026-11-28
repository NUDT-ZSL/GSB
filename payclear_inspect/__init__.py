"""支付清算备份集完整性巡检与修复内核（仅依赖 Python 标准库）。

模块划分：
- crc32c: 纯标准库实现的块级 CRC32C（Castagnoli 多项式）
- rng: 固定种子确定性伪随机数生成器
- galois / reedsolomon: GF(2**8) Reed-Solomon 条带纠删码
- manifest: 目录布局与备份清单数据结构
- generator: 确定性备份集生成与损坏注入
- inspector: 逐块 CRC32C 巡检
- repair: 条带纠删重建与镜像副本回退
- store: 巡检/修复记录原子持久化与断点续跑
- report: 完整性审计报告
"""

__all__ = [
    "crc32c",
    "rng",
    "galois",
    "reedsolomon",
    "manifest",
    "generator",
    "inspector",
    "repair",
    "store",
    "report",
]
