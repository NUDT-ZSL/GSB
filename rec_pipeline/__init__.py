"""在线教育推荐位 CTR/CVR 评估流水线。

模块划分:
  errors    业务错误码与异常
  config    配置加载与默认值
  db        本地 SQLite 日志库
  ingest    日志载入、坏记录隔离
  split     时间序列切分
  sampling  分层负采样与先验还原
  model     NumPy L2 逻辑回归
  calibrate PAV 保序回归
  metrics   ECE / AUC / NDCG / Brier
  drift     分布漂移检测
  thresholds 三档阈值建议
  pipeline  全量训练编排
  incremental 增量追加与快/慢路径
"""

__version__ = "1.0.0"
