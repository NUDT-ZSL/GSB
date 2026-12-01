"""代价敏感的离线选矿分选工作台。

模块划分：
  errors    业务错误码与错误记录
  config    列名、代价矩阵、随机种子等全局配置
  table     轻量表格容器与 CSV 读写（不依赖 pandas）
  samples   固定种子生成颗粒样本（含坏数据行）
  encoding  分箱/标准化/波段可比变换编码
  crosses   纹理—波段受限两两交叉与增益筛选
  model     代价加权梯度提升树训练
  thresholds 期望误判代价最小的三类阈值搜索
  cost      独立代价核算与逐项审计
  features  特征贡献排序（含脉石专项）
  scenarios 脉石突增与代价矩阵反转检验
"""

__all__ = [
    "errors",
    "config",
    "table",
    "samples",
    "encoding",
    "crosses",
    "model",
    "thresholds",
    "cost",
    "features",
    "scenarios",
]
