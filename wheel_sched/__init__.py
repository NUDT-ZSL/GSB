"""轮对入库检修离线调度内核（仅依赖 Python 标准库）。

模块划分：
- extract: 检修描述中文缺陷事件抽取
- ingest:  CSV/JSONL/JSON 读取与优化输入表构建
- tendency: 缺陷演化倾向权重
- model:   资源模型、候选工位/时段、计划解码器与目标函数
- optimizer: 有限时间启发式求解器与小规模穷举核对
- validate: 方案独立约束校验与目标重算
- disposition: 处置建议与优先复核清单
- store:   SQLite 持久化与旧方案差异比较
- pipeline/cli: 端到端流程与命令行入口
"""

__version__ = "1.0.0"
