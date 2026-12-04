"""跨省流动分区裁剪核验内核（Python 标准库 + sqlite3）。

子模块：config 配置、generator 固定种子生成、normalize 参数归一、
partitions 两级分区与摘要、prune 裁剪判定、engine 双路聚合核对、
accounting 账目持久化与续跑、report 诊断视图与交叉核对、cli 命令行。
"""

__version__ = "1.0.0"

BUSINESS_CODE_PARAM = "E_PARAM_UNNORMALIZED"
BUSINESS_CODE_PROVINCE = "E_PROVINCE_UNKNOWN"
