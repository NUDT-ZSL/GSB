"""变更窗口裁决内核（仅依赖 Python 标准库）。

模块划分：
- models:      统一数据模型与冲突类型常量
- loader:      清单解析、归一化与无效申请标记、字段来源
- dependency:  服务依赖登记表、传递闭包与环检测
- conflicts:   同窗口冲突图与三类冲突归因
- solver:      冲突图上的最小有序互斥批次求解与窗口容量切分
- ordering:    批内拓扑排序与全局次序校验
- advice:      无法入批变更的延后/拆分/改期建议
- incremental: 受影响子图局部重算与全量逐变更比对
- storage:     SQLite 持久化与按窗口/变更回读
- server:      基于 http.server 的只读回读接口
- samplegen:   固定种子样本与人工标注基准生成
- pipeline:    端到端裁决编排与报告
- cli:         命令行入口
"""

__version__ = "1.0.0"
