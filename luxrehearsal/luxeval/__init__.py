"""luxeval — 展厅夜间调光变更风险排演离线评估内核。

仅使用 Python 标准库。包内包含：
- generate: 固定种子样本生成器（含无变更基准独立推演与内嵌真值）
- validate: JSON 输入装载与业务校验（E_xxx 错误码）
- graph: 传播图与可达性 / 传播路径
- states: 终端配置传播状态机
- risk: 展项照度风险评分与多终端归因
- history: 历史变更统计与审批建议
- rollback: 回滚剧本逐步模拟与基准比对
- report / cli: 确定性 JSON 报告与命令行入口
"""

__version__ = "1.0.0"
REPORT_SCHEMA = "luxeval.report/v1"
INPUT_SCHEMA = "luxeval.input/v1"
