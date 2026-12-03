"""潜水测量调用链重试预算内核（仅标准库）。

模块划分：
- errors   确定的业务错误码
- model    版本无关的内部调用模型
- adapters 三个 schema 版本的适配器与统一工厂
- arbiter  同逻辑时刻竞争事件的固定裁决器
- engine   按逻辑时刻推进的重试预算推进器（内核）
- snapshot 单文件原子快照
- reference 独立参考推进器与逐调用核对
- reports  按跳汇总报表
- generator 确定性事件流生成器
- compare  跨版本一致性比对
"""

__all__ = [
    "errors",
    "model",
    "adapters",
    "arbiter",
    "engine",
    "snapshot",
    "reference",
    "reports",
    "generator",
    "compare",
]
