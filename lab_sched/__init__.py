"""共享仪器预约高峰准入调度系统（仅 Python 标准库）。

模块职责：
- model:      统一任务模型、能力目录、优先级与逻辑时刻常量
- generator:  固定整数种子的确定性原始样本与事件流生成器
- normalize:  解析三类 schema 配额声明及仪器/任务原始记录并归一
- quota:      事件溯源配额账本（hold/debit/release，任意时刻余额）
- engine:     主流程事件驱动调度器（逐时刻裁决、队列位置、配额扣减）
- reference:  独立参考排队器（同模型同事件流，独立实现作为真值）
- incremental: 预约归属闭包、增量重算、全量比对与首差异定位
- storage:    SQLite 持久化与按任务标识/逻辑时刻回查
- reports:    JSON / Markdown / CSV 报告
- acceptance: 端到端验收核对与故障注入自检
- cli:        命令行入口（根目录 run.py 调用）
"""

__version__ = "1.0.0"
DEFAULT_SEED = 20261203
