"""本地自适应切片查询引擎。

模块划分：
  config    固定种子、阈值与代价权重
  generate  确定性生成切片表、版本缓存表与作业 SQL
  parser    解析作业 SQL 中的空间/版本谓词
  planner   编译空间优先与版本聚簇优先两类物理候选计划并估算代价
  executor  分批执行、自适应切换、中间结果复用与持久化
  report    切换轨迹、复用、一致性、代价对比与阈值增量报告
"""

__all__ = [
    "config",
    "generate",
    "parser",
    "planner",
    "executor",
    "report",
]
